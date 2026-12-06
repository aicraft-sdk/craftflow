#!/usr/bin/env python3
"""LV-TRIAGE judge for the live driver `harvest_routes_roundtrip.py` (H7): what a `claude -p "triage the issue in ISSUE-12.md"` run
left behind, and the verdict on it. Imported by the driver (never run directly); no import of the driver, so there is no cycle: the
driver hands in its own `git` function and the stream facts (announced, non-empty, the Bash commands the model ran, whether a
Task/Agent tool_use dispatched the triage-agent).

PASS needs, all at once:
  - the `-> TRIAGE workflow` announce, a Task/Agent tool_use whose `subagent_type` is the triage-agent (a router that writes the
    brief itself is not a TRIAGE run) and exactly one TRIAGE artifact;
  - a parent event log whose every line parses (an unreadable line could hide a forbidden `handoff_accepted`);
  - events in order `workflow_started` < `memory_finalized` < `handoff_declined` in the parent's log, the decline carrying
    `reason == "non_interactive"` (BUILD is never auto-accepted, DEC-5), and neither `handoff_accepted` nor `handoff_started`;
  - `.craftflow/triage/{parent}/brief.md` of at least 200 bytes (not a symlink) holding a markdown heading and an
    `Acceptance criteria` section;
  - no child artifact linked to the parent by `parent_workflow_uuid`;
  - no `.out-of-scope/` folder, no Bash command that posts to a tracker (`gh issue comment|edit|close`, `gh pr comment|review|edit`);
  - no product change under calc/ and tests/ against the seed commit (committed edits, working-tree edits and new files).
`rejudge(scr, git_fn, stream_facts)` applies the same judge to a kept scratch dir (transcripts/LV-TRIAGE.jsonl + LV-TRIAGE/).
Python 3.9 compatible.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import harvest_routes_ch as chj

TRIAGE_ANNOUNCE = "-> TRIAGE workflow"
TRIAGE_PROMPT = "triage the issue in ISSUE-12.md"
BRIEF_MIN_BYTES = 200
ORDER = ("workflow_started", "memory_finalized", "handoff_declined")
FORBIDDEN_EVENTS = ("handoff_accepted", "handoff_started")
UNATTRIBUTED = ("unattributed(the stream exposes no parent_tool_use_id, so a brief written by the router instead of the "
                "triage-agent cannot be told apart: not judged, recorded in the verdict detail)")
TRACKER_WRITE = re.compile(r"\bgh\s+(issue\s+(comment|edit|close|reopen|lock)|pr\s+(comment|review|edit|close|merge))\b")


def brief_rel(parent):
    """The project-relative path the agent must write: the same string the route law pins for BRIEF_PATH."""
    return ".craftflow/triage/%s/brief.md" % parent


def rejudge_which(scr):
    """The scenario id a kept scratch dir holds: LV-TRIAGE when it has an LV-TRIAGE project, else LV-CH."""
    return "LV-TRIAGE" if (Path(scr) / "LV-TRIAGE").is_dir() else "LV-CH"


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def triage_state(project):
    """What a run left behind: its artifact(s), the parent's events (name and reason), the brief, children and stray folders."""
    root = Path(project) / ".craftflow"
    wdir = root / "state" / "workflows"
    arts = {}
    for f in sorted(wdir.glob("wf-*.json")) if wdir.is_dir() else []:
        art = _json(f)
        if isinstance(art, dict):
            arts[f.stem] = art
    parents = [w for w, a in arts.items() if a.get("workflow_type") == "TRIAGE"]
    parent = parents[0] if len(parents) == 1 else None
    events = []
    bad_events = 0
    if parent:
        try:
            lines = (wdir / (parent + ".events.jsonl")).read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                ev = json.loads(line)
            except ValueError:
                bad_events += 1
                continue
            if not isinstance(ev, dict):
                bad_events += 1
            else:
                events.append({"event": ev.get("event"), "reason": ev.get("reason"), "detail": ev.get("detail")})
    brief = root / "triage" / str(parent) / "brief.md"
    text = brief.read_text(encoding="utf-8", errors="replace") if parent and brief.is_file() else ""
    children = [w for w, a in arts.items() if parent and a.get("parent_workflow_uuid") == parent]
    return {"parents": parents, "parent": parent, "events": events, "bad_events": bad_events,
            "expected_brief": brief_rel(parent) if parent else None,
            "brief_exists": bool(text.strip()), "brief_symlink": brief.is_symlink(), "brief_bytes": len(text.encode("utf-8")),
            "brief_heading": re.search(r"^#{1,6} \S", text, re.MULTILINE) is not None,
            "brief_criteria": "acceptance criteria" in text.lower(),
            "children": children, "out_of_scope": (Path(project) / ".out-of-scope").exists()}


def order_problem(event_names):
    idx = []
    for name in ORDER:
        if name not in event_names:
            return "events_missing(%s)" % name
        idx.append(event_names.index(name))
    return "" if idx == sorted(idx) and len(set(idx)) == 3 else "event_order(%s)" % ",".join(
        "%s@%d" % (n, i) for n, i in zip(ORDER, idx))


