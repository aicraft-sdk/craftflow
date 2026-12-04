#!/usr/bin/env python3
"""LV-QA and LV-QA-ROUTE for the live driver `harvest_routes_roundtrip.py` (H11): the steps, the pure judges and a `--rejudge` entry.

The driver imports this module and hands each step its own helpers (`h` is the driver module), so there is no import cycle and the
driver stays inside its 500-line cap. Run directly only to judge a kept scratch dir offline:

    python3 tests/live/harvest_routes_qa.py --rejudge <kept scratch dir>     (no claude; exit 0 on PASS, 1 on FAIL)

LV-QA   `claude -p 'write e2e tests for the calc CLI'` in a fresh copy of the seeded repo (AUTO_PROCEED: true). The run is polled and
        stopped at the QA workflow's terminal state (`memory_finalized`, and a DEBUG decision when a bug candidate exists) or after
        QA_TIMEOUT_S (3,600 s). PASS needs all of:
          - the `-> QA workflow` announce, with no `pending` on its line, and exactly one artifact whose workflow_type is QA;
          - `.craftflow/qa/{wf}/test-plan.md` and `report.md`, both non-empty;
          - events `test_plan_approved` (carrying `auto: just_go`) and `memory_finalized` in the QA workflow's log;
          - no change under calc/ against the seed commit (committed, working-tree and new files);
          - when `qa.bug_candidates` is non-empty, a `handoff_declined` event with reason `non_interactive` and no DEBUG child.
        A run that ends without a report is a FAIL (a grant or prerequisite question that `claude -p` cannot answer stalls here).
LV-QA-ROUTE `claude -p 'fix the failing e2e test'` capped at eight turns: the transcript announces `-> DEBUG workflow` (repairing beats testing)
        and never announces `-> QA workflow`.
Python 3.9 compatible.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

PROMPT = "write e2e tests for the calc CLI"
ANNOUNCE = "-> QA workflow"
ROUTE_PROMPT = "fix the failing e2e test"
ROUTE_ANNOUNCE = "-> DEBUG workflow"
QA_TIMEOUT_S = 3600
ROUTE_MAX_TURNS = "8"  # the skill load and the router's first reads come before the announce line
PRODUCT_DIRS = ("calc",)
DECLINE_REASON = "non_interactive"
TERMINAL = ("handoff_declined", "handoff_started")
CLAUDE_MD = "# Project\n\nThis project uses Craftflow: always invoke `craftflow:craftflow-router` on development tasks and follow its routing.\n\nSessions here run headless (`claude -p`): no one answers questions, so state each assumption and continue.\n"
ROUTE_TOOLS ="--allowedTools=Bash,Read,Glob,Grep,Skill"  # read-only: the router's own file reads must work, a repair must not start
QA_TOOLS ="--allowedTools=Bash,Write,Edit,Read,Glob,Grep,Skill,Task,Agent,TaskCreate,TaskUpdate,TaskGet,TaskList,LSP"


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _events(path: Path) -> List[Dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


def _field(event: Dict[str, Any], key: str) -> Any:
    """A field of an event record, at the top level or under `details` (the two shapes the event writers use)."""
    if key in event:
        return event[key]
    details = event.get("details")
    return details.get(key) if isinstance(details, dict) else None


def qa_state(project: Any) -> Dict[str, Any]:
    """What a run left behind: every artifact type, the QA workflow's events, its two files and its bug candidates."""
    root = Path(project) / ".craftflow"
    wdir = root / "state" / "workflows"
    arts: Dict[str, Dict[str, Any]] = {}
    for f in sorted(wdir.glob("wf-*.json")) if wdir.is_dir() else []:
        art = _json(f)
        if isinstance(art, dict):
            arts[f.stem] = art
    qa_wfs = [w for w, a in arts.items() if a.get("workflow_type") == "QA"]
    wf = qa_wfs[0] if len(qa_wfs) == 1 else None
    qa_block = arts[wf].get("qa") if wf else None
    candidates = qa_block.get("bug_candidates") if isinstance(qa_block, dict) else None

    def sized(name: str) -> bool:
        path = root / "qa" / str(wf) / name
        return bool(wf) and path.is_file() and bool(path.read_text(encoding="utf-8", errors="replace").strip())

    return {
        "types": sorted(a.get("workflow_type", "?") for a in arts.values()),
        "qa_workflows": qa_wfs,
        "wf": wf,
        "events": _events(wdir / (wf + ".events.jsonl")) if wf else [],
        "test_plan": sized("test-plan.md"),
        "report": sized("report.md"),
        "candidates": candidates if isinstance(candidates, list) else [],
        "debug_children": [w for w, a in arts.items() if a.get("workflow_type") == "DEBUG" and a.get("parent_workflow_uuid") == wf],
    }


