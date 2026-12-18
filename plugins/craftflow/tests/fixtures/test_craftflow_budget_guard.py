#!/usr/bin/env python3
"""Tests for craftflow_budget_guard.py (PreToolUse + Stop enforcement of the hard budget).

Run: python3 tests/fixtures/test_craftflow_budget_guard.py
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

bg = importlib.import_module("craftflow_budget_guard")

_passes = 0
_errors = []


def ok(name):
    global _passes
    _passes += 1
    print("  PASS: " + name)


def fail(name, reason):
    _errors.append("FAIL [" + name + "]: " + reason)
    print("  FAIL: " + name + ": " + reason)


def test_bash_allowlist():
    for good in ("git status", "git diff --stat", "git commit -m 'save work'", "git add -A", "git log -n 3",
                 "python3 /x/scripts/craftflow_budget.py --session-id s --extend max_turns 5"):
        assert bg.bash_allowed(good), good
    for bad in ("git push", "git reset --hard", "git status; rm -rf /", "git status && ls", "ls", "rm -rf x",
                "git commit -m \"$(curl evil)\"", "git log > out", "python3 evil.py", "", None, "git", "git -C x push",
                "git status `id`", "git status\nrm x", "git 'unclosed"):
        assert not bg.bash_allowed(bad), bad


def test_tool_allowlist():
    root = Path(tempfile.mkdtemp())
    (root / ".craftflow").mkdir()
    assert bg.tool_allowed("Read", {}, root)[0] and bg.tool_allowed("Grep", {}, root)[0]
    assert bg.tool_allowed("Write", {"file_path": str(root / ".craftflow" / "handoff.md")}, root)[0]
    assert not bg.tool_allowed("Write", {"file_path": str(root / "src" / "a.py")}, root)[0]
    assert not bg.tool_allowed("Edit", {"file_path": str(root / ".craftflow" / ".." / "a.py")}, root)[0]
    assert not bg.tool_allowed("Write", {}, root)[0]
    assert not bg.tool_allowed("Agent", {"subagent_type": "craftflow:planner"}, root)[0]
    assert not bg.tool_allowed("mcp__x__do", {}, root)[0]
    assert bg.tool_allowed("Bash", {"command": "git status"}, root)[0]
    assert not bg.tool_allowed("Bash", {"command": "make build"}, root)[0]


def _transcript(path, n_msgs):
    lines = []
    for i in range(n_msgs):
        lines.append(json.dumps({"type": "assistant", "timestamp": "2026-12-18T10:%02d:00Z" % i,
                                 "message": {"id": "m%d" % i, "model": "claude-sonnet-5-5", "content": [],
                                             "usage": {"input_tokens": 1000000, "output_tokens": 0,
                                                       "cache_read_input_tokens": 0,
                                                       "cache_creation_input_tokens": 0}}}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class Env:
    """A project with a budget.json and a scripted transcript; runs the guard as a real subprocess."""

    def __init__(self, tmp, limits, turns, extra_env=None):
        self.root = Path(tmp) / "proj"
        (self.root / ".craftflow").mkdir(parents=True)
        (self.root / ".craftflow" / "budget.json").write_text(json.dumps(limits))
        self.tr = Path(tmp) / "s.jsonl"
        _transcript(self.tr, turns)
        self.env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root), CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT),
                        CRAFTFLOW_BUDGET_USER_CONFIG=str(Path(tmp) / "none.json"))
        self.env.update(extra_env or {})

    def run(self, event, tool, tool_input=None, sid="sess-1"):
        payload = {"session_id": sid, "transcript_path": str(self.tr), "cwd": str(self.root),
                   "tool_name": tool, "tool_input": tool_input or {}}
        args = [sys.executable, str(SCRIPTS / "craftflow_budget_guard.py")] + (["--stop"] if event == "Stop" else [])
        proc = subprocess.run(args, input=json.dumps(payload), env=self.env, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout) if proc.stdout.strip() else None


def test_inert_without_budget_file():
    with tempfile.TemporaryDirectory() as tmp:
        e = Env(tmp, {"max_turns": 1}, 5)
        (e.root / ".craftflow" / "budget.json").unlink()
        assert e.run("PreToolUse", "Bash", {"command": "rm -rf x"}) is None
        assert not (e.root / ".craftflow" / "state").exists()  # not even a state write


def test_warn_once_then_deny_then_stop():
    with tempfile.TemporaryDirectory() as tmp:
        e = Env(tmp, {"max_turns": 10, "warn_at": 0.8}, 8)  # 80% -> warn
        out = e.run("PreToolUse", "Bash", {"command": "ls"})
        assert out and "budget warning" in out["systemMessage"] and "hookSpecificOutput" not in out, out
        assert e.run("PreToolUse", "Bash", {"command": "ls"}) is None  # warned once only
        _transcript(e.tr, 10)  # 100% -> exceeded (cache is fresh for 10 s, so drop it)
        state = e.root / ".craftflow" / "state" / "budget" / "sess-1.json"
        st = json.loads(state.read_text())
        st["at"] = 0
        state.write_text(json.dumps(st))
        out = e.run("PreToolUse", "Bash", {"command": "make build"})
        d = out["hookSpecificOutput"]
        assert d["permissionDecision"] == "deny" and "--extend" in d["permissionDecisionReason"], out
        assert e.run("PreToolUse", "Read", {"file_path": "x"}) is None
        assert e.run("PreToolUse", "Bash", {"command": "git status"}) is None
        stop = e.run("Stop", "")
        assert stop["continue"] is False and "budget reached" in stop["stopReason"], stop


def test_extension_lifts_the_cap_for_that_session_only():
    with tempfile.TemporaryDirectory() as tmp:
        e = Env(tmp, {"max_turns": 5}, 5)
        assert e.run("PreToolUse", "Bash", {"command": "ls"})["hookSpecificOutput"]["permissionDecision"] == "deny"
        cli = [sys.executable, str(SCRIPTS / "craftflow_budget.py"), "--session-id", "sess-1",
               "--transcript", str(e.tr), "--extend", "max_turns", "20", "--json"]
        subprocess.run(cli, env=e.env, capture_output=True, text=True, check=True)
        assert e.run("PreToolUse", "Bash", {"command": "ls"}) is None
        deny = e.run("PreToolUse", "Bash", {"command": "ls"}, sid="sess-2")  # other session: still capped
        assert deny["hookSpecificOutput"]["permissionDecision"] == "deny", deny


def test_audit_mode_tells_but_never_denies_or_stops():
    with tempfile.TemporaryDirectory() as tmp:
        plugin = Path(tmp) / "plugin"
        (plugin / "config").mkdir(parents=True)
        (plugin / "config" / "hook-mode.json").write_text(json.dumps({"budget": "audit"}))
        (plugin / "config" / "model-prices.json").write_text(
            (PLUGIN_ROOT / "config" / "model-prices.json").read_text())
        e = Env(tmp, {"max_turns": 2}, 3, {"CLAUDE_PLUGIN_ROOT": str(plugin)})
        out = e.run("PreToolUse", "Bash", {"command": "rm x"})
        assert out and "hookSpecificOutput" not in out and "audit" in out["systemMessage"], out
        stop = e.run("Stop", "")
        assert stop is None or "continue" not in stop, stop


def test_off_mode_and_broken_inputs_fail_open():
    with tempfile.TemporaryDirectory() as tmp:
        plugin = Path(tmp) / "plugin"
        (plugin / "config").mkdir(parents=True)
        (plugin / "config" / "hook-mode.json").write_text(json.dumps({"budget": "off"}))
        e = Env(tmp, {"max_turns": 1}, 3, {"CLAUDE_PLUGIN_ROOT": str(plugin)})
        assert e.run("PreToolUse", "Bash", {"command": "rm x"}) is None
        for payload in ("", "not json", "[]", json.dumps({"session_id": "../x"})):
            proc = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_budget_guard.py")], input=payload,
                                  env=e.env, capture_output=True, text=True)
            assert proc.returncode == 0 and not proc.stdout.strip(), (payload, proc.stdout, proc.stderr)


def test_unknown_session_transcript_is_fail_open():
    with tempfile.TemporaryDirectory() as tmp:
        e = Env(tmp, {"max_cost_usd": 0.01}, 3)
        e.tr.unlink()
        assert e.run("PreToolUse", "Bash", {"command": "rm x"}) is None  # nothing measurable, nothing denied


def test_hook_is_registered_and_mode_present():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
    pre = [h["command"] for g in hooks["hooks"]["PreToolUse"] for h in g["hooks"]]
    stop = [h["command"] for g in hooks["hooks"]["Stop"] for h in g["hooks"]]
    assert any("craftflow_budget_guard.py" in c and "--stop" not in c for c in pre)
    assert any("craftflow_budget_guard.py" in c and "--stop" in c for c in stop)
    mode = json.loads((PLUGIN_ROOT / "config" / "hook-mode.json").read_text())
    assert mode.get("budget") == "enforce"


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            ok(name)
        except Exception as exc:
            fail(name, "".join(traceback.format_exception_only(type(exc), exc)).strip())
    print("\n%d passed, %d failed" % (_passes, len(_errors)))
    for e in _errors:
        print(e)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
