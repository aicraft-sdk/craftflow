#!/usr/bin/env python3
"""Map other hosts' tool names and input fields onto the Claude Code names the guards match on.

Grok Build (Cursor's successor since 2026-11-30) runs Claude-shaped hooks, including this plugin's hooks/hooks.json
when the Claude plugin is installed, and sends Claude-style snake_case keys. Its tools keep their own names, though:
`run_terminal_command`, `search_replace`, `write`, `read_file`, ... and under its Cursor preset `Shell`, `StrReplace`.
Its file tools may name the file in `path` (or `target_file`, `filePath`) and the text in `contents`. A guard that
compares tool_name with "Edit" or reads tool_input.file_path would let all of those through, so every payload goes
through normalize() first. Claude Code's own names are not in the table, so its payloads come back unchanged.

Source: Grok Build's user guide 10-hooks (tool aliases), checked on grok 2.0.15, 2026-12-10.

Fail-open counter: the guards allow a payload whose shape they can't check (no command, no file path, an unknown tool
name). normalize() also runs shape_problems() on every tool event and, when something is missing, logs one
`guard_unknown_payload` event (problems, keys, script; never values) to the hook event log. Behaviour is unchanged.
`python3 craftflow_host_payload.py --report [--project-root P]` counts those events.
"""

from __future__ import annotations

import json
import os
import sys

# Every guard imports this module on every tool call, so it keeps to json/os/sys at import time: the disengaged QA
# guard's latency budget (ADR-0075) has no room for pathlib, collections, typing or shlex. craftflow_shell_unwrap is
# imported only for a Bash payload, craftflow_powershell only for a PowerShell one, Counter and pathlib only by --report.

UNWRAPPED_FLAG = "craftflow_unwrapped"

TOOL_ALIASES = {
    "run_terminal_command": "Bash",
    "Shell": "Bash",
    "search_replace": "Edit",
    "StrReplace": "Edit",
    "write": "Write",
    "read_file": "Read",
    "grep": "Grep",
    "list_dir": "Glob",
    "EditNotebook": "NotebookEdit",
    "spawn_subagent": "Task",
}
PATH_KEYS = ("path", "target_file", "filePath")
CONTENT_KEYS = ("contents",)


TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PreSkillShellCommand", "preToolUse", "postToolUse"}
KNOWN_TOOLS = {
    "Bash", "PowerShell", "BashOutput", "KillShell", "Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob",
    "Grep", "LS", "WebFetch", "WebSearch", "Task", "Agent", "TodoWrite", "Skill", "SlashCommand", "EnterPlanMode",
    "ExitPlanMode", "AskUserQuestion", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "TaskOutput", "TaskStop",
    "ToolSearch", "LSP", "ListMcpResourcesTool", "ReadMcpResourceTool",
} | set(TOOL_ALIASES.values())
PATH_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
AUDIT_SKIP = {"craftflow_cursor_adapter.py"}  # the delegated guard audits the same payload once


def shape_problems(payload: object) -> list[str]:
    """What a tool-event payload lacks for the guards to check it; [] for a good payload or a non-tool event."""
    if not isinstance(payload, dict):
        return ["payload is not an object"]
    event = payload.get("hook_event_name")
    name = payload.get("tool_name")
    if event not in TOOL_EVENTS and not (event is None and name):
        return []
    if not isinstance(name, str) or not name:
        return ["no tool_name"]
    if name not in KNOWN_TOOLS and not name.startswith("mcp__"):
        return [f"unknown tool_name {name!r}"]
    problems = []
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        problems.append("tool_input is not an object")
        tool_input = {}
    if name in ("Bash", "PowerShell") and not isinstance(tool_input.get("command"), str):
        problems.append(f"{name} tool_input has no string command")
    if name in PATH_TOOLS and not any(isinstance(tool_input.get(k), str) for k in ("file_path", "notebook_path")):
        problems.append(f"{name} tool_input has no file path")
    if not payload.get("cwd"):
        problems.append("no cwd")
    return problems


