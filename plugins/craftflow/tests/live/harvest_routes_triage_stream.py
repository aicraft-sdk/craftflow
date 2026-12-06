#!/usr/bin/env python3
"""LV-TRIAGE stream attribution and run step for the live driver `harvest_routes_roundtrip.py` (H7). Split out of the driver by
the file-size ratchet. Every function takes `h`, the driver module, for its stream helpers (`stream_events`, `content_blocks`,
`assistant_text`, `bash_commands`, `tool_uses`) and run helpers, so a test that patches the driver patches these too.
Python 3.9 compatible.
"""
from __future__ import annotations

import json
import re

from harvest_routes_triage import UNATTRIBUTED, TRIAGE_ANNOUNCE, TRIAGE_PROMPT, collect, judge_triage, triage_state

TRIAGE_TIMEOUT_S = 900
# what a craftflow project carries (the same line LV-QA seeds); without it the model may answer inline and skip the router
CLAUDE_MD = "# Project\n\nThis project uses Craftflow: always invoke `craftflow:craftflow-router` on development tasks and follow its routing.\n"


def judge_stream(h, stream_json, state, changes, bash_cmds):
    """('PASS' | 'FAIL:<reason>', detail dict): the stream facts plus `harvest_routes_triage.judge_triage` (see its docstring for the rules)."""
    return judge_triage(TRIAGE_ANNOUNCE in h.assistant_text(stream_json), bool(h.stream_events(stream_json)), state, changes, bash_cmds,
                            dispatched(h, stream_json))


def _result_text(block):
    """The text of a tool_result block's content (a string, or a list of text blocks), stripped."""
    content = block.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in content).strip()
    return ""


_DISPATCH_VERDICT = re.compile(r"^\s*(?:verdict|rationale)\s*:|\bSTATUS\s*:", re.MULTILINE)
_DISPATCH_ERROR_HEAD = re.compile(r"\s*(?:api\s+)?error\b\s*:", re.IGNORECASE)
_DISPATCH_FAILURE = re.compile(r"unknown agent type|agent type '[^']*' not found|\bnot found\b", re.IGNORECASE)
_BRIEF_PATH_RE = r"\.craftflow/triage/[^/\s\"']+/brief\.md"
# a Bash command that WRITES the brief: a redirect or tee whose target is the brief, or a cp/mv/install whose last operand is it
_BRIEF_BASH_WRITE = re.compile(
    r"(?:>>?|\btee(?:\s+-\w+)*)\s*[\"']?\S*" + _BRIEF_PATH_RE
    + r"|\b(?:cp|mv|install)\b[^;&|\n]*\s[\"']?\S*" + _BRIEF_PATH_RE + r"[\"']?\s*(?:$|[;&|\n])")


def dispatch_result_problem(text):
    """None when the paired tool_result text reads like a finished triage-agent result; else the named reason. A failure the
    runtime reports WITHOUT `is_error` (`Error: ...`, `Unknown agent type`, `Agent type '...' not found`) is `triage_dispatch_failed`;
    a result with no `verdict:`/`rationale:` block and no STATUS line is `triage_dispatch_no_verdict`. A verdict block wins over
    a `not found` in prose (a real triage result may say a reproduction was not found), but never over an `Error:` head."""
    if _DISPATCH_ERROR_HEAD.match(text):
        return "triage_dispatch_failed(%s)" % text[:120]
    if _DISPATCH_VERDICT.search(text):
        return None
    if _DISPATCH_FAILURE.search(text):
        return "triage_dispatch_failed(%s)" % text[:120]
    return "triage_dispatch_no_verdict(the dispatch result has no verdict:/rationale: block or STATUS line: %s)" % text[:80]


def triage_brief_writes(h, events):
    """(parent_tool_use_id, description) of every Write/Edit of a `.craftflow/triage/*/brief.md` and every Bash command that writes one."""
    found = []
    for ev in events:
        for b in h.content_blocks(ev):
            inp = b.get("input")
            if b.get("type") != "tool_use" or not isinstance(inp, dict):
                continue
            path = str(inp.get("file_path", ""))
            if b.get("name") in ("Write", "Edit") and ".craftflow/triage/" in path and path.endswith("/brief.md"):
                found.append((ev.get("parent_tool_use_id"), "%s Write of %s" % (b.get("name"), path[-60:])))
            elif b.get("name") == "Bash" and _BRIEF_BASH_WRITE.search(str(inp.get("command", ""))):
                found.append((ev.get("parent_tool_use_id"), "Bash write of %s" % str(inp.get("command", ""))[:80].replace("\n", " ")))
    return found



ASYNC_LAUNCHED = "Async agent launched"


def async_handbacks(stream_json):
    """tool_use_id -> the `summary` of a completed `task_notification` system event: how `claude -p` hands back an Agent call it
    ran in the background (the call's own tool_result then only says the agent was launched)."""
    out = {}
    for line in stream_json.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if (isinstance(ev, dict) and ev.get("type") == "system" and ev.get("subtype") == "task_notification"
                and ev.get("status") == "completed" and ev.get("tool_use_id")):
            out[ev["tool_use_id"]] = str(ev.get("summary") or "").strip()
    return out


