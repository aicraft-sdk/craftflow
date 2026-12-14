#!/usr/bin/env python3
"""Deny-message text shared by craftflow_pretooluse_guard.py: the consecutive-
denial escalation suffixes and the python-heuristic note. Split out of the
guard (file-size ratchet); wording and behaviour are unchanged."""
from __future__ import annotations


def _denial_escalation_suffix(count: int) -> str:
    """Item B fix (consecutive-denial hard stop). Appended to a deny
    message once `count` reaches `DENIAL_ESCALATION_THRESHOLD` for the same
    (session_id, resolved target) logical write action -- see
    craftflow_hooklib.py's own module docstring for the granularity
    choice.

    Wording (doubt-verify cycle 1, defends-with-advisory finding, REM-FIX
    cycle 2): the previous wording ("HARD STOP ... do not retry via a
    different tool") implied a mechanical enforcement this guard cannot
    actually provide -- a stateless PreToolUse hook can only allow/deny
    the ONE tool call it was invoked for; it has no ability to block a
    calling agent from attempting yet another tool or surface. This
    wording is honest about that: it is a strong, unambiguous signal
    (escalated message + distinct `deny-escalated` log decision) asking
    the agent to stop and involve the user, not a claim of literal
    process-level or structural prevention."""
    return (
        f" ESCALATED: this is the {count}th consecutive denial on this exact "
        "target within this session. This strongly suggests you are "
        "attempting to work around a legitimate restriction via a "
        "different tool or surface. STOP and ask the user before "
        "proceeding by any other means -- do not attempt an equivalent "
        "write through Bash, a different tool, or a workaround."
    )


_HEURISTIC_DENY_NOTE = (
    " (Detected by the static python-source heuristic, which scans the whole "
    "command text: open() with no mode or a plain 'r'/'rb'/'rt' mode is not "
    "flagged; any other mode, a non-literal mode, Path(...).write_text(...), "
    "or an os.system/subprocess/shutil/os.rename-style call naming the file "
    "in the same statement is.)"
)


def _heuristic_denial_escalation_suffix(count: int) -> str:
    """Wording-only sibling of `_denial_escalation_suffix()` for denials whose
    every hit came from the static python-source heuristic: it must not claim
    the agent is working around a restriction, since the heuristic can be a
    false positive. Decisions and thresholds are unchanged."""
    return (
        f" ESCALATED: this is the {count}th consecutive denial on this exact "
        "target within this session, and every hit came from the static "
        "python-source heuristic. STOP and ask the user before retrying -- do "
        "not attempt an equivalent write through Bash, a different tool, or a "
        "workaround. If the command only needs to READ the file, use the Read "
        "tool or open() with no mode / mode 'r'."
    )
