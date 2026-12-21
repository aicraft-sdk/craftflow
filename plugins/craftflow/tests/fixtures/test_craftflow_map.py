#!/usr/bin/env python3
"""Tests for /craftflow:map: scripts/craftflow_map.py (import graph, annotations check) and craftflow_map_render.py.

Run: python3 tests/fixtures/test_craftflow_map.py
"""
from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
cm = importlib.import_module("craftflow_map")
graph_mod = importlib.import_module("craftflow_map_graph")
render = importlib.import_module("craftflow_map_render")
MAP = SCRIPTS / "craftflow_map.py"

_passes = 0
_errors: list = []


def check(name, cond, detail=""):
    global _passes
    if cond:
        _passes += 1
        print(f"ok   {name}")
    else:
        _errors.append(name)
        print(f"FAIL {name}: {detail}")


def put(root: Path, rel: str, text: str):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def make_repo(root: Path):
    # Python: api -> core -> util, plus a cycle between billing and core via from-imports and a relative import
    put(root, "svc/api/__init__.py", "")
    put(root, "svc/api/routes.py", "from svc.core import engine\nimport requests\n\nif __name__ == '__main__':\n    pass\n")
    put(root, "svc/core/__init__.py", "")
    put(root, "svc/core/engine.py", "from svc.util.text import slug\nfrom . import billing\n")
    put(root, "svc/core/billing.py", "from svc.core.engine import run\n")
    put(root, "svc/util/__init__.py", "")
    put(root, "svc/util/text.py", "import os\n\ndef slug(s):\n    return s\n")
    put(root, "scripts/tool_a.py", "import tool_b\n")  # script style: sibling by bare name
    put(root, "scripts/tool_b.py", "x = 1\n")
    # JS/TS: web -> @acme/ui (workspace package) and relative imports with .js written for .ts files
    put(root, "packages/ui/package.json", json.dumps({"name": "@acme/ui", "main": "src/index.ts"}))
    put(root, "packages/ui/src/index.ts", "export * from './button.js'\n")
    put(root, "packages/ui/src/button.ts", "export const b = 1\n")
    put(root, "apps/web/src/main.ts", "import { b } from '@acme/ui'\nimport fs from 'node:fs'\nimport react from 'react'\nconst x = require('./local')\n")
    put(root, "apps/web/src/local.ts", "export default 1\n")
    # ignored
    put(root, "node_modules/dep/index.js", "module.exports = 1\n")
    put(root, "svc/tests/test_engine.py", "from svc.core import engine\n")
    put(root, "dist/out.js", "import '../apps/web/src/main'\n")


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "repo"
        make_repo(root)
        g = cm.build_graph(str(root))
        files = {f["id"]: f for f in g["files"]}
        edges = {(e["from"], e["to"]): e for e in g["edges"]["file"]}

        check("skips_vendored_tests_and_build", not any(f.startswith(("node_modules/", "dist/")) or "/tests/" in f for f in files), sorted(files))
        check("with_tests_includes_tests", any("/tests/" in f["id"] for f in cm.build_graph(str(root), with_tests=True)["files"]))
        check("py_absolute_from_import", ("svc/api/routes.py", "svc/core/engine.py") in edges, list(edges))
        check("py_relative_import", ("svc/core/engine.py", "svc/core/billing.py") in edges)
        check("py_script_style_sibling", ("scripts/tool_a.py", "scripts/tool_b.py") in edges)
        check("js_workspace_package", ("apps/web/src/main.ts", "packages/ui/src/index.ts") in edges, list(edges))
        check("js_dot_js_resolves_to_ts", ("packages/ui/src/index.ts", "packages/ui/src/button.ts") in edges)
        check("js_require_relative", ("apps/web/src/main.ts", "apps/web/src/local.ts") in edges)
        check("evidence_has_file_line", edges[("svc/api/routes.py", "svc/core/engine.py")]["evidence"] == ["svc/api/routes.py:1"],
              edges[("svc/api/routes.py", "svc/core/engine.py")])
        ext = {a["id"]: a["external"] for a in g["areas"]}
        check("external_packages_listed_not_stdlib", "requests" in ext.get("svc/api", ext.get("svc", [])) + sum(ext.values(), [])
              and "os" not in sum(ext.values(), []) and "node:fs" not in sum(ext.values(), []), ext)
        check("react_external", "react" in sum(ext.values(), []), ext)
        check("entry_detected", files["svc/api/routes.py"]["entry"] is True)
        check("fan_in_counted", files["svc/core/engine.py"]["fan_in"] >= 2, files["svc/core/engine.py"])
        agg = {(e["from"], e["to"]) for e in g["edges"]["area"]}
        check("area_edges_aggregate", any(a.startswith("svc") for a, _ in agg) or g["stats"]["areas"] >= 1, agg)

        # a real cycle: two modules importing each other
        put(root, "svc/a/x.py", "from svc.b import y\n")
        put(root, "svc/b/y.py", "from svc.a import x\n")
        g2 = cm.build_graph(str(root))
        check("cycle_found", any({"svc/a", "svc/b"} <= set(c) for c in g2["cycles"]["modules"] + g2["cycles"]["areas"]), g2["cycles"])

        # layers: consumer before foundation
        lay, comps = graph_mod.layers(["a", "b", "c"], [("a", "b"), ("b", "c")])
        check("layers_longest_path", lay == {"a": 0, "b": 1, "c": 2} and comps == [], lay)
        lay, comps = graph_mod.layers(["a", "b"], [("a", "b"), ("b", "a")])
        check("layers_survive_cycle", comps == [["a", "b"]] and lay["a"] == lay["b"], (lay, comps))

        # exclude
        g3 = cm.build_graph(str(root), exclude=["scripts"])
        check("exclude_prefix", not any(f["id"].startswith("scripts/") for f in g3["files"]))
        # batches
        b = cm.split_batches(g, 2)
        flat = sorted(a for x in b for a in x["areas"])
        check("batches_cover_every_area_once", flat == sorted(a["id"] for a in g["areas"]) and len(b) <= 2, b)
        check("batches_capped_at_6", len(cm.split_batches(g, 50)) <= 6)

        # annotations: real things stay, invented ones go
        ann_raw = {
            "summary": ["One line.", 5],
            "reading_order": ["svc/core", "nope"],
            "areas": {"svc/core": {"purpose": "Business rules.", "entry_points": ["svc/core/engine.py", "ghost.py"], "notes": "n"},
                      "ghost-area": {"purpose": "x"}},
            "modules": {"svc/core": {"purpose": "Engine and billing."}},
            "extra_edges": [
                {"from": "svc/api", "to": "svc/core", "kind": "http", "why": "calls it", "evidence": "svc/api/routes.py:1"},
                {"from": "svc/api", "to": "svc/core", "kind": "http", "why": "no evidence", "evidence": ""},
                {"from": "svc/api", "to": "svc/core", "kind": "http", "why": "bad file", "evidence": "nope.py:3"},
                {"from": "svc/api", "to": "unknown", "kind": "http", "why": "x", "evidence": "svc/api/routes.py:1"},
            ]}
        ann, dropped = cm.clean_annotations(ann_raw, g, str(root))
        check("ann_keeps_real", ann["areas"]["svc/core"]["entry_points"] == ["svc/core/engine.py"] and ann["reading_order"] == ["svc/core"]
              and ann["summary"] == ["One line."], ann)
        check("ann_keeps_only_edge_with_evidence", len(ann["extra_edges"]) == 1 and ann["extra_edges"][0]["why"] == "calls it", ann["extra_edges"])
        check("ann_reports_dropped", len(dropped) == 4, dropped)

        # CLI end to end
        out = Path(td) / "out"
        r = subprocess.run([sys.executable, str(MAP), "scan", "--root", str(root), "--out", str(out), "--agents", "3"],
                           capture_output=True, text=True)
        brief = json.loads(r.stdout) if r.returncode == 0 else {}
        check("cli_scan_prints_brief", r.returncode == 0 and brief.get("batches") and (out / "graph.json").is_file(), r.stderr)
        (out / "annotations.json").write_text(json.dumps(ann_raw), encoding="utf-8")
        r = subprocess.run([sys.executable, str(MAP), "render", "--root", str(root), "--out", str(out)], capture_output=True, text=True)
        page = (out / "index.html").read_text(encoding="utf-8") if (out / "index.html").is_file() else ""
        check("cli_render_writes_page", r.returncode == 0 and "<svg" not in page[:10] and "svc/core" in page, r.stderr)
        check("page_is_self_contained", not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", page) and "<link" not in page
              and "@import" not in page and "url(http" not in page and page.count("<script") == 2, "external reference found")
        check("page_data_cannot_close_script", "</script>" not in page.split('id="data"', 1)[1].split("</script>", 1)[0])
        r2 = subprocess.run([sys.executable, str(MAP), "render", "--root", str(root), "--out", str(Path(td) / "empty")], capture_output=True, text=True)
        check("render_without_graph_exit_2", r2.returncode == 2, r2.returncode)

        # hostile text from a repo or an agent stays inert
        evil = {"summary": ["</script><img src=x onerror=alert(1)>"], "areas": {"svc/core": {"purpose": "</script><b>x"}}}
        a2, _ = cm.clean_annotations(evil, g, str(root))
        html = render.render_html(g, a2)
        body = html.split('id="data"', 1)[1].split("</script>", 1)[0]
        check("hostile_annotation_escaped", "<img" not in body and "</script" not in body, body[:200])
        check("page_sets_text_not_markup", "innerHTML" not in html and "insertAdjacentHTML" not in html and "document.write" not in html)

    # skill wiring
    skill = (PLUGIN_ROOT / "skills" / "map" / "SKILL.md").read_text(encoding="utf-8")
    front = skill.split("---", 2)[1]
    check("skill_user_invocable_and_names_script", "craftflow_map.py" in skill and "user-invocable: false" not in front and "name: map" in front)
    check("skill_caps_agents_and_models", "Never more than 6" in skill and "sonnet" in skill and "--no-agents" in skill)
    check("explorer_prompt_exists", (PLUGIN_ROOT / "skills" / "map" / "references" / "explorer-prompt.md").is_file())
    src = MAP.read_text(encoding="utf-8")
    check("script_makes_no_network_or_model_call", not re.search(r"urllib|requests|http\.client|socket|subprocess", src))
    print(f"\n{_passes} passed, {len(_errors)} failed")
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