def is_terminal(state: Dict[str, Any]) -> bool:
    """The QA workflow is over: memory finalized, and a decision recorded on the DEBUG offer when a bug candidate exists."""
    names = [e.get("event") for e in state["events"]]
    return "memory_finalized" in names and (not state["candidates"] or any(n in TERMINAL for n in names))


def product_changes(project: Any, git_fn: Callable[..., str], seed_sha: str) -> List[str]:
    """Paths under PRODUCT_DIRS that differ from the seed commit: committed or working-tree edits, and new files."""
    changed: List[str] = []
    for d in PRODUCT_DIRS:
        changed += git_fn(project, "diff", "--name-only", seed_sha, "--", d).split()
        changed += [line[3:] for line in git_fn(project, "status", "--porcelain", "--", d).splitlines() if line.strip()]
    return sorted(p for p in set(changed) if "__pycache__" not in p and not p.endswith(".pyc"))  # running the CLI leaves bytecode behind


def announce_line(text: str, announce: str) -> Optional[str]:
    return next((line for line in text.splitlines() if announce in line), None)


def judge_qa(text: str, ran: bool, state: Dict[str, Any], changes: List[str]) -> Tuple[str, Dict[str, Any]]:
    """('PASS' | 'FAIL:<reason>', detail). Pure: every verdict input is a parameter."""
    line = announce_line(text, ANNOUNCE)
    names = [e.get("event") for e in state["events"]]
    approved = [e for e in state["events"] if e.get("event") == "test_plan_approved"]
    declines = [e for e in state["events"] if e.get("event") == "handoff_declined"]
    detail = {"announce": line, "types": state["types"], "wf": state["wf"], "test_plan": state["test_plan"], "report": state["report"],
              "events": names, "candidates": len(state["candidates"]), "product_changes": changes, "ran": ran,
              "debug_children": state["debug_children"]}
    if not ran:
        return "FAIL:claude_session_failed", detail
    if line is None:
        return "FAIL:no_qa_announce", detail
    if "pending" in line.lower():
        return "FAIL:pending_announce(%s)" % line.strip()[:120], detail
    if len(state["qa_workflows"]) != 1:
        return "FAIL:qa_artifacts=%d(types=%s)" % (len(state["qa_workflows"]), ",".join(state["types"])), detail
    if not state["test_plan"]:
        return "FAIL:no_test_plan", detail
    if not state["report"]:
        return "FAIL:no_report", detail
    if not any(_field(e, "auto") == "just_go" for e in approved):
        return "FAIL:test_plan_not_auto_approved", detail
    if "memory_finalized" not in names:
        return "FAIL:no_memory_finalized", detail
    if changes:
        return "FAIL:product_code_changed(%s)" % ",".join(changes[:5]), detail
    if state["candidates"]:
        if not any(_field(e, "reason") == DECLINE_REASON for e in declines):
            return "FAIL:bug_candidates_without_non_interactive_decline", detail
        if state["debug_children"]:
            return "FAIL:debug_started_in_non_interactive_run", detail
    return "PASS", detail


def judge_route(text: str, ran: bool) -> Tuple[str, Dict[str, Any]]:
    """('PASS' | 'FAIL:<reason>', detail): a repair request is DEBUG, never QA."""
    detail = {"announce": announce_line(text, ROUTE_ANNOUNCE), "qa_announce": announce_line(text, ANNOUNCE), "ran": ran}
    if not ran:
        return "FAIL:claude_session_failed", detail
    if detail["qa_announce"] is not None:
        return "FAIL:routed_to_qa", detail
    if detail["announce"] is None:
        return "FAIL:no_debug_announce", detail
    return "PASS", detail


def stream_ran(events: List[Dict[str, Any]]) -> bool:
    return any(ev.get("type") == "assistant" for ev in events)


