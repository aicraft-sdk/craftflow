#!/usr/bin/env python3
"""Import-graph builder for /craftflow:map (used by craftflow_map.py): files, areas, modules, edges with file:line
evidence, cycles, layers, hotspots and the balanced split of areas into explorer batches. Stdlib only, no network."""
import ast
import datetime
import fnmatch
import json
import os
import re
import sys

SKIP_DIRS = {".git", "node_modules", "dist", "build", ".venv", "venv", "env", "__pycache__", ".craftflow", ".nx",
             "coverage", "vendor", "target", ".next", ".turbo", ".cache", ".tox", ".mypy_cache", ".pytest_cache",
             ".idea", ".vscode", "site-packages", ".worktrees"}
CONTAINERS = {"packages", "apps", "tools", "libs", "services", "plugins", "modules", "src", "lib", "crates"}
PY_EXT = {".py"}
JS_EXT = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"]
# sys.stdlib_module_names exists from Python 3.10; older interpreters fall back to the names the scan most often meets
STDLIB = getattr(sys, "stdlib_module_names", frozenset(
    "abc argparse ast asyncio base64 collections contextlib copy csv dataclasses datetime enum fnmatch functools glob "
    "hashlib heapq hmac html http importlib inspect io itertools json logging math os pathlib pickle platform queue random "
    "re shlex shutil signal socket sqlite3 ssl stat string struct subprocess sys tempfile textwrap threading time "
    "traceback types typing unittest urllib uuid warnings weakref xml zipfile zlib".split()))
MAX_FILES = 6000
MAX_FILE_BYTES = 800_000
MAX_EVIDENCE = 3
ENTRY_NAMES = {"main", "cli", "app", "index", "server", "__main__", "manage", "wsgi", "asgi", "run"}
TEST_RE = re.compile(r"(^|/)(tests?|__tests__|spec|e2e|fixtures?)(/|$)|\.(test|spec)\.[jt]sx?$|(^|/)test_[^/]*\.py$|_test\.py$")
JS_IMPORT_RE = re.compile(
    r"""(?:\bimport\s+(?:[\w*${}\s,]+?\s+from\s+)?|\bexport\s+(?:[\w*${}\s,]+?\s+)?from\s+|\brequire\s*\(\s*|\bimport\s*\(\s*)(['"])([^'"\n]+)\1""")


def _rel(path, root):
    return os.path.relpath(path, root).replace(os.sep, "/")


def walk_sources(root, area=None, with_tests=False, exclude=()):
    """(relative paths, truncated). Skips vendored and build directories; tests only with with_tests."""
    start = os.path.join(root, area) if area else root
    found, truncated = [], False
    for dirpath, dirnames, filenames in os.walk(start):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.endswith(".egg-info"))
        for name in sorted(filenames):
            ext = os.path.splitext(name)[1]
            if ext not in PY_EXT and ext not in JS_EXT:
                continue
            if name.endswith(".d.ts"):
                continue
            rel = _rel(os.path.join(dirpath, name), root)
            if TEST_RE.search(rel) and not with_tests:
                continue
            if any(fnmatch.fnmatch(rel, g) or rel.startswith(g.rstrip("/*") + "/") for g in exclude):
                continue
            try:
                if os.path.getsize(os.path.join(root, rel)) > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            if len(found) >= MAX_FILES:
                return found, True
            found.append(rel)
    return found, truncated


def area_of(rel):
    parts = rel.split("/")
    if len(parts) == 1:
        return "(root)"
    if parts[0] in CONTAINERS and len(parts) > 2:
        return parts[0] + "/" + parts[1]
    return parts[0]


def assign_areas(rels):
    """{path: area}. Start with the top-level split; while it is too coarse (under 6 areas and one holds over 40% of
    the files) split the biggest area into its sub-directories, so a scan of one package still has parts to look at."""
    amap = {r: area_of(r) for r in rels}
    for _ in range(4):
        count = {}
        for a in amap.values():
            count[a] = count.get(a, 0) + 1
        big = max(count, key=lambda a: count[a]) if count else None
        if big is None or len(count) >= 6 or count[big] * 10 <= len(amap) * 4:
            break
        members = [r for r, a in amap.items() if a == big]
        depth = len(big.split("/")) if big != "(root)" else 0
        subs = {r: (r.split("/")[depth] if len(r.split("/")) > depth + 1 else None) for r in members}
        if len({v for v in subs.values() if v}) < 2:
            break
        for r in members:
            amap[r] = big + "/" + subs[r] if subs[r] else (big if big != "(root)" else "(root)")
    return amap


