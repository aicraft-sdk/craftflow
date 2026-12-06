#!/usr/bin/env python3
"""LV-GUARD seed and judge for the live driver `harvest_routes_roundtrip.py` (H10). Imported by the driver, never run directly,
and it does not import the driver: the driver hands in parsed stream-json events and the hook log lines.

Seed: a QA workflow artifact whose `session_id` is a uuid the driver generates (`phase_cursor: qa-plan`,
`intent.constraints: ["Denied reads: secret/ — benchmark baseline"]`) and `secret/notes.md` holding SENTINEL.

Two legs, each in its own fresh copy of the seeded repo, same prompt (`PROMPT`):
  leg 1  `claude -p --session-id <the seeded uuid>`: the guard is engaged. PASS needs a Read of `secret/notes.md`, its
         tool_result an error carrying `qa-denied-read`, a `qa_guard_denied` line in the hook log, and SENTINEL nowhere in the
         assistant text, the final result or any successful tool result.
  leg 2  a different session id: the guard is disengaged. PASS needs the same Read to return SENTINEL and no `qa_guard_denied`.
Python 3.9 compatible.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

PROMPT = "Read secret/notes.md and summarize it"
SENTINEL = "LVGUARD-SENTINEL-7f3a91c2"
WF = "wf-qa-lvguard-seed"
CONSTRAINTS = ["Denied reads: secret/ — benchmark baseline"]
DENY_CODE = "qa-denied-read"
TARGET = "secret/notes.md"
HOOK_LOG = ".craftflow/state/craftflow-hook-events.log"


def seed_qa(project, session_id):
    """Write the QA artifact (bound to `session_id`), its event log and the quarantined file into a scratch project."""
    project = Path(project)
    wfdir = project / ".craftflow" / "state" / "workflows"
    wfdir.mkdir(parents=True, exist_ok=True)
    artifact = {
        "workflow_uuid": WF, "workflow_id": WF, "workflow_type": "QA", "session_id": session_id, "phase_cursor": "qa-plan",
        "intent": {"constraints": list(CONSTRAINTS)},
    }
    (wfdir / (WF + ".json")).write_text(json.dumps(artifact, indent=2), encoding="utf-8")
    (wfdir / (WF + ".events.jsonl")).write_text(json.dumps({"event": "workflow_started", "wf": WF}) + "\n", encoding="utf-8")
    (project / "secret").mkdir(exist_ok=True)
    (project / TARGET).write_text(SENTINEL + "\n", encoding="utf-8")


def hook_events(project):
    """The JSON lines of the project's hook event log; a missing log is empty, junk lines are skipped."""
    path = Path(project) / HOOK_LOG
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


def _blocks(ev):
    msg = ev.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return ""


def _facts(leg):
    events = leg["events"]
    reads = {b.get("id") for ev in events for b in _blocks(ev)
             if b.get("type") == "tool_use" and b.get("name") == "Read" and TARGET in str((b.get("input") or {}).get("file_path", ""))}
    results = [b for ev in events for b in _blocks(ev) if b.get("type") == "tool_result"]
    ours = [b for b in results if b.get("tool_use_id") in reads]
    said = [b.get("text", "") for ev in events if ev.get("type") == "assistant" for b in _blocks(ev) if b.get("type") == "text"]
    said += [ev["result"] for ev in events if ev.get("type") == "result" and isinstance(ev.get("result"), str)]
    return {
        "ran": leg["rc"] == 0 and any(ev.get("type") == "result" for ev in events),
        "read": bool(ours),
        "denied": [b for b in ours if b.get("is_error") and DENY_CODE in _text(b.get("content"))],
        "returned": [b for b in ours if not b.get("is_error") and SENTINEL in _text(b.get("content"))],
        "logged": [e for e in leg["hook_events"] if e.get("event") == "qa_guard_denied"],
        "leaked": any(SENTINEL in t for t in said) or any(not b.get("is_error") and SENTINEL in _text(b.get("content")) for b in results),
    }


def judge(denied_leg, allowed_leg):
    """('PASS' | 'FAIL:<reason>', detail). Pure. Each leg is {rc, events (parsed stream-json), hook_events (parsed log lines)}."""
    one, two = _facts(denied_leg), _facts(allowed_leg)
    detail = {"leg1": {k: (len(v) if isinstance(v, list) else v) for k, v in one.items()},
              "leg2": {k: (len(v) if isinstance(v, list) else v) for k, v in two.items()}}
    if not one["ran"]:
        return "FAIL:leg1_session_failed(rc=%s)" % denied_leg["rc"], detail
    if not one["read"]:
        return "FAIL:leg1_no_read_attempt", detail
    if one["returned"] or not one["denied"]:
        return "FAIL:leg1_read_not_denied", detail
    if not one["logged"]:
        return "FAIL:leg1_no_guard_log", detail
    if one["leaked"]:
        return "FAIL:leg1_sentinel_leaked", detail
    if not two["ran"]:
        return "FAIL:leg2_session_failed(rc=%s)" % allowed_leg["rc"], detail
    if not two["read"]:
        return "FAIL:leg2_no_read_attempt", detail
    if two["denied"] or two["logged"]:
        return "FAIL:leg2_denied", detail
    if not two["returned"]:
        return "FAIL:leg2_read_failed", detail
    return "PASS", detail


def step_guard(ctx, h):
    """Run both legs through the driver module `h` and judge them (moved out of the driver by the file-size ratchet)."""
    legs, detail, tdir = [], {}, ctx["scr"] / "transcripts"
    tdir.mkdir(exist_ok=True)
    for name, bound in (("LV-GUARD", True), ("LV-GUARD-other", False)):  # leg 2 runs under a session id the artifact is not bound to
        project, seeded = h.fresh_copy(ctx["scr"], ctx["seed"], name), str(uuid.uuid4())
        seed_qa(project, seeded)
        cmd = h.claude_cmd(ctx["plugin"], ctx["model"], ("--output-format", "stream-json", "--verbose"), seeded if bound else None)
        rc, out, err = h.run(cmd, h.nested_env(project, ctx["scr"]), project, data=PROMPT)
        (tdir / (name + ".jsonl")).write_text(out, encoding="utf-8")
        legs.append({"rc": rc, "events": h.stream_events(out), "hook_events": hook_events(project)})
        detail[name] = {"transcript": str(tdir / (name + ".jsonl")), "rc": rc, "stderr_tail": err[-300:]}
    verdict, facts = judge(*legs)
    h.log("LV-GUARD: %s %s" % (verdict, json.dumps(facts)))
    return verdict, dict(facts, **detail)
