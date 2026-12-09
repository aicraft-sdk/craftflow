#!/usr/bin/env python3
"""Cursor stop hook: send the agent back to an open Craftflow workflow (Cursor only).

Cursor has no PostCompact or UserPromptSubmit context injection, so after a compact or a
retry the parent agent can end its turn (or commit and open a PR) while `cursor-wf.json`
still has open phases or § 8 Memory Finalization never ran. Cursor's `stop` hook may answer
with `followup_message`, which submits one more agent turn. This script emits that message
when, and only when:

- the turn ended normally (Cursor `status` is `completed`, or absent) and this is the first
  stop of the turn (`loop_count` is 0), so it can never loop;
- `AUTO_PROCEED: true` is set in `activeContext.md ## Session Settings` (the same switch as
  cursor-router's unattended retry-once rule), so an interactive user is never answered for;
- `cursor-wf.json` names a workflow updated in the last 24 hours, with no `pending_gate` and
  no `pending_skill_approval` (those wait on a person), and either a phase still `pending` or
  `in_progress` with none `failed`, or no `workflow_completed` event in its event log.

Wired through `craftflow_cursor_adapter.py ... --event Stop`; it prints Claude-shaped JSON
with a top-level `followup_message`, which the adapter passes through as Cursor's output.
Fail-open: any error prints nothing.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

from craftflow_hooklib import load_input, log_event, project_dir

MAX_AGE_SECONDS = 24 * 3600
OPEN = ("pending", "in_progress")


def _auto_proceed(state: Path) -> bool:
    for ctx in (state / "project" / "activeContext.md", state / "activeContext.md"):
        try:
            text = ctx.read_text(encoding="utf-8")
        except OSError:
            continue
        m = re.search(r"^## Session Settings\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
        if m and re.search(r"AUTO_PROCEED:\s*`?true`?", m.group(1), re.I):
            return True
    return False


def _completed_logged(state: Path, wf: str) -> Optional[bool]:
    log = state / "workflows" / f"{wf}.events.jsonl"
    try:
        text = log.read_text(encoding="utf-8")
    except OSError:
        return None
    return '"workflow_completed"' in text


def decide(data: Dict[str, Any], root: Path, now: Optional[float] = None) -> Optional[str]:
    """Return the followup message, or None to let the turn end."""
    if data.get("stop_hook_active") or int(data.get("loop_count") or 0) > 0:
        return None
    if data.get("status") not in (None, "", "completed"):
        return None
    state = root / ".craftflow" / "state"
    anchor = state / "cursor-wf.json"
    try:
        age = (now or time.time()) - anchor.stat().st_mtime
        wf_state = json.loads(anchor.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(wf_state, dict) or age > MAX_AGE_SECONDS:
        return None
    wf = wf_state.get("wf")
    if not wf or wf_state.get("pending_gate") or wf_state.get("pending_skill_approval"):
        return None
    if not _auto_proceed(state):
        return None
    status = wf_state.get("status") if isinstance(wf_state.get("status"), dict) else {}
    phases = [p for p in (wf_state.get("phases") or status.keys()) if isinstance(p, str)]
    open_phases = [p for p in phases if status.get(p) in OPEN]
    failed = any(v == "failed" for v in status.values())
    completed_logged = _completed_logged(state, wf)
    if open_phases and not failed:
        todo = f"phase `{open_phases[0]}` is still {status.get(open_phases[0])}"
    elif completed_logged is False:
        todo = "§ 8 Memory Finalization has not run (no `workflow_completed` event)"
    else:
        return None
    return (
        f"Craftflow: workflow {wf} is still open: {todo}. Re-read `.craftflow/state/cursor-wf.json` "
        "and resume per cursor-router § 3 (Resume check): finish the open phases, then § 8 Memory "
        "Finalization. If a commit or PR was already made outside the workflow, say so in the "
        "workflow-complete block. If you were waiting for the user, reply with one line and stop."
    )


def main() -> int:
    try:
        data = load_input()
        msg = decide(data, project_dir())
    except Exception:
        return 0
    if msg:
        log_event("cursor_stop_resume", {"event": "cursor_stop_resume", "decision": "followup", "reason": msg[:300]})
        print(json.dumps({"followup_message": msg}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
