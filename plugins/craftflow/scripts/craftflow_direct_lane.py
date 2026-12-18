#!/usr/bin/env python3
"""DIRECT lane helper (lean-harness step 4; skills/_shared/route-direct.md).

The router runs a small, clear BUILD or DEBUG request inline, with no workflow artifact or agents. This script gives
that lane its two deterministic pieces:

  log    append a `route_lane` row to the hook event log (start, done or escalated, with a reason), so lane use and
         escalation rates can be counted later. Fail-open: a log that cannot be written never blocks the work.
  scope  count the source files the working tree changes against HEAD (tests, docs and lockfiles excluded) and exit 1
         when the change outgrew the lane (more than --max-files, default 3), so escalation does not rest on judgment.
  report summarize logged lane rows: counts per workflow and outcome, and escalation reasons.

Usage:
  craftflow_direct_lane.py log --workflow BUILD|DEBUG --outcome start|done|escalated [--reason TEXT]
  craftflow_direct_lane.py scope [--root DIR] [--max-files N] [--json]
  craftflow_direct_lane.py report [--log PATH] [--json]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from craftflow_hooklib import log_event, logs_dir

WORKFLOWS = ("BUILD", "DEBUG")
OUTCOMES = ("start", "done", "escalated")
DEFAULT_MAX_FILES = 3
_NOT_SOURCE = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|docs?)/"
    r"|(^|/)test_[^/]*$|_test\.[^/]+$|\.(test|spec)\.[^/]+$"
    r"|\.(md|rst|txt)$"
    r"|(^|/)(package-lock\.json|pnpm-lock\.yaml|yarn\.lock|poetry\.lock|uv\.lock|Cargo\.lock)$"
    r"|(^|/)\.craftflow/"
)


def lane_payload(workflow: str, outcome: str, reason: str = "") -> dict:
    payload = {"lane": "direct", "workflow": workflow, "outcome": outcome}
    if reason:
        payload["reason"] = reason[:200]
    return payload


def shadow_row(workflow: str, root: Path) -> dict:
    """The Stage B row for one finished DIRECT turn (ADR-0093 amendment): the turn agrees with the lane when the working
    tree still has at most DEFAULT_MAX_FILES source changes, disagrees when the change outgrew the lane yet was reported
    done instead of escalated, and is unjudged (`agree: null`) when git cannot say. Each turn is its own `direct:<id>`
    workflow, so it counts toward the 20 when it agrees."""
    import uuid

    row = {"workflow": "direct:" + uuid.uuid4().hex[:12], "source": "direct_lane", "machine": "direct-lane",
           "state": "done", "next": None, "expected": [], "agent": "router", "verdict": workflow, "agree": None,
           "note": None}
    try:
        result = scope_result(changed_paths(root), DEFAULT_MAX_FILES)
    except (OSError, subprocess.CalledProcessError):
        row["note"] = "unjudged: git could not list the changes"
        return row
    row["agree"] = result["within"]
    row["note"] = f"{result['count']} source file(s) changed, limit {DEFAULT_MAX_FILES}"
    return row


def is_source(path: str) -> bool:
    return not _NOT_SOURCE.search(path.replace("\\", "/"))


def changed_paths(root: Path) -> list:
    """Tracked changes against HEAD plus untracked, non-ignored files."""
    def git(*args: str) -> list:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout
        return [line for line in out.splitlines() if line]
    paths = set(git("diff", "--name-only", "HEAD"))
    paths.update(git("ls-files", "--others", "--exclude-standard"))
    return sorted(paths)


def scope_result(paths: list, max_files: int) -> dict:
    source = [p for p in paths if is_source(p)]
    return {"source_files": source, "count": len(source), "max_files": max_files, "within": len(source) <= max_files}


def summarize(rows: list) -> dict:
    lane_rows = [r for r in rows if r.get("event") == "route_lane" and r.get("lane") == "direct"]
    by = Counter((r.get("workflow"), r.get("outcome")) for r in lane_rows)
    reasons = Counter(r.get("reason", "") for r in lane_rows if r.get("outcome") == "escalated")
    starts = sum(v for (_, o), v in by.items() if o == "start")
    escalated = sum(v for (_, o), v in by.items() if o == "escalated")
    return {
        "rows": len(lane_rows),
        "by_workflow_outcome": {f"{w}/{o}": v for (w, o), v in sorted(by.items())},
        "escalation_rate": round(escalated / starts, 3) if starts else None,
        "escalation_reasons": dict(reasons.most_common()),
    }


def read_rows(path: Path) -> list:
    rows = []
    try:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    lg = sub.add_parser("log")
    lg.add_argument("--workflow", required=True, choices=WORKFLOWS)
    lg.add_argument("--outcome", required=True, choices=OUTCOMES)
    lg.add_argument("--reason", default="")
    sc = sub.add_parser("scope")
    sc.add_argument("--root", default=".")
    sc.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    sc.add_argument("--json", action="store_true")
    rp = sub.add_parser("report")
    rp.add_argument("--log")
    rp.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "log":
        written = log_event("route_lane", lane_payload(args.workflow, args.outcome, args.reason))
        if args.outcome == "done" and written:
            log_event("machine_shadow", shadow_row(args.workflow, Path(".")))  # fail-open like log_event
        print(f"direct lane {args.workflow} {args.outcome}" + ("" if written else " (not logged)"))
        return 0
    if args.cmd == "scope":
        try:
            result = scope_result(changed_paths(Path(args.root)), args.max_files)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"scope: git failed: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(result))
        else:
            verdict = "within the DIRECT lane" if result["within"] else "outgrew the DIRECT lane: escalate"
            print(f"{result['count']} source file(s) changed, limit {result['max_files']}: {verdict}")
            for path in result["source_files"]:
                print(f"  {path}")
        return 0 if result["within"] else 1
    log = Path(args.log) if args.log else logs_dir() / "craftflow-hook-events.log"
    report = summarize(read_rows(log))
    if args.json:
        print(json.dumps(report))
    else:
        print(f"DIRECT lane rows: {report['rows']}, escalation rate: {report['escalation_rate']}")
        for key, count in report["by_workflow_outcome"].items():
            print(f"  {key}: {count}")
        for reason, count in report["escalation_reasons"].items():
            print(f"  escalated x{count}: {reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
