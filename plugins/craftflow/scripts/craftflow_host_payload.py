#!/usr/bin/env python3
"""Map other hosts' tool names and input fields onto the Claude Code names the guards match on.

Grok Build (Cursor's successor since 2026-11-30) runs Claude-shaped hooks, including this plugin's hooks/hooks.json
when the Claude plugin is installed, and sends Claude-style snake_case keys. Its tools keep their own names, though:
`run_terminal_command`, `search_replace`, `write`, `read_file`, ... and under its Cursor preset `Shell`, `StrReplace`.
Its file tools may name the file in `path` (or `target_file`, `filePath`) and the text in `contents`. A guard that
compares tool_name with "Edit" or reads tool_input.file_path would let all of those through, so every payload goes
through normalize() first. Claude Code's own names are not in the table, so its payloads come back unchanged.

Source: Grok Build's user guide 10-hooks (tool aliases), checked on grok 2.0.15, 2026-12-10.
"""

from typing import Any, Dict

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


def normalize(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Return the payload with Claude Code tool names and input keys; the host's name stays in host_tool_name."""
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