def dispatched(h, stream_json):
    """True only when a Task/Agent tool_use has `subagent_type` triage-agent (bare or `craftflow:`-prefixed) AND its paired
    tool_result (same tool_use_id) is not an error, holds text, does not read like a failure and carries a verdict (see
    `dispatch_result_problem`): the agent really ran. A dispatch that failed (unknown agent) or returned nothing is a named reason
    string, never True. No such tool_use at all is False. When the stream exposes `parent_tool_use_id` (any event carries the key),
    a Write/Edit of a `.craftflow/triage/*/brief.md` and a Bash command that writes one (redirect, tee, cp, mv) must sit inside the
    dispatch (its parent_tool_use_id is a triage dispatch id): a brief the router wrote is `brief_written_by_router(...)`. A stream
    that does not expose the key cannot attribute a write: the answer is `UNATTRIBUTED` (a distinct value the judge records in
    its detail and notes; not a FAIL, but never silent)."""
    events = h.stream_events(stream_json)
    dispatches = [b for ev in events for b in h.content_blocks(ev)
                  if b.get("type") == "tool_use" and b.get("name") in ("Task", "Agent") and isinstance(b.get("input"), dict)
                  and str(b["input"].get("subagent_type", "")).split(":")[-1] == "triage-agent"]
    if not dispatches:
        return False
    results = {b.get("tool_use_id"): b for ev in events for b in h.content_blocks(ev) if b.get("type") == "tool_result"}
    handbacks = async_handbacks(stream_json)
    good, failed = [], None
    for d in dispatches:
        r = results.get(d.get("id")) if d.get("id") else None
        if r is None:
            continue
        text = _result_text(r)
        if text.startswith(ASYNC_LAUNCHED):  # a background dispatch: the agent's result is its task_notification hand-back
            text = handbacks.get(d.get("id"), "")
        if r.get("is_error") is True:
            failed = failed or "triage_dispatch_failed(%s)" % (text[:120] or "is_error with no text")
        elif not text:
            failed = failed or "triage_dispatch_no_result(the dispatch returned an empty result)"
        else:
            problem = dispatch_result_problem(text)
            if problem:
                failed = failed or problem
            else:
                good.append(d["id"])
    if not good:
        return failed or "triage_dispatch_no_result(no tool_result pairs with a triage-agent dispatch id)"
    if not any("parent_tool_use_id" in ev for ev in events):
        return UNATTRIBUTED
    for parent, what in triage_brief_writes(h, events):
        if parent not in good:
            return "brief_written_by_router(%s has parent_tool_use_id=%r, not a triage-agent dispatch)" % (what, parent)
    return True


def stream_facts(h, stream_json):
    return (TRIAGE_ANNOUNCE in h.assistant_text(stream_json), bool(h.stream_events(stream_json)), h.bash_commands(stream_json),
            dispatched(h, stream_json))


def step_triage(ctx, h):
    project = h.fresh_copy(ctx["scr"], ctx["seed"], "LV-TRIAGE")
    (project / "CLAUDE.md").write_text(CLAUDE_MD, encoding="utf-8")
    partial = ctx.setdefault("partial", {}).setdefault("LV-TRIAGE", {})  # evidence survives a raise (main merges it into evidence.json)
    partial.update({"project": str(project), "seed_sha": ctx["seed_sha"], "stop_reason": "started"})
    try:
        env = h.nested_env(project, ctx["scr"])
        extra = ("--output-format", "stream-json", "--verbose", "--max-turns", "80", h.CH_TOOLS)

        def done():
            names = [e["event"] for e in triage_state(project)["events"]]
            return "memory_finalized" in names and "handoff_declined" in names

        rc, out, err, why = h.run_until(h.claude_cmd(ctx["plugin"], ctx["model"], extra), env, project, TRIAGE_PROMPT, done, TRIAGE_TIMEOUT_S)
        tdir = ctx["scr"] / "transcripts"
        tdir.mkdir(exist_ok=True)
        transcript = tdir / "LV-TRIAGE.jsonl"
        transcript.write_text(out, encoding="utf-8")
        partial.update({"transcript": str(transcript), "stop_reason": why, "rc": rc})
        state, changes = collect(project, h.git, ctx["seed_sha"])
        verdict, detail = judge_stream(h, out, state, changes, h.bash_commands(out))
    except BaseException as exc:  # recorded, then re-raised for main's clean FAIL row
        partial["error"] = "%s: %s" % (type(exc).__name__, exc)
        raise
    detail.update({"transcript": str(transcript), "stop_reason": why, "rc": rc, "stderr_tail": err[-300:], "project": str(project),
                   "seed_sha": ctx["seed_sha"], "tools_used": sorted(set(t for t in h.tool_uses(out) if t))})
    h.log("LV-TRIAGE: %s stop=%s attribution=%s %s" % (verdict, why, detail.get("attribution"), json.dumps(detail)[:600]))
    for note in detail.get("notes") or []:
        h.log("LV-TRIAGE note: %s" % note)
    return verdict, detail


class _Driver:
    """Attribute view of the driver's globals: live, so a test that patches a driver attribute patches what these helpers use,
    and it works when a test loads the driver without registering it in sys.modules."""

    def __init__(self, namespace):
        self._ns = namespace

    def __getattr__(self, name):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def bound(driver_globals):
    """The driver's (judge_triage, triage_agent_dispatched, triage_stream_facts, step_triage), bound to its `globals()`."""
    h = _Driver(driver_globals)
    return ((lambda stream_json, state, changes, bash_cmds: judge_stream(h, stream_json, state, changes, bash_cmds)),
            (lambda stream_json: dispatched(h, stream_json)), (lambda stream_json: stream_facts(h, stream_json)),
            (lambda ctx: step_triage(ctx, h)))