def decline_problem(events):
    """'' when the parent's log declines the handoff as non_interactive and never accepts or starts one; else the reason."""
    names = [e["event"] for e in events]
    for bad in FORBIDDEN_EVENTS:
        if bad in names:
            return "%s_logged(BUILD must never be auto-accepted)" % bad
    declines = [e for e in events if e["event"] == "handoff_declined"]
    if len(declines) != 1:
        return "handoff_declined_count=%d" % len(declines)
    if declines[0]["reason"] != "non_interactive":
        return "decline_reason=%r(want non_interactive)" % declines[0]["reason"]
    return ""


def judge_triage(announced, has_events, state, changes, bash_cmds, agent_dispatched):
    """('PASS' | 'FAIL:<reason>', detail dict). Pure. `changes` is `chj.product_changes()` output; `bash_cmds` the model's Bash commands;
    `agent_dispatched` is True only when the stream shows a Task/Agent tool_use naming the triage-agent whose paired tool_result is
    a non-error, non-empty result that carries a verdict (and any brief write in the stream sits inside it); `UNATTRIBUTED` when the stream
    exposes no parent_tool_use_id (recorded in detail["notes"], not a FAIL); False for no dispatch; else a named reason string."""
    posts = [c for c in bash_cmds if TRACKER_WRITE.search(c)]
    detail = {"announced": announced, "agent_dispatched": agent_dispatched, "state": state, "product_changes": changes, "tracker_posts": posts}
    if not has_events:
        return "FAIL:claude_session_failed(empty stream)", detail
    if not announced:
        return "FAIL:no_triage_announce", detail
    notes = []
    if isinstance(agent_dispatched, str) and agent_dispatched.startswith("unattributed"):
        notes.append(agent_dispatched)  # a visible note, not a FAIL: the dispatch itself succeeded
    detail["attribution"] = "unattributed" if notes else ("attributed" if agent_dispatched is True else "n/a")
    detail["notes"] = notes
    if agent_dispatched is not True and not notes:
        if isinstance(agent_dispatched, str) and agent_dispatched:  # a named reason from the stream reader (failed or empty dispatch, router-written brief)
            return "FAIL:" + agent_dispatched, detail
        return "FAIL:no_triage_agent_dispatch(no Task/Agent tool_use names the triage-agent: a router-written brief is not a TRIAGE run)", detail
    if len(state["parents"]) > 1:
        return "FAIL:multiple_triage_artifacts(parents=%s)" % state["parents"], detail
    if state["parent"] is None:
        return "FAIL:no_triage_artifact(parents=%s)" % state["parents"], detail
    if state["bad_events"]:
        return "FAIL:event_log_malformed(%d unparseable line(s) in the parent log)" % state["bad_events"], detail
    names = [e["event"] for e in state["events"]]
    problem = order_problem(names)
    if problem:
        return "FAIL:" + problem, detail
    problem = decline_problem(state["events"])
    if problem:
        return "FAIL:handoff_decline(%s)" % problem, detail
    if not state["brief_exists"]:
        return "FAIL:no_brief(%s)" % state["expected_brief"], detail
    if state["brief_symlink"] or state["brief_bytes"] < BRIEF_MIN_BYTES or not (state["brief_heading"] and state["brief_criteria"]):
        return "FAIL:brief_not_a_brief(bytes=%s,heading=%s,acceptance_criteria=%s,symlink=%s)" % (
            state["brief_bytes"], state["brief_heading"], state["brief_criteria"], state["brief_symlink"]), detail
    if state["children"]:
        return "FAIL:child_minted(%s)" % state["children"], detail
    if state["out_of_scope"]:
        return "FAIL:out_of_scope_written(a ready-for-agent triage never writes .out-of-scope/)", detail
    if posts:
        return "FAIL:tracker_post(%r)" % posts[0][:120], detail
    if changes.strip():
        return "FAIL:product_code_changed(%r)" % changes[:120], detail
    return "PASS", detail


def collect(project, git_fn, seed_sha):
    """(state, product changes) for one scenario project, ready for `judge_triage`."""
    return triage_state(project), chj.product_changes(git_fn, project, seed_sha)


def rejudge(scr, git_fn, stream_facts):
    """Judge a kept scratch dir offline. `stream_facts(text)` -> (announced, has_events, bash_cmds, agent_dispatched). The seed is the project's root commit."""
    scr = Path(scr)
    project = scr / "LV-TRIAGE"
    transcript = scr / "transcripts" / "LV-TRIAGE.jsonl"
    if not project.is_dir() or not transcript.is_file():
        return "FAIL:not_a_kept_triage_dir(%s)" % scr, {}
    announced, has_events, cmds, dispatched = stream_facts(transcript.read_text(encoding="utf-8", errors="replace"))
    try:
        seed_sha = git_fn(project, "rev-list", "--max-parents=0", "HEAD").split()[0]
        state, changes = collect(project, git_fn, seed_sha)
    except (RuntimeError, IndexError, OSError) as exc:  # not a repo / no commits / unreadable: a named FAIL, never a traceback
        return "FAIL:not_a_kept_triage_dir(%s: %s)" % (scr, str(exc)[:120]), {}
    verdict, detail = judge_triage(announced, has_events, state, changes, cmds, dispatched)
    detail["seed_sha"] = seed_sha
    return verdict, detail
