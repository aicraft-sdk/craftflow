# Host payload shapes

One tool-event payload per host and tool, as each host sends it to a PreToolUse hook (after the Cursor adapter, for
Cursor). `test_payload_shape_audit.py` checks that every file here passes `craftflow_host_payload.shape_problems()`
with no problem, so a host that renames a field or a tool fails a test instead of slipping past the guards.

| File | Source |
| --- | --- |
| `claude-code-*.json` | Claude Code hooks reference (PreToolUse input: session_id, transcript_path, cwd, permission_mode, hook_event_name, tool_name, tool_input, tool_use_id) |
| `grok-*.json` | Grok Build user guide 10-hooks, grok 2.0.15 (Claude-style keys, Grok tool names, `path`/`contents`) |
| `cursor-adapter-*.json` | `craftflow_cursor_adapter.normalize_input()` output for a Cursor `preToolUse` payload |

Values are placeholders. When a live capture (Cursor capture hook, `tests/live/cursor_agent_smoke.py`) shows a new
shape, add it here with its host version in the file name.
