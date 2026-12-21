#!/usr/bin/env python3
"""/craftflow:map: a deterministic dependency graph of a repository, plus an interactive HTML page built from it.

  craftflow_map.py scan   [--root DIR] [--area PATH] [--out DIR] [--with-tests] [--exclude GLOBS] [--agents N]
  craftflow_map.py render [--root DIR] [--out DIR] [--no-annotations]

`scan` reads source files (Python, JavaScript, TypeScript), resolves imports to files inside the repository and writes
<out>/graph.json (default <root>/.craftflow/architecture). It prints one JSON object: totals, areas and a balanced
split of the areas into at most N batches for exploring subagents. Every edge carries file:line evidence. It never
runs repository code and makes no network call and no model call.

`render` reads graph.json and, if present, annotations.json (written by the /craftflow:map skill from the subagents'
answers), drops annotations that do not name real files, and writes <out>/index.html: one self-contained page (no
external script, font or image) with three drill-down levels: areas, modules, files.

annotations.json: {"summary": [str, ...], "reading_order": [area id, ...],
  "areas": {id: {"purpose": str, "entry_points": [path, ...], "notes": str}},
  "modules": {id: {"purpose": str}},
  "extra_edges": [{"from": id, "to": id, "kind": "runtime|config|event|ipc|shell|http", "why": str,
                   "evidence": "path:line"}]}
Extra edges are links the import scan cannot see; one without an existing `path:line` is dropped.
"""
import argparse
import json
import os
import sys

from craftflow_map_graph import build_graph, split_batches

# ---------------------------------------------------------------- annotations

def clean_annotations(raw, graph, root):
    """Keep only what points at real things. Returns (annotations, dropped list of reasons)."""
    dropped = []
    area_ids = {a["id"] for a in graph["areas"]}
    mod_ids = {m["id"] for m in graph["modules"]}
    ids = area_ids | mod_ids
    out = {"summary": [], "reading_order": [], "areas": {}, "modules": {}, "extra_edges": []}
    if not isinstance(raw, dict):
        return out, ["annotations.json is not an object"]
    s = raw.get("summary")
    if isinstance(s, list):
        out["summary"] = [str(x)[:240] for x in s if isinstance(x, str)][:6]
    ro = raw.get("reading_order")
    if isinstance(ro, list):
        out["reading_order"] = [x for x in ro if x in area_ids]
    for key, valid in (("areas", area_ids), ("modules", mod_ids)):
        block = raw.get(key)
        if isinstance(block, dict):
            for k, v in block.items():
                if k in valid and isinstance(v, dict):
                    item = {"purpose": str(v.get("purpose", ""))[:300]}
                    if key == "areas":
                        eps = [e for e in v.get("entry_points", []) if isinstance(e, str)
                               and os.path.isfile(os.path.join(root, e))]
                        item["entry_points"] = eps[:8]
                        item["notes"] = str(v.get("notes", ""))[:300]
                    out[key][k] = item
                else:
                    dropped.append(f"{key[:-1]} {k!r} is not in the scan")
    for e in raw.get("extra_edges", []) if isinstance(raw.get("extra_edges"), list) else []:
        if not isinstance(e, dict):
            continue
        ev = str(e.get("evidence", ""))
        path, _, line = ev.rpartition(":")
        if e.get("from") not in ids or e.get("to") not in ids or e.get("from") == e.get("to"):
            dropped.append(f"edge {e.get('from')!r} -> {e.get('to')!r}: unknown or equal ends")
        elif not (path and line.isdigit() and os.path.isfile(os.path.join(root, path))):
            dropped.append(f"edge {e.get('from')!r} -> {e.get('to')!r}: no existing path:line evidence")
        else:
            out["extra_edges"].append({"from": e["from"], "to": e["to"], "kind": str(e.get("kind", "runtime"))[:12],
                                       "why": str(e.get("why", ""))[:200], "evidence": ev})
    return out, dropped


def main(argv=None):
    ap = argparse.ArgumentParser(prog="craftflow_map.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("scan", "render"):
        p = sub.add_parser(name)
        p.add_argument("--root", default=".")
        p.add_argument("--out", default=None)
    sub.choices["scan"].add_argument("--area", default=None, help="only this sub-path of the root")
    sub.choices["scan"].add_argument("--exclude", default="", help="comma-separated path prefixes or globs to skip")
    sub.choices["scan"].add_argument("--with-tests", action="store_true")
    sub.choices["scan"].add_argument("--agents", type=int, default=6)
    sub.choices["render"].add_argument("--no-annotations", action="store_true")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    out = os.path.abspath(args.out) if args.out else os.path.join(root, ".craftflow", "architecture")
    os.makedirs(out, exist_ok=True)
    if args.cmd == "scan":
        graph = build_graph(root, args.area, args.with_tests, [g for g in args.exclude.split(",") if g])
        with open(os.path.join(out, "graph.json"), "w", encoding="utf-8") as f:
            json.dump(graph, f, ensure_ascii=False)
        brief = {"graph": os.path.join(out, "graph.json"), "stats": graph["stats"],
                 "areas": [{k: a[k] for k in ("id", "files", "loc", "layer", "fan_in", "fan_out", "entry_points",
                                              "external")} for a in graph["areas"]],
                 "batches": split_batches(graph, args.agents), "cycles": graph["cycles"]["areas"],
                 "hotspots": graph["hotspots"][:5]}
        print(json.dumps(brief, ensure_ascii=False, indent=1))
        return 0
    gpath = os.path.join(out, "graph.json")
    if not os.path.isfile(gpath):
        print("no graph.json: run `scan` first", file=sys.stderr)
        return 2
    with open(gpath, encoding="utf-8") as f:
        graph = json.load(f)
    ann, dropped = {"summary": [], "reading_order": [], "areas": {}, "modules": {}, "extra_edges": []}, []
    apath = os.path.join(out, "annotations.json")
    if not args.no_annotations and os.path.isfile(apath):
        try:
            with open(apath, encoding="utf-8") as f:
                ann, dropped = clean_annotations(json.load(f), graph, root)
        except (OSError, ValueError) as exc:
            dropped = [f"annotations.json unreadable: {exc}"]
    try:
        from craftflow_map_render import render_html
    except ImportError:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from craftflow_map_render import render_html
    html = render_html(graph, ann)
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    print(json.dumps({"page": os.path.join(out, "index.html"), "annotated_areas": len(ann["areas"]),
                      "extra_edges": len(ann["extra_edges"]), "dropped": dropped}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
