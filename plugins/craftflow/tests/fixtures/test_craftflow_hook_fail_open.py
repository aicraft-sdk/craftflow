#!/usr/bin/env python3
"""Hook fail-open audit (idea from context-mode: a hook bug must never be the
thing that stops the agent).

1. Every command hook in hooks/hooks.json has a fixed timeout of at most
   MAX_TIMEOUT_S seconds; the few that need longer are pinned below with
   their reason.
2. Every hook script survives malformed payloads: it exits 0 and prints no
   Python traceback. Claude Code shows any other exit as a hook error, and
   a crash is never a decision anyway: a guard that means to deny says so in
   its JSON on exit 0. Guards that fail closed on purpose (the skill-shell
   guard, `onFailure: block`) may deny here, but must still exit 0.

Run: python3 tests/fixtures/test_craftflow_hook_fail_open.py
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"
MAX_TIMEOUT_S = 15
LONG_TIMEOUTS = {
    # script name: (max seconds, reason)
    "craftflow_stop_verify.py": (125, "runs the repo's own verify command before the turn ends"),
}

# Shapes a host, an adapter or a future schema change could hand a hook.
MALFORMED = [
    "",
    "not json",
    "[1, 2]",
    "null",
    "\"text\"",
    "{}",
    '{"tool_name": "Read", "tool_input": "x"}',
    '{"tool_name": "Bash", "tool_input": {"command": 5}, "cwd": 7}',
    '{"tool_name": "WebFetch", "tool_input": {"url": 5, "prompt": []}, "tool_response": "x"}',
    '{"tool_name": "Write", "tool_input": {"file_path": ["a"], "content": 1}}',
    '{"hook_event_name": 5, "cwd": 7, "session_id": [1], "transcript_path": {}}',
    '{"prompt": {"a": 1}, "last_assistant_message": 3, "agent_type": []}',
    '{"agent_type": 5, "agent_id": [], "agent_transcript_path": 3, "stop_hook_active": "x"}',
    '{"source": 5, "trigger": [], "custom_instructions": 1, "tool_name": 3}',
    '{"tool_name": "Agent", "tool_input": {"subagent_type": 5, "prompt": null}}',
]
INVALID_UTF8 = b"\xff\xfe{\x00"

_passes = 0
_failures: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global _passes
    if ok:
        _passes += 1
        print(f"PASS {name}")
    else:
        _failures.append(name)
        print(f"FAIL {name} {detail}")


def hook_entries() -> list:
    hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]
    out = []
    for event, groups in hooks.items():
        for group in groups:
            for hook in group.get("hooks", []):
                out.append((event, group.get("matcher", ""), hook))
    return out


def script_of(command: str) -> str:
    return command.split("/scripts/", 1)[1].split('"', 1)[0] if "/scripts/" in command else command


def test_timeouts() -> None:
    entries = hook_entries()
    check("hooks.json has command hooks", len(entries) > 10, str(len(entries)))
    for event, matcher, hook in entries:
        name = script_of(hook.get("command", ""))
        timeout = hook.get("timeout")
        cap = LONG_TIMEOUTS.get(name, (MAX_TIMEOUT_S, ""))[0]
        ok = hook.get("type") == "command" and isinstance(timeout, int) and 1 <= timeout <= cap
        check(f"timeout fixed and <= {cap}s: {event} {matcher or '*'} {name}", ok, repr(timeout))
    used = {script_of(h.get("command", "")) for _, _, h in entries}
    for name in LONG_TIMEOUTS:
        check(f"long-timeout pin still used: {name}", name in used)


def test_malformed_payloads() -> None:
    commands = sorted({(event, hook["command"], hook.get("onFailure")) for event, _, hook in hook_entries()})
    with tempfile.TemporaryDirectory() as d:
        project = Path(d) / "project"
        home = Path(d) / "home"
        project.mkdir()
        home.mkdir()
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project), HOME=str(home), CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT))
        env.pop("CURSOR_PLUGIN_ROOT", None)
        for event, command, on_failure in commands:
            argv = shlex.split(command.replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN_ROOT)))
            if argv and argv[0] == "python3":
                argv[0] = sys.executable
            name = script_of(command)
            bad = []
            for raw in [p.encode() for p in MALFORMED] + [INVALID_UTF8]:
                try:
                    r = subprocess.run(argv, input=raw, capture_output=True, cwd=str(project), env=env, timeout=60)
                except subprocess.TimeoutExpired:
                    bad.append(f"{raw[:30]!r}: timeout")
                    continue
                if r.returncode != 0 or b"Traceback" in r.stderr:
                    tail = r.stderr.decode("utf-8", "replace").strip().splitlines()[-1:]
                    bad.append(f"{raw[:30]!r}: exit {r.returncode} {tail}")
                    continue
                stdout = r.stdout.decode("utf-8", "replace").strip()
                if stdout.startswith("{"):
                    try:
                        json.loads(stdout)
                    except ValueError:
                        bad.append(f"{raw[:30]!r}: stdout is not valid JSON")
            label = f"{event} {name}" + (" (fails closed by design)" if on_failure == "block" else "")
            check(f"malformed payloads exit 0 without a traceback: {label}", not bad, "; ".join(bad))


def main() -> int:
    test_timeouts()
    test_malformed_payloads()
    print(f"\nResults: {_passes} passed, {len(_failures)} failed")
    return 1 if _failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
