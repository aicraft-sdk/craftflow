#!/usr/bin/env python3
"""DIRECT lane helper (lean-harness step 4; skills/_shared/route-direct.md).

The router runs a small, clear BUILD or DEBUG request inline, with no workflow artifact or agents. This script gives
that lane its two deterministic pieces:

  log    append a `route_lane` row to the hook event log (start, done or escalated, with a reason), so lane use and
         escalation rates can be counted later. Fail-open: a log that cannot be written never blocks the work.
  scope  count the source files the working tree changes against HEAD (tests, docs and lockfiles excluded) and exit 1
         when the change outgrew the lane (more than --max-files, default 3) or touched a high-risk item (see risk),
         so escalation does not rest on judgment.
  risk   name the high-risk items the change touches and exit 1 when there is one: data or irreversible effects,
         security, dependencies, delivery (CI, build, deploy). The request-text keyword scan misses a risky change
         asked for in plain words ("fix the login redirect"); this looks at the change itself. Fast-path BUILD runs it
         after the builder: a hit spawns reviewer + hunter before the verifier.
  report summarize logged lane rows: counts per workflow and outcome, and escalation reasons.

Usage:
  craftflow_direct_lane.py log --workflow BUILD|DEBUG --outcome start|done|escalated [--reason TEXT]
  craftflow_direct_lane.py scope [--root DIR] [--max-files N] [--json]
  craftflow_direct_lane.py risk [--root DIR] [--json]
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

# High-risk items (after Gentle-AI's routing rules): a change that touches one earns an independent review.
_RISK_PATHS = (
    ("delivery", re.compile(r"(^|/)(\.github/workflows|\.gitlab-ci\.yml|\.circleci|Jenkinsfile|azure-pipelines\.yml"
                            r"|Dockerfile|docker-compose[^/]*\.ya?ml|deploy|terraform|helm|k8s|kubernetes)(/|$|\.)",
                            re.I)),
    ("dependencies", re.compile(r"(^|/)(package\.json|pyproject\.toml|requirements[^/]*\.txt|setup\.(py|cfg)|go\.mod"
                                r"|Cargo\.toml|Gemfile|pom\.xml|build\.gradle(\.kts)?|composer\.json)$", re.I)),
    ("data", re.compile(r"(^|/)(migrations?|schema\.prisma)(/|$)|\.sql$", re.I)),
    ("security", re.compile(r"(^|[/_.-])(auth|authn|authz|authenticat\w*|authoriz\w*|login|oauth|sso|security|crypto"
                            r"|secrets?|credentials?|passwords?|permissions?|acl)([/_.-]|$)", re.I)),
)
_RISK_LINES = (
    ("data", re.compile(r"\b(drop|alter|truncate)\s+table\b|\bdelete\s+from\b|\brm\s+-[a-z]*r[a-z]*f", re.I)),
    ("security", re.compile(r"\b(password|passwd|secret|private[_ ]key|api[_-]?key|jwt|oauth|bcrypt)\b"
                            r"|verify\s*=\s*False", re.I)),
)


def added_lines(root: Path, path: str) -> list:
    """Lines the change adds to one file: diff against HEAD, or the whole file when it is untracked."""
    out = subprocess.run(["git", "-C", str(root), "diff", "--unified=0", "HEAD", "--", path],
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    if out:
        return [ln[1:] for ln in out.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    try:
        return (root / path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def risk_result(root: Path, paths: list) -> dict:
    hits = []
    for path in paths:
        norm = path.replace("\\", "/")
        if norm.startswith(".craftflow/"):
            continue
        for item, rx in _RISK_PATHS:
            if rx.search(norm):
                hits.append({"item": item, "path": norm, "why": "path"})
        if not is_source(norm):
            continue
        lines = added_lines(root, path)
        for item, rx in _RISK_LINES:
            match = next((m for m in (rx.search(ln) for ln in lines) if m), None)
            if match:
                hits.append({"item": item, "path": norm, "why": match.group(0).strip()[:40]})
    return {"items": sorted({h["item"] for h in hits}), "hits": hits, "risky": bool(hits)}


def lane_payload(workflow: str, outcome: str, reason: str = "") -> dict:
    payload = {"lane": "direct", "workflow": workflow, "outcome": outcome}
    if reason:
        payload["reason"] = reason[:200]
    return payload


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
    rk = sub.add_parser("risk")
    rk.add_argument("--root", default=".")
    rk.add_argument("--json", action="store_true")
    rp = sub.add_parser("report")
    rp.add_argument("--log")
    rp.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "log":
        written = log_event("route_lane", lane_payload(args.workflow, args.outcome, args.reason))
        print(f"direct lane {args.workflow} {args.outcome}" + ("" if written else " (not logged)"))
        return 0
    if args.cmd in ("scope", "risk"):
        root = Path(args.root)
        try:
            paths = changed_paths(root)
            risk = risk_result(root, paths)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"{args.cmd}: git failed: {exc}", file=sys.stderr)
            return 2
        if args.cmd == "risk":
            print(json.dumps(risk) if args.json else
                  ("high-risk items: " + ", ".join(f"{h['item']} ({h['path']}: {h['why']})" for h in risk["hits"])
                   if risk["risky"] else "no high-risk item touched"))
            return 1 if risk["risky"] else 0
        result = scope_result(paths, args.max_files)
        result["risk_items"] = risk["items"]
        within = result["within"] and not risk["risky"]
        if args.json:
            print(json.dumps(result))
        else:
            verdict = "within the DIRECT lane" if result["within"] else "outgrew the DIRECT lane: escalate"
            print(f"{result['count']} source file(s) changed, limit {result['max_files']}: {verdict}")
            for path in result["source_files"]:
                print(f"  {path}")
            if risk["risky"]:
                print("touched high-risk items: " + ", ".join(risk["items"]) + ": escalate")
        return 0 if within else 1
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