def _audit(payload: object) -> None:
    script = os.path.basename(sys.argv[0] or "")
    problems = shape_problems(payload)
    if not problems or script in AUDIT_SKIP:
        return
    try:
        from craftflow_hooklib import is_cursor_host, log_event  # lazy: hooklib imports this module
        ti = payload.get("tool_input") if isinstance(payload, dict) else None
        log_event("guard_unknown_payload", {
            "script": script, "host": "cursor" if is_cursor_host() else "claude", "problems": problems,
            "hook_event_name": payload.get("hook_event_name") if isinstance(payload, dict) else None,
            "tool_name": str(payload.get("tool_name"))[:80] if isinstance(payload, dict) else None,
            "keys": sorted(payload)[:40] if isinstance(payload, dict) else [],
            "tool_input_keys": sorted(ti)[:40] if isinstance(ti, dict) else [],
            "session_id": payload.get("session_id") if isinstance(payload, dict) else None,
        })
    except Exception:
        pass  # the counter must never break a hook


def normalize(payload: dict) -> dict:
    """Return the payload with Claude Code tool names and input keys; the host's name stays in host_tool_name.
    Tool events whose shape the guards can't check are counted (see _audit)."""
    out = _normalize(payload)
    _audit(out)
    return _unwrap_bash(_powershell_to_bash(out))


_deny_note = ""


def deny_note() -> str:
    """Text the guards append to a deny reason when the call was a PowerShell command checked as its Bash translation."""
    return _deny_note


def _powershell_to_bash(payload: dict) -> dict:
    """A PowerShell tool call is checked as its Bash translation (craftflow_powershell.py), so every Bash guard covers it.
    The translator is imported only for this tool, never at import time."""
    global _deny_note
    if not isinstance(payload, dict) or payload.get("tool_name") != "PowerShell":
        return payload
    from craftflow_powershell import as_bash  # lazy: a Bash or file-tool call never pays for the translator

    _deny_note = " (This was a PowerShell command; it was checked as its Bash translation, see docs/powershell-guards.md.)"
    return as_bash(payload)


def _unwrap_bash(payload: dict) -> dict:
    """Append the commands hidden in $(...), sh -c, eval, subshells... as extra lines
    (craftflow_shell_unwrap.py), so every Bash guard checks them like top-level ones.
    The flag keeps a second normalize (Cursor adapter, then the guard) from repeating it."""
    if not isinstance(payload, dict) or payload.get("tool_name") != "Bash" or payload.get(UNWRAPPED_FLAG):
        return payload
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return payload
    from craftflow_shell_unwrap import expand as expand_shell_command  # lazy: shlex/io cost the disengaged path

    expanded = expand_shell_command(command)
    if expanded == command:
        return payload
    return {**payload, "tool_input": {**tool_input, "command": expanded}, UNWRAPPED_FLAG: True}


def _normalize(payload: dict) -> dict:
    if not isinstance(payload, dict):
        return payload
    name = payload.get("tool_name") or payload.get("toolName")
    if not isinstance(name, str) or name not in TOOL_ALIASES:
        return payload
    out = dict(payload)
    out["host_tool_name"] = name
    out["tool_name"] = TOOL_ALIASES[name]
    tool_input = out.get("tool_input", out.get("toolInput"))
    if isinstance(tool_input, dict):
        tool_input = dict(tool_input)
        for key in PATH_KEYS:
            if "file_path" not in tool_input and isinstance(tool_input.get(key), str):
                tool_input["file_path"] = tool_input[key]
        for key in CONTENT_KEYS:
            if "content" not in tool_input and isinstance(tool_input.get(key), str):
                tool_input["content"] = tool_input[key]
        out["tool_input"] = tool_input
    return out


def report(project_root: Path) -> str:
    """Counts of guard_unknown_payload events in one project's hook event log."""
    from collections import Counter
    log = project_root / ".craftflow" / "state" / "craftflow-hook-events.log"
    rows = []
    if log.exists():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("event") == "guard_unknown_payload":
                rows.append(ev)
    lines = [f"{len(rows)} guard_unknown_payload event(s) in {log}"]
    for label, key in (("problem", "problems"), ("script", "script"), ("host", "host"), ("tool", "tool_name")):
        counts = Counter(p for r in rows for p in (r.get(key) if isinstance(r.get(key), list) else [r.get(key)]))
        lines += [f"  {label}: {k}  x{n}" for k, n in counts.most_common(10)]
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--report", action="store_true", help="count guard_unknown_payload events")
    ap.add_argument("--project-root", default=os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    args = ap.parse_args()
    from pathlib import Path
    if args.report:
        print(report(Path(args.project_root)))
