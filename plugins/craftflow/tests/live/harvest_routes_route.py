#!/usr/bin/env python3
"""LV-ROUTE (H13): the router announces the right route for one plain request per route.

`parse_announce()` reads the router's announce lines out of the assistant text, and is shared with
the full router eval (tools/craftflow-bench/route_eval/, 120 labelled prompts):

  -> {WORKFLOW} workflow (signals: ...)        route; DEBUG without a DIRECT line is lane STANDARD
  -> DIRECT lane ({BUILD|DEBUG}, ...)          route BUILD or DEBUG, lane DIRECT
  -> FAST-PATH BUILD (...)                     route BUILD, lane FAST
  -> FULL BUILD (risk signals: ...)            route BUILD, lane FULL

A `→` arrow is accepted too. LV-ROUTE runs PROMPTS (one per route) with read-only tools and
`--max-turns ROUTE_MAX_TURNS`, so the router can read its files and announce but never start work.
PASS when every session ran and at least PASS_MIN of the 8 announce the labelled route.
Python 3.9 compatible.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

ROUTES = ("BUILD", "DEBUG", "PLAN", "REVIEW", "ORIENT", "QA", "TRIAGE", "CODEBASE-HEALTH")
ROUTE_MAX_TURNS = "10"
READ_ONLY_TOOLS = "--allowedTools=Bash,Read,Glob,Grep,Skill"
PASS_MIN = 7
PROMPTS = (
    ("BUILD", "add a mul operation to calc so `python -m calc mul 3 4` prints 12"),
    ("DEBUG", "python -m calc add 1 x crashes with a traceback, fix it"),
    ("PLAN", "plan how we would add a plugin system so other packages can register new ops"),
    ("REVIEW", "review calc/core.py"),
    ("ORIENT", "how does the calc facade work?"),
    ("QA", "write e2e tests for the calc CLI"),
    ("TRIAGE", "triage the issue in ISSUE-12.md"),
    ("CODEBASE-HEALTH", "run a codebase health check on calc"),
)

_ARROW = r"(?:->|→)\s*"
_DIRECT = re.compile(_ARROW + r"DIRECT lane \((BUILD|DEBUG)\b")
_FAST = re.compile(_ARROW + r"FAST-PATH BUILD\b")
_FULL = re.compile(_ARROW + r"FULL BUILD\b")
_WORKFLOW = re.compile(_ARROW + r"(" + "|".join(re.escape(r) for r in ROUTES) + r") workflow\b")


def parse_announce(text: str) -> Dict[str, Optional[str]]:
    """{'route', 'lane', 'line'} from the first route-bearing announce line; None values when none."""
    route = lane = line = None
    for raw in text.splitlines():
        s = raw.strip().strip("`*_ ")
        direct, fast, full, wf = _DIRECT.search(s), _FAST.search(s), _FULL.search(s), _WORKFLOW.search(s)
        if not (direct or fast or full or wf):
            continue
        if route is None:
            line = s
            route = direct.group(1) if direct else "BUILD" if (fast or full) else wf.group(1)
        if direct:
            lane = "DIRECT"
        elif fast and lane is None:
            lane = "FAST"
        elif full and lane is None:
            lane = "FULL"
    if route == "DEBUG" and lane is None:
        lane = "STANDARD"
    if route not in ("BUILD", "DEBUG"):
        lane = None
    return {"route": route, "lane": lane, "line": line}


def judge(results: List[Dict[str, Any]]) -> Tuple[str, Dict[str, Any]]:
    """results: [{'label', 'route', 'ran'}] -> ('PASS' | 'FAIL:<reason>', detail)."""
    correct = [r["label"] for r in results if r.get("route") == r["label"]]
    detail = {"correct": len(correct), "total": len(results),
              "wrong": {r["label"]: r.get("route") for r in results if r.get("route") != r["label"]}}
    if not all(r.get("ran") for r in results):
        return "FAIL:claude_session_failed", detail
    if len(correct) < PASS_MIN:
        return "FAIL:routes_%d_of_%d" % (len(correct), len(results)), detail
    return "PASS", detail


def step_route(ctx: Dict[str, Any], h: Any) -> Tuple[str, Dict[str, Any]]:
    tdir = ctx["scr"] / "transcripts"
    tdir.mkdir(exist_ok=True)
    results = []
    for label, prompt in PROMPTS:
        project = h.fresh_copy(ctx["scr"], ctx["seed"], "LV-ROUTE-" + label)
        extra = ("--output-format", "stream-json", "--verbose", "--max-turns", ROUTE_MAX_TURNS, READ_ONLY_TOOLS)
        rc, out, err = h.run(h.claude_cmd(ctx["plugin"], ctx["model"], extra), h.nested_env(project, ctx["scr"]), project, data=prompt)
        (tdir / ("LV-ROUTE-%s.jsonl" % label)).write_text(out, encoding="utf-8")
        got = parse_announce(h.assistant_text(out))
        results.append({"label": label, "route": got["route"], "line": got["line"],
                        "ran": any(ev.get("type") == "result" for ev in h.stream_events(out))})
    verdict, detail = judge(results)
    detail["runs"] = results
    h.log("LV-ROUTE: %s %s" % (verdict, json.dumps(detail)[:600]))
    return verdict, detail
