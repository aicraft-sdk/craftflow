#!/usr/bin/env python3
"""Fail-open counter: guards log a payload whose shape they can't check (craftflow_host_payload.shape_problems).

Run: python3 tests/fixtures/test_payload_shape_audit.py
(a) shape_problems() names what is missing in a tool-event payload and ignores non-tool events;
(b) every recorded host shape in tests/fixtures/host-payloads/ passes with no problem (Cursor raw payloads go
    through the adapter first), so a host renaming a field fails here;
(c) end to end, a guard fed a Bash payload without a command still allows it (no behaviour change) but writes one
    guard_unknown_payload event naming the problem and the keys, never the values;
(d) `craftflow_host_payload.py --report` counts those events.
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
SHAPES = Path(__file__).resolve().parent / "host-payloads"
sys.path.insert(0, str(SCRIPTS))
hp = importlib.import_module("craftflow_host_payload")
adapter = importlib.import_module("craftflow_cursor_adapter")

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name}: {detail}")


BASH = {"session_id": "s", "cwd": "/p", "hook_event_name": "PreToolUse", "tool_name": "Bash",
        "tool_input": {"command": "ls"}}


def test_shape_problems() -> None:
    check("full Bash payload", hp.shape_problems(BASH) == [], str(hp.shape_problems(BASH)))
    p = dict(BASH, tool_input={})
    check("Bash without command", hp.shape_problems(p) == ["Bash tool_input has no string command"], str(hp.shape_problems(p)))
    p = dict(BASH, tool_input=["ls"])
    check("tool_input not an object", "tool_input is not an object" in hp.shape_problems(p), str(hp.shape_problems(p)))
    p = dict(BASH, tool_name="run_shell_v2")
    check("unknown tool name", hp.shape_problems(p) == ["unknown tool_name 'run_shell_v2'"], str(hp.shape_problems(p)))
    p = dict(BASH)
    del p["cwd"]
    check("no cwd", hp.shape_problems(p) == ["no cwd"], str(hp.shape_problems(p)))
    p = dict(BASH, tool_name="Edit", tool_input={"old_string": "a"})
    check("Edit without a path", hp.shape_problems(p) == ["Edit tool_input has no file path"], str(hp.shape_problems(p)))
    p = {"hook_event_name": "PreToolUse", "cwd": "/p", "tool_input": {"command": "ls"}}
    check("tool event without tool_name", hp.shape_problems(p) == ["no tool_name"], str(hp.shape_problems(p)))
    check("MCP tools are known", hp.shape_problems(dict(BASH, tool_name="mcp__x__y", tool_input={})) == [], "")
    check("non-tool events are not audited", hp.shape_problems({"hook_event_name": "SessionStart"}) == [], "")
    check("non-dict payload", hp.shape_problems([]) == ["payload is not an object"], str(hp.shape_problems([])))


def test_recorded_shapes() -> None:
    files = sorted(SHAPES.glob("*.json"))
    check("recorded shapes exist", len(files) >= 7, str([f.name for f in files]))
    for f in files:
        raw = json.loads(f.read_text())
        payload = adapter.normalize_input(raw, "PreToolUse") if f.name.startswith("cursor-raw-") else hp.normalize(raw)
        probs = hp.shape_problems(payload)
        check(f"{f.name} has a shape the guards can check", probs == [], str(probs))


def run_guard(script: str, payload: dict, project: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
    env.pop("CURSOR_PLUGIN_ROOT", None)
    return subprocess.run([sys.executable, str(SCRIPTS / script)], input=json.dumps(payload), cwd=project,
                          capture_output=True, text=True, env=env, timeout=30)


def events(project: Path) -> list:
    log = project / ".craftflow" / "state" / "craftflow-hook-events.log"
    if not log.exists():
        return []
    return [e for e in map(json.loads, log.read_text().splitlines()) if e.get("event") == "guard_unknown_payload"]


def test_end_to_end() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        (project / ".craftflow" / "state").mkdir(parents=True)
        secret = "SECRET-VALUE-123"
        payload = dict(BASH, cwd=str(project), tool_input={"cmd": secret})
        proc = run_guard("craftflow_safe_shell_guard.py", payload, project)
        check("guard still allows (no behaviour change)", proc.returncode == 0 and "deny" not in proc.stdout,
              proc.stdout + proc.stderr)
        ev = events(project)
        check("one guard_unknown_payload event", len(ev) == 1, json.dumps(ev))
        if ev:
            e = ev[0]
            check("event names the problem", e.get("problems") == ["Bash tool_input has no string command"], json.dumps(e))
            check("event lists keys", e.get("tool_input_keys") == ["cmd"] and "tool_name" in e.get("keys", []), json.dumps(e))
            check("event never carries values", secret not in json.dumps(e), json.dumps(e))
            check("event names the script", e.get("script") == "craftflow_safe_shell_guard.py", json.dumps(e))
        run_guard("craftflow_safe_shell_guard.py", dict(BASH, cwd=str(project)), project)
        check("a good payload logs nothing", len(events(project)) == 1, json.dumps(events(project)))
        rep = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_host_payload.py"), "--report",
                              "--project-root", str(project)], capture_output=True, text=True, timeout=30)
        check("--report counts the event", rep.returncode == 0 and "1 guard_unknown_payload" in rep.stdout
              and "Bash tool_input has no string command" in rep.stdout, rep.stdout + rep.stderr)


def main() -> int:
    for fn in (test_shape_problems, test_recorded_shapes, test_end_to_end):
        print(f"[{fn.__name__}]")
        fn()
    print(f"\nResults: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
