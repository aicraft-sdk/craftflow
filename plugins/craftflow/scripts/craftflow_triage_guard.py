#!/usr/bin/env python3
"""PreToolUse hook: the triage-agent's write and Bash scope (H7, ADR-0075 DEC-3). A sibling of craftflow_pretooluse_guard.py.

The triage-agent reads an issue and writes one brief. For a payload whose `agent_type` is the triage-agent
(`craftflow:triage-agent` or bare `triage-agent`) this hook denies:

- an Edit, Write, MultiEdit or NotebookEdit whose resolved target is not under `.craftflow/triage/{uuid}/` of the project
  (rule `triage-agent-write-scope`; the router, which has no `agent_type`, writes `.out-of-scope/` itself);
- a Bash command that is not on the read-only allow-list of `craftflow_triage_bash_scope.py` (rule
  `triage-agent-bash-scope`).

Every other payload is allowed without a word: this hook never decides for the router or another agent, and the other
PreToolUse guards still run for the triage-agent. On a triage-agent payload the whole decision is inside a try, so any
failure denies (fail closed).

It is a sibling hook, not a branch of craftflow_pretooluse_guard.py, because that file is frozen by the file-size ratchet
(tests/fixtures/file-size-baseline.json). Residuals (ADR-0075 DEC-3): the hook keys on the payload `agent_type`, so a
payload without it is treated as the router; an allowed read command can still read a secret file; the `{uuid}` folder is
any non-empty name (the hook cannot know the dispatch's Parent Workflow ID). Cursor payloads carry no `agent_type`, so the
hook is registered for Claude Code only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from craftflow_host_payload import normalize as normalize_host_payload

WRITE_TOOLS = frozenset(("Edit", "Write", "MultiEdit", "NotebookEdit"))
TRIAGE_WRITE_RULE = "triage-agent-write-scope"

try:  # a partial plugin-cache sync must not crash the hook: the triage-agent's Bash then denies (see _triage_bash_detail)
    import craftflow_triage_bash_scope as triage_scope

    TRIAGE_BASH_RULE = triage_scope.TRIAGE_BASH_RULE
except Exception:
    triage_scope = None
    TRIAGE_BASH_RULE = "triage-agent-bash-scope"


def log_event(name: str, payload: dict) -> bool:
    from craftflow_hooklib import log_event as _log

    return _log(name, payload)


def pretool_deny(reason: str) -> None:
    from craftflow_hooklib import pretool_deny as _deny

    _deny(reason)


def _project_root_from_cwd(cwd: Path) -> Path:
    from craftflow_hooklib import _project_root_from_cwd as _root

    return _root(cwd)


def _is_triage_agent(data: dict) -> bool:
    """True when the payload's `agent_type` is the triage-agent. A payload without `agent_type` is the router (the runtime
    sets it only for subagent calls): never matched here."""
    agent_type = data.get("agent_type")
    return isinstance(agent_type, str) and agent_type.split(":")[-1] == "triage-agent"


def _triage_cwd(data: dict) -> "Path | None":
    cwd_raw = data.get("cwd")
    if isinstance(cwd_raw, str) and cwd_raw:
        try:
            return Path(cwd_raw).resolve()
        except Exception:  # an unresolvable cwd adds no base; no base at all denies every write
            return None
    return None


def _triage_scope_bases(data: dict, trusted_root: "Path | None") -> list:
    bases = []
    if trusted_root is not None:
        bases.append(Path(trusted_root))
    cwd = _triage_cwd(data)
    if cwd is not None:
        bases.append(cwd)
    return bases


def _path_in_triage_scope(path: Path, bases: list, dir_ok: bool = False) -> bool:
    """True when the RESOLVED `path` is `.craftflow/triage/{non-empty uuid}/<something>` under a base (`dir_ok`: the uuid
    folder itself also counts). The `{uuid}` is any non-empty folder name: the hook cannot know the dispatch's Parent
    Workflow ID, so it does not pin it."""
    need = 3 if dir_ok else 4
    for base in bases:
        try:
            parts = path.relative_to(base.resolve()).parts
        except (ValueError, OSError, RuntimeError):
            continue
        if len(parts) >= need and parts[:2] == (".craftflow", "triage") and parts[2]:
            return True
    return False


def _triage_write_detail(data: dict, tool_input: dict) -> "str | None":
    """The named reason a triage-agent Edit/Write target is out of scope, or None (not the triage-agent, or in scope).
    Fails closed: a missing, unresolvable or out-of-scope target denies."""
    try:
        if not _is_triage_agent(data):
            return None
        raw = tool_input.get("file_path") or tool_input.get("notebook_path") if isinstance(tool_input, dict) else None
        if not isinstance(raw, str) or not raw:
            return "the write names no file path, so it cannot be checked"
        cwd = _triage_cwd(data)
        target = Path(raw)
        if not target.is_absolute():
            if cwd is None:
                return f"the relative path {raw!r} has no usable cwd to resolve against"
            target = cwd / target
        path = target.resolve()
        bases = _triage_scope_bases(data, _project_root_from_cwd(cwd) if cwd is not None else None)
        if _path_in_triage_scope(path, bases):
            return None
        return f"{raw!r} is outside .craftflow/triage/{{workflow_uuid}}/"
    except Exception as exc:
        return f"the write target checker failed ({exc!r}), so the target cannot be checked"


def _triage_bash_detail(data: dict, command: str) -> "str | None":
    """The named reason a triage-agent Bash `command` is out of scope, or None (not the triage-agent, or every segment
    allow-listed). The WHOLE branch is inside the try: any failure on a triage-agent payload denies (fail closed)."""
    try:
        if not _is_triage_agent(data):
            return None
        if triage_scope is None:
            return ("the triage Bash scope module craftflow_triage_bash_scope.py is missing from this plugin install, "
                    "so no command can be checked")
        triage_cwd = _triage_cwd(data)
        bases = _triage_scope_bases(data, _project_root_from_cwd(triage_cwd) if triage_cwd is not None else None)
        return triage_scope.check_command(command, triage_cwd, bases, _path_in_triage_scope)
    except Exception as exc:
        return f"the command checker failed ({exc!r}), so the command cannot be checked"


def _deny(tool_name: str, rule: str, subject: str, detail: str) -> None:
    """Log and deny; a failure of either step can never turn the deny into an allow."""
    try:
        log_event("plugin_pretooluse_guard", {"event": "pretool_guard", "agent": "triage-agent", "tool_name": tool_name,
                                              "command" if tool_name == "Bash" else "path": subject[:2000],
                                              "decision": "deny", "reason": rule, "detail": detail})
    except Exception:  # logging is best effort; the deny below is not
        pass
    if rule == TRIAGE_BASH_RULE:
        reason = (
            f"CRAFTFLOW plugin hook blocked a triage-agent Bash command (rule: {rule}): {detail}. "
            "The triage-agent's Bash is an allow-list of read-only commands (gh issue/pr view|list|diff|checks|status, "
            "gh api GET, git log/show/diff/status and the other read forms, cat, grep, ls, find, sed -n ...); it may write "
            "only under .craftflow/triage/{workflow_uuid}/ and may not post to a tracker or change a branch or the "
            "repository: draft DRAFT_COMMENT / NEEDS_INFO for the router instead. The router writes .out-of-scope/ and "
            "posts after the user confirms."
        )
    else:
        reason = (
            f"CRAFTFLOW plugin hook blocked a triage-agent {tool_name} (rule: {rule}): {detail}. The triage-agent may write "
            "only under .craftflow/triage/{workflow_uuid}/ (its brief); the router writes .out-of-scope/ after the user "
            "confirms a WONTFIX."
        )
    try:
        pretool_deny(reason)
    except Exception:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": reason}}))


def _handle_bash(data: dict, mode: dict, tool_input: dict) -> int:
    """Kept with the craftflow_pretooluse_guard signature so tests can drive either the same way. `mode` is unused."""
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or not command:
        if _is_triage_agent(data):
            _deny("Bash", TRIAGE_BASH_RULE, "", "the command is empty or not a string, so it cannot be checked")
        return 0
    detail = _triage_bash_detail(data, command)
    if detail:
        _deny("Bash", TRIAGE_BASH_RULE, command, detail)
    return 0


def handle(data: dict) -> int:
    tool_name = data.get("tool_name")
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    if tool_name == "Bash":
        return _handle_bash(data, {}, tool_input)
    if tool_name in WRITE_TOOLS:
        detail = _triage_write_detail(data, tool_input)
        if detail:
            raw = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
            _deny(str(tool_name), TRIAGE_WRITE_RULE, str(raw), detail)
    return 0


def main() -> int:
    try:
        raw = sys.stdin.read()
    except Exception:
        return 0  # unreadable stdin: no agent_type is known, and the other guards still run
    if "triage-agent" not in raw:  # the disengaged path stays at one substring test
        return 0
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        # The text names the triage-agent but the payload cannot be read: deny rather than guess.
        _deny("Bash", TRIAGE_BASH_RULE, "", "the hook payload could not be parsed, so the call cannot be checked")
        return 0
    data = normalize_host_payload(data)
    try:
        return handle(data)
    except Exception as exc:
        if _is_triage_agent(data):
            _deny(str(data.get("tool_name")), TRIAGE_BASH_RULE if data.get("tool_name") == "Bash" else TRIAGE_WRITE_RULE,
                  "", f"the hook failed ({exc!r})")
        return 0


if __name__ == "__main__":
    sys.exit(main())
