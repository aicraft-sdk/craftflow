#!/usr/bin/env python3
"""Tests for craftflow_budget.py (opt-in hard budgets: config, merge, tiers, usage, CLI).

Run: python3 tests/fixtures/test_craftflow_budget.py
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

cb = importlib.import_module("craftflow_budget")

PRICES = {"label": "ESTIMATE", "models": {
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.2, "cache_write_5m": 2.5, "cache_write_1h": 4.0}}}

_passes = 0
_errors = []


def ok(name):
    global _passes
    _passes += 1
    print("  PASS: " + name)


def fail(name, reason):
    _errors.append("FAIL [" + name + "]: " + reason)
    print("  FAIL: " + name + ": " + reason)


def test_parse_accepts_valid_and_warns_on_bad():
    limits, warns = cb.parse_config({"max_cost_usd": 5, "max_turns": 80.0, "warn_at": 0.7}, "u")
    assert limits == {"max_cost_usd": 5.0, "max_turns": 80, "warn_at": 0.7} and not warns, (limits, warns)
    bad, warns = cb.parse_config({"max_cost_usd": -1, "max_turns": True, "warn_at": 1.5, "nope": 1,
                                  "max_subagents": "3", "max_wall_minutes": float("nan")}, "u")
    assert bad == {} and len(warns) == 6, (bad, warns)
    only, warns = cb.parse_config([1], "u")
    assert only == {} and len(warns) == 1


def test_merge_is_stricter_wins_never_loosens():
    user = {"max_cost_usd": 5.0, "max_turns": 80, "warn_at": 0.9}
    project = {"max_cost_usd": 20.0, "max_turns": 40, "max_subagents": 3, "warn_at": 0.6}
    merged = cb.merge_limits(user, project)
    assert merged == {"max_cost_usd": 5.0, "max_turns": 40, "max_subagents": 3, "warn_at": 0.6}, merged
    assert user == {"max_cost_usd": 5.0, "max_turns": 80, "warn_at": 0.9}  # not mutated


def test_extension_only_grows_existing_limits():
    out = cb.apply_extension({"max_cost_usd": 5.0, "max_turns": 10}, {"max_cost_usd": 2.5, "max_subagents": 4, "max_turns": -3})
    assert out == {"max_cost_usd": 7.5, "max_turns": 10}, out
    assert cb.apply_extension({"max_turns": 10}, None) == {"max_turns": 10}


def test_evaluate_tiers_and_boundaries():
    limits = {"max_cost_usd": 10.0, "max_turns": 100}
    usage = {"cost_usd": 7.99, "turns": 10, "subagents": 0, "wall_minutes": 1.0}
    assert cb.evaluate(limits, usage)["level"] == "none"
    usage["cost_usd"] = 8.0
    assert cb.evaluate(limits, usage)["level"] == "warn"
    usage["cost_usd"] = 10.0
    r = cb.evaluate(limits, usage)
    assert r["level"] == "exceeded" and "max_cost_usd $10.00 of $10.00" in cb.describe(r), cb.describe(r)
    usage.update(cost_usd=1.0, turns=100)
    assert cb.evaluate(limits, usage)["level"] == "exceeded"


def test_unknown_cost_is_never_a_hit_but_turns_still_apply():
    limits = {"max_cost_usd": 1.0, "max_turns": 5}
    r = cb.evaluate(limits, {"cost_usd": None, "turns": 4, "subagents": 0, "wall_minutes": 0})
    assert r["level"] == "warn" and r["cost_unknown"] is True, r
    r = cb.evaluate(limits, {"cost_usd": None, "turns": 5, "subagents": 0, "wall_minutes": 0})
    assert r["level"] == "exceeded"
    assert cb.evaluate({}, {"cost_usd": 99.0, "turns": 99, "subagents": 9, "wall_minutes": 9})["level"] == "none"


def test_mode_resolution():
    assert cb.resolve_mode("audit") == "audit" and cb.resolve_mode("off") == "off"
    assert cb.resolve_mode("bogus") == "enforce" and cb.resolve_mode(None) == "enforce"


def test_load_limits_merges_user_and_project_files():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "user.json").write_text(json.dumps({"max_cost_usd": 5, "max_turns": 80}))
        proj = t / "proj"
        (proj / ".craftflow").mkdir(parents=True)
        (proj / ".craftflow" / "budget.json").write_text(json.dumps({"max_cost_usd": 50, "max_turns": 20, "x": 1}))
        env = {"CRAFTFLOW_BUDGET_USER_CONFIG": str(t / "user.json"), "CLAUDE_PROJECT_DIR": str(proj)}
        limits, warns, root = cb.load_limits({"cwd": str(proj)}, env)
        assert limits == {"max_cost_usd": 5.0, "max_turns": 20} and root == proj, (limits, root)
        assert len(warns) == 1 and "unknown key" in warns[0], warns
        limits, warns, _ = cb.load_limits({}, {"CRAFTFLOW_BUDGET_USER_CONFIG": str(t / "missing.json"),
                                               "CLAUDE_PROJECT_DIR": str(t / "empty")})
        assert limits == {} and warns == []  # inert without a file, silent


def test_corrupt_and_oversized_config_is_ignored_with_warning():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "u.json").write_text("{not json")
        env = {"CRAFTFLOW_BUDGET_USER_CONFIG": str(t / "u.json"), "CLAUDE_PROJECT_DIR": str(t)}
        limits, warns, _ = cb.load_limits({}, env)
        assert limits == {} and len(warns) == 1 and "unreadable" in warns[0], warns
        (t / "u.json").write_text(" " * (cb.CONFIG_MAX_BYTES + 1))
        limits, warns, _ = cb.load_limits({}, env)
        assert limits == {} and "larger than" in warns[0], warns


def test_session_state_roundtrip_and_unsafe_ids():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        assert cb.read_extension(root, "s-1") == {}
        path = cb.write_extension(root, "s-1", {"max_turns": 10})
        assert path is not None and cb.read_extension(root, "s-1") == {"max_turns": 10}
        for bad in ("../x", "a/b", "", None, "x" * 129):
            assert cb.write_extension(root, bad, {"max_turns": 1}) is None, bad
            assert cb.read_extension(root, bad) == {}


def _transcript(path, n_msgs):
    lines = []
    for i in range(n_msgs):
        lines.append(json.dumps({"type": "assistant", "timestamp": "2026-12-18T10:%02d:00Z" % (i * 5),
                                 "message": {"id": "m%d" % i, "model": "claude-sonnet-5-5", "content": [],
                                             "usage": {"input_tokens": 1000000, "output_tokens": 0,
                                                       "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_gather_usage_main_and_subagents():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        tr = t / "s.jsonl"
        _transcript(tr, 3)  # 3 turns x 1M input tokens x $2/M = $6, 10 minutes
        log = t / "events.log"
        sub = {"event": "agent_usage", "session_id": "S", "agent_id": "a1", "ts": "2026-12-18T10:01:00Z",
               "models": {"claude-sonnet-5-5": {"input_tokens": 1000000, "output_tokens": 0, "cache_read_input_tokens": 0,
                                                "cache_creation_input_tokens": 0, "cache_write_5m": 0, "cache_write_1h": 0,
                                                "messages": 1, "fast_messages": 0}}}
        other = dict(sub, session_id="OTHER", agent_id="a2")
        log.write_text(json.dumps(sub) + "\n" + json.dumps(other) + "\n")
        u = cb.gather_usage({"transcript_path": str(tr), "session_id": "S"}, str(log), PRICES)
        assert u["turns"] == 3 and u["subagents"] == 1, u
        assert abs(u["cost_usd"] - 8.0) < 1e-6 and abs(u["wall_minutes"] - 10.0) < 1e-6, u


def test_gather_usage_unknown_model_gives_unknown_cost_and_never_raises():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        tr = t / "s.jsonl"
        _transcript(tr, 2)
        u = cb.gather_usage({"transcript_path": str(tr), "session_id": "S"}, None, {"models": {}})
        assert u["cost_usd"] is None and u["turns"] == 2, u
        u = cb.gather_usage({"transcript_path": str(t / "missing.jsonl")}, None, PRICES)
        assert u == {"cost_usd": None, "turns": None, "subagents": None, "wall_minutes": None}, u
        assert cb.gather_usage({}, None, None)["turns"] is None


def test_cli_status_and_extend():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        proj = t / "proj"
        (proj / ".craftflow").mkdir(parents=True)
        (proj / ".craftflow" / "budget.json").write_text(json.dumps({"max_turns": 3}))
        tr = t / "s.jsonl"
        _transcript(tr, 3)
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(proj), CRAFTFLOW_BUDGET_USER_CONFIG=str(t / "none.json"))
        base = [sys.executable, str(SCRIPTS / "craftflow_budget.py"), "--transcript", str(tr), "--session-id", "S", "--json"]
        out = json.loads(subprocess.run(base, env=env, capture_output=True, text=True, check=True).stdout)
        assert out["result"]["level"] == "exceeded", out
        out = json.loads(subprocess.run(base + ["--extend", "max_turns", "10"], env=env, capture_output=True,
                                        text=True, check=True).stdout)
        assert out["limits"]["max_turns"] == 13 and out["result"]["level"] == "none", out
        bad = subprocess.run(base + ["--extend", "bogus", "1"], env=env, capture_output=True, text=True)
        assert bad.returncode == 2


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