def module_of(rel):
    d = os.path.dirname(rel)
    return d if d else "(root)"


def read_text(root, rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


# ---------------------------------------------------------------- Python

def _py_names(rel, files_set):
    """Dotted names a Python file can be imported as: from the repo root, and from its topmost package parent."""
    names = set()
    parts = rel[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts:
        return names
    names.add(".".join(parts))
    # climb to the topmost package, so src/pkg/mod.py is also importable as pkg.mod
    pkg_dirs = rel.split("/")[:-1]
    i = len(pkg_dirs)
    while i > 0 and "/".join(pkg_dirs[:i]) + "/__init__.py" in files_set:
        i -= 1
    tail = pkg_dirs[i:]
    base = tail + ([] if rel.endswith("/__init__.py") else [os.path.basename(rel)[:-3]])
    if base:
        names.add(".".join(base))
    # src layout without __init__ at the top
    if parts[0] in ("src", "lib") and len(parts) > 1:
        names.add(".".join(parts[1:]))
    return names


def py_imports(text, rel):
    """[(dotted candidates, line, relative)]: candidates are tried in order, each cut back to the longest known module."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    out = []
    pkg_parts = os.path.dirname(rel).split("/") if os.path.dirname(rel) else []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.append(([a.name], node.lineno, False))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg_parts[: len(pkg_parts) - (node.level - 1)] if node.level - 1 <= len(pkg_parts) else []
                prefix = ".".join(base + ([node.module] if node.module else []))
            else:
                prefix = node.module or ""
            cands = []
            for a in node.names:
                if a.name != "*":
                    cands.append(f"{prefix}.{a.name}" if prefix else a.name)
            if prefix:
                cands.append(prefix)
            out.append((cands, node.lineno, bool(node.level)))
    return out


# ---------------------------------------------------------------- JS / TS

def js_imports(text):
    out = []
    for m in JS_IMPORT_RE.finditer(text):
        out.append((m.group(2), text.count("\n", 0, m.start()) + 1))
    return out


def resolve_js(spec, rel, files_set):
    base = os.path.normpath(os.path.join(os.path.dirname(rel), spec)).replace(os.sep, "/")
    stem, ext = os.path.splitext(base)
    cands = [base]
    if ext in (".js", ".jsx", ".mjs", ".cjs"):  # TypeScript imports written with the compiled extension
        cands += [stem + e for e in (".ts", ".tsx")]
    cands += [base + e for e in JS_EXT] + [base + "/index" + e for e in JS_EXT]
    for c in cands:
        if c in files_set:
            return c
    return None


def workspace_packages(root, files_set):
    """{package name: entry file} from package.json files that sit in a scanned directory."""
    pk = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        if "package.json" not in filenames:
            continue
        try:
            with open(os.path.join(dirpath, "package.json"), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        name = data.get("name") if isinstance(data, dict) else None
        if not isinstance(name, str):
            continue
        d = _rel(dirpath, root)
        d = "" if d == "." else d
        cands = []
        for key in ("source", "module", "main", "types"):
            v = data.get(key)
            if isinstance(v, str):
                cands.append(v)
        cands += ["src/index", "index", "lib/index"]
        for c in cands:
            p = os.path.normpath(os.path.join(d, c)).replace(os.sep, "/")
            stem = os.path.splitext(p)[0]
            for q in [p] + [stem + e for e in JS_EXT] + [p + e for e in JS_EXT] + [p + "/index" + e for e in JS_EXT]:
                if q in files_set:
                    pk[name] = q
                    break
            if name in pk:
                break
    return pk


def external_name(spec):
    if spec.startswith("@"):
        return "/".join(spec.split("/")[:2])
    return spec.split("/")[0]


# ---------------------------------------------------------------- graph

def tarjan(nodes, adj):
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = [0]

    def strong(v):
        work = [(v, iter(adj.get(v, ())))]
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        while work:
            node, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(adj.get(w, ()))))
                    advanced = True
                    break
                elif w in on:
                    low[node] = min(low[node], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                out.append(sorted(comp))

    for v in nodes:
        if v not in index:
            strong(v)
    return out


def layers(nodes, edges):
    """Longest-path layer per node on the graph with cycles collapsed; layer 0 = nothing depends on it."""
    adj = {n: set() for n in nodes}
    for a, b in edges:
        if a in adj and b in adj and a != b:
            adj[a].add(b)
    comps = tarjan(nodes, adj)
    comp_of = {n: i for i, c in enumerate(comps) for n in c}
    cadj = {i: set() for i in range(len(comps))}
    for a in adj:
        for b in adj[a]:
            if comp_of[a] != comp_of[b]:
                cadj[comp_of[a]].add(comp_of[b])
    indeg = {i: 0 for i in cadj}
    for i in cadj:
        for j in cadj[i]:
            indeg[j] += 1
    layer = {i: 0 for i in cadj}
    ready = [i for i in cadj if indeg[i] == 0]
    while ready:
        i = ready.pop()
        for j in cadj[i]:
            layer[j] = max(layer[j], layer[i] + 1)
            indeg[j] -= 1
            if indeg[j] == 0:
                ready.append(j)
    return {n: layer[comp_of[n]] for n in nodes}, [c for c in comps if len(c) > 1]


def build_graph(root, area=None, with_tests=False, exclude=()):
    root = os.path.abspath(root)
    sources, truncated = walk_sources(root, area, with_tests, exclude)
    files_set = set(sources)
    py_index = {}
    for rel in sources:
        if rel.endswith(".py"):
            for n in _py_names(rel, files_set):
                py_index.setdefault(n, rel)
    pkgs = workspace_packages(root, files_set)
    amap = assign_areas(sources)
    stems = {}
    for rel in sources:
        if rel.endswith(".py") and not rel.endswith("__init__.py"):
            stems.setdefault(os.path.basename(rel)[:-3], []).append(rel)
    files = {}
    edges = {}  # (src file, dst file) -> [evidence]
    external = {}  # area -> {name: count}

    def add_edge(src, dst, line):
        if src == dst:
            return
        ev = edges.setdefault((src, dst), [])
        if len(ev) < MAX_EVIDENCE:
            ev.append(f"{src}:{line}")

    for rel in sources:
        text = read_text(root, rel)
        loc = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
        files[rel] = {"id": rel, "module": module_of(rel), "area": amap[rel], "loc": loc,
                      "lang": "py" if rel.endswith(".py") else "js", "entry": False}
        if rel.endswith(".py"):
            if re.search(r"^if\s+__name__\s*==", text, re.M):
                files[rel]["entry"] = True
            for cands, line, relative in py_imports(text, rel):
                hit = None
                for c in cands:
                    parts = c.split(".")
                    while parts:
                        hit = py_index.get(".".join(parts))
                        if hit:
                            break
                        parts.pop()
                    if hit:
                        break
                if not hit and not relative:  # script style: a sibling file, or a file name that is unique in the repo
                    for c in cands:
                        top = c.split(".")[0]
                        sib = os.path.join(os.path.dirname(rel), top + ".py").replace(os.sep, "/")
                        if sib in files_set:
                            hit = sib
                        elif top not in STDLIB and len(stems.get(top, ())) == 1:
                            hit = stems[top][0]
                        if hit:
                            break
                if hit:
                    add_edge(rel, hit, line)
                elif cands and not relative:
                    top = cands[-1].split(".")[0]
                    if top and top not in STDLIB:
                        a = files[rel]["area"]
                        external.setdefault(a, {})
                        external[a][top] = external[a].get(top, 0) + 1
        else:
            for spec, line in js_imports(text):
                if spec.startswith("."):
                    hit = resolve_js(spec, rel, files_set)
                    if hit:
                        add_edge(rel, hit, line)
                elif spec.startswith("node:"):
                    continue
                else:
                    name = external_name(spec)
                    if name in pkgs:
                        add_edge(rel, pkgs[name], line)
                    else:
                        a = files[rel]["area"]
                        external.setdefault(a, {})
                        external[a][name] = external[a].get(name, 0) + 1

    fin, fout = {}, {}
    for (a, b) in edges:
        fout[a] = fout.get(a, 0) + 1
        fin[b] = fin.get(b, 0) + 1
    for rel, f in files.items():
        f["fan_in"], f["fan_out"] = fin.get(rel, 0), fout.get(rel, 0)
        base = os.path.splitext(os.path.basename(rel))[0]
        if not f["entry"] and f["fan_in"] == 0 and base in ENTRY_NAMES:
            f["entry"] = True

    def aggregate(key_of):
        agg = {}
        for (a, b), ev in edges.items():
            ka, kb = key_of(files[a]), key_of(files[b])
            if ka == kb:
                continue
            e = agg.setdefault((ka, kb), {"from": ka, "to": kb, "count": 0, "evidence": []})
            e["count"] += 1
            for x in ev:
                if len(e["evidence"]) < MAX_EVIDENCE:
                    e["evidence"].append(x)
        return sorted(agg.values(), key=lambda e: (-e["count"], e["from"], e["to"]))

    area_edges = aggregate(lambda f: f["area"])
    mod_edges = aggregate(lambda f: f["module"])
    areas, modules = {}, {}
    for f in files.values():
        a = areas.setdefault(f["area"], {"id": f["area"], "files": 0, "loc": 0, "modules": set(), "entry_points": []})
        a["files"] += 1
        a["loc"] += f["loc"]
        a["modules"].add(f["module"])
        if f["entry"]:
            a["entry_points"].append(f["id"])
        m = modules.setdefault(f["module"], {"id": f["module"], "area": f["area"], "files": 0, "loc": 0})
        m["files"] += 1
        m["loc"] += f["loc"]
    a_layer, a_cycles = layers(list(areas), [(e["from"], e["to"]) for e in area_edges])
    m_layer, m_cycles = layers(list(modules), [(e["from"], e["to"]) for e in mod_edges])
    for a in areas.values():
        a["modules"] = sorted(a["modules"])
        a["entry_points"] = sorted(a["entry_points"])[:8]
        a["layer"] = a_layer[a["id"]]
        a["fan_in"] = sum(1 for e in area_edges if e["to"] == a["id"])
        a["fan_out"] = sum(1 for e in area_edges if e["from"] == a["id"])
        ext = external.get(a["id"], {})
        a["external"] = [k for k, _ in sorted(ext.items(), key=lambda kv: (-kv[1], kv[0]))[:8]]
    for m in modules.values():
        m["layer"] = m_layer[m["id"]]
        m["fan_in"] = sum(1 for e in mod_edges if e["to"] == m["id"])
        m["fan_out"] = sum(1 for e in mod_edges if e["from"] == m["id"])
    ranked = sorted(files.values(), key=lambda f: (-f["fan_in"], f["id"]))
    hotspots = [{"id": f["id"], "fan_in": f["fan_in"], "loc": f["loc"]} for f in ranked if f["fan_in"] >= 3][:10]
    orphans = sorted(f["id"] for f in files.values() if f["fan_in"] == 0 and f["fan_out"] == 0 and not f["entry"])[:30]
    langs = {}
    for f in files.values():
        langs[f["lang"]] = langs.get(f["lang"], 0) + 1
    return {
        "version": 1,
        "root": os.path.basename(root) or root,
        "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "scope": area or ".",
        "stats": {"files": len(files), "loc": sum(f["loc"] for f in files.values()), "areas": len(areas),
                  "modules": len(modules), "file_edges": len(edges), "languages": langs, "truncated": truncated,
                  "tests_included": bool(with_tests)},
        "areas": sorted(areas.values(), key=lambda a: (a["layer"], -a["loc"], a["id"])),
        "modules": sorted(modules.values(), key=lambda m: m["id"]),
        "files": sorted(files.values(), key=lambda f: f["id"]),
        "edges": {"area": area_edges, "module": mod_edges,
                  "file": [{"from": a, "to": b, "evidence": ev} for (a, b), ev in sorted(edges.items())]},
        "cycles": {"areas": a_cycles, "modules": m_cycles[:20]},
        "hotspots": hotspots,
        "orphans": orphans,
        "limits": ["Only static imports are seen: dynamic imports with a variable, config-driven wiring, HTTP calls and "
                   "events are not edges until a subagent finds them (dashed).",
                   "TypeScript path aliases (tsconfig paths) are not resolved; such imports count as external."],
    }


def split_batches(graph, n):
    """Balanced split of areas into at most n lists by lines of code (largest first)."""
    n = max(1, min(int(n), 6))
    areas = sorted(graph["areas"], key=lambda a: (-a["loc"], a["id"]))
    batches = [[] for _ in range(min(n, max(1, len(areas))))]
    load = [0] * len(batches)
    for a in areas:
        i = load.index(min(load))
        batches[i].append(a["id"])
        load[i] += a["loc"]
    return [{"areas": b, "loc": load[i]} for i, b in enumerate(batches) if b]