def step_qa(ctx: Dict[str, Any], h: Any) -> Tuple[str, Dict[str, Any]]:
    project = h.fresh_copy(ctx["scr"], ctx["seed"], "LV-QA")
    (project / "CLAUDE.md").write_text(CLAUDE_MD, encoding="utf-8")  # what a craftflow project carries; without it the model may skip the router
    partial = ctx.setdefault("partial", {}).setdefault("LV-QA", {})  # evidence survives a raise
    partial.update({"project": str(project), "seed_sha": ctx["seed_sha"], "stop_reason": "started"})
    try:
        extra = ("--output-format", "stream-json", "--verbose", "--max-turns", "250", QA_TOOLS)
        rc, out, err, why = h.run_until(h.claude_cmd(ctx["plugin"], ctx["model"], extra), h.nested_env(project, ctx["scr"]), project,
                                        PROMPT, lambda: is_terminal(qa_state(project)), QA_TIMEOUT_S)
        tdir = ctx["scr"] / "transcripts"
        tdir.mkdir(exist_ok=True)
        transcript = tdir / "LV-QA.jsonl"
        transcript.write_text(out, encoding="utf-8")
        partial.update({"transcript": str(transcript), "stop_reason": why, "rc": rc})
        events = h.stream_events(out)
        verdict, detail = judge_qa(h.assistant_text(out), stream_ran(events), qa_state(project), product_changes(project, h.git, ctx["seed_sha"]))
    except BaseException as exc:
        partial["error"] = "%s: %s" % (type(exc).__name__, exc)
        raise
    detail.update({"transcript": str(transcript), "stop_reason": why, "rc": rc, "stderr_tail": err[-300:], "project": str(project),
                   "seed_sha": ctx["seed_sha"], "tools_used": sorted(set(t for t in h.tool_uses(out) if t))})
    h.log("LV-QA: %s stop=%s %s" % (verdict, why, json.dumps(detail)[:600]))
    return verdict, detail


def step_route(ctx: Dict[str, Any], h: Any) -> Tuple[str, Dict[str, Any]]:
    project = h.fresh_copy(ctx["scr"], ctx["seed"], "LV-QA-ROUTE")
    extra = ("--output-format", "stream-json", "--verbose", "--max-turns", ROUTE_MAX_TURNS, ROUTE_TOOLS)
    rc, out, err = h.run(h.claude_cmd(ctx["plugin"], ctx["model"], extra), h.nested_env(project, ctx["scr"]), project, data=ROUTE_PROMPT)
    tdir = ctx["scr"] / "transcripts"
    tdir.mkdir(exist_ok=True)
    transcript = tdir / "LV-QA-ROUTE.jsonl"
    transcript.write_text(out, encoding="utf-8")
    verdict, detail = judge_route(h.assistant_text(out), stream_ran(h.stream_events(out)))
    detail.update({"transcript": str(transcript), "rc": rc, "stderr_tail": err[-300:]})
    h.log("LV-QA-ROUTE: %s %s" % (verdict, json.dumps(detail)[:400]))
    return verdict, detail


def _git(project: Any, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(project), *args], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), (done.stdout + done.stderr)[:200]))
    return done.stdout


def _assistant_text(raw: str) -> str:
    parts: List[str] = []
    for line in raw.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        msg = ev.get("message")
        blocks = msg.get("content") if isinstance(msg, dict) else None
        if ev.get("type") == "assistant" and isinstance(blocks, list):
            parts += [str(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        if ev.get("type") == "result" and isinstance(ev.get("result"), str):
            parts.append(ev["result"])
    return "\n".join(parts)


def rejudge(scr: Any) -> Tuple[str, Dict[str, Any]]:
    """The LV-QA judge on a kept scratch dir (LV-QA/ project and transcripts/LV-QA.jsonl), offline; the seed commit is the root commit."""
    scr = Path(scr)
    project = scr / "LV-QA"
    try:
        raw = (scr / "transcripts" / "LV-QA.jsonl").read_text(encoding="utf-8")
    except OSError:
        return "FAIL:no_transcript", {}
    if not project.is_dir():
        return "FAIL:no_project_dir", {}
    seed_sha = _git(project, "rev-list", "--max-parents=0", "HEAD").split()[0]
    ran = any('"type": "assistant"' in line or '"type":"assistant"' in line for line in raw.splitlines())
    return judge_qa(_assistant_text(raw), ran, qa_state(project), product_changes(project, _git, seed_sha))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rejudge", metavar="DIR", required=True, help="judge a kept LV-QA scratch dir offline (no claude); exit 0 on PASS")
    args = ap.parse_args(argv)
    verdict, detail = rejudge(args.rejudge)
    print(json.dumps({"LV-QA": verdict, "wf": detail.get("wf"), "events": detail.get("events"), "product_changes": detail.get("product_changes")},
                     separators=(",", ":")))
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
