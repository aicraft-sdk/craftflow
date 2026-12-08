#!/usr/bin/env python3
"""Tests for craftflow_session_cost.py (per-session cost meter) and its Stop-hook wiring.

Run: python3 tests/fixtures/test_craftflow_session_cost.py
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

csc = importlib.import_module("craftflow_session_cost")

PRICES = {
    "label": "ESTIMATE",
    "models": {
        "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.2, "cache_write_5m": 5.0, "cache_write_1h": 8.0},
        "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.2, "cache_write_5m": 2.5, "cache_write_1h": 4.0},
    },
}

_passes = 0
_errors = []


def ok(name):
    global _passes
    _passes += 1
    print("  PASS: " + name)


def fail(name, reason):
    _errors.append("FAIL [" + name + "]: " + reason)
    print("  FAIL: " + name + ": " + reason)


def _bucket(inp=0, out=0, cr=0, cw5=0, cw1=0, messages=1):
    return {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr,
            "cache_creation_input_tokens": cw5 + cw1, "cache_write_5m": cw5, "cache_write_1h": cw1,
            "messages": messages, "fast_messages": 0}


def _assistant(mid, model, usage, ts="2026-12-08T10:00:00Z"):
    return json.dumps({"type": "assistant", "timestamp": ts,
                       "message": {"id": mid, "model": model, "usage": usage, "content": []}})


def test_payload_carries_session_and_summary():
    summary = {"models": {"claude-opus-5-5": _bucket(out=10)}, "turns": 1, "primary_model": "claude-opus-5-5",
               "duration_s": 5.0, "error": None}
    row = csc.session_usage_payload({"session_id": "s1", "stop_hook_active": False}, summary, "audit")
    assert row["session_id"] == "s1"
    assert row["schema"] == 1
    assert row["mode"] == "audit"
    assert row["models"]["claude-opus-5-5"]["output_tokens"] == 10
    assert "event" not in row, "log_event would be overwritten by an event key"


def test_aggregate_main_plus_subagents_last_wins():
    s_old = {"session_id": "s1", "models": {"claude-opus-5-5": _bucket(out=1_000_000)}, "turns": 1}
    s_new = {"session_id": "s1", "models": {"claude-opus-5-5": _bucket(out=2_000_000, cr=1_000_000)}, "turns": 4}
    a1 = {"session_id": "s1", "agent_id": "a1", "models": {"claude-sonnet-5-5": _bucket(out=1_000_000)}}
    a1_refire = {"session_id": "s1", "agent_id": "a1", "models": {"claude-sonnet-5-5": _bucket(out=2_000_000)}}
    a2 = {"session_id": "s1", "agent_id": "a2", "models": {"claude-sonnet-5-5": _bucket(inp=1_000_000)}}
    other = {"session_id": "s2", "agent_id": "a3", "models": {"claude-sonnet-5-5": _bucket(out=1_000_000)}}
    report = csc.aggregate_sessions([s_old, s_new], [a1, a1_refire, a2, other], PRICES)
    by_id = {r["session_id"]: r for r in report["sessions"]}
    s1 = by_id["s1"]
    # main: 2M output x $20 + 1M cache read x $0.2 = 40.2
    assert abs(s1["main_cost_usd"] - 40.2) < 1e-9, s1
    # subagents: a1 last wins 2M x $10 = 20, a2 1M input x $2 = 2
    assert abs(s1["subagent_cost_usd"] - 22.0) < 1e-9, s1
    assert abs(s1["total_cost_usd"] - 62.2) < 1e-9, s1
    assert s1["subagents"] == 2
    assert s1["main_turns"] == 4
    assert abs(s1["cache_read_share"] - (1_000_000 / 6_000_000)) < 1e-9, s1
    # a session seen only through subagents still shows up, main cost unknown
    s2 = by_id["s2"]
    assert s2["main_cost_usd"] is None and abs(s2["subagent_cost_usd"] - 10.0) < 1e-9
    # s2 has no main-chain row, so its total is unknown and stays out of the priced totals
    assert s2["total_cost_usd"] is None
    assert report["totals"]["priced_sessions"] == 1
    assert abs(report["totals"]["total_cost_usd"] - 62.2) < 1e-9, report["totals"]


def test_unknown_model_cost_is_none_not_guessed():
    s = {"session_id": "s1", "models": {"mystery-model": _bucket(out=5)}, "turns": 1}
    report = csc.aggregate_sessions([s], [], PRICES)
    row = report["sessions"][0]
    assert row["main_cost_usd"] is None
    assert row["total_cost_usd"] is None


def test_sessions_sorted_by_cost_desc():
    a = {"session_id": "cheap", "models": {"claude-opus-5-5": _bucket(out=1)}, "turns": 1}
    b = {"session_id": "dear", "models": {"claude-opus-5-5": _bucket(out=1_000_000)}, "turns": 1}
    report = csc.aggregate_sessions([a, b], [], PRICES)
    assert [r["session_id"] for r in report["sessions"]] == ["dear", "cheap"]


def test_format_text_has_meter_line():
    s = {"session_id": "s1", "models": {"claude-opus-5-5": _bucket(out=1_000_000)}, "turns": 3}
    text = csc.format_text(csc.aggregate_sessions([s], [], PRICES))
    assert "s1" in text and "$20.00" in text and "ESTIMATE" in text, text


def test_stop_hook_logs_session_usage():
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        transcript = project / "t.jsonl"
        transcript.write_text("\n".join([
            json.dumps({"type": "user", "message": {"content": "hi"}}),
            _assistant("m1", "claude-opus-5-5", {"input_tokens": 3, "output_tokens": 7,
                                                 "cache_read_input_tokens": 100,
                                                 "cache_creation_input_tokens": 0}),
        ]) + "\n")
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project), CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT))
        payload = {"session_id": "sess-9", "transcript_path": str(transcript), "stop_hook_active": False}
        proc = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_stop_persist.py")],
                              input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)
        assert proc.returncode == 0, proc.stderr
        log = project / ".craftflow" / "state" / "craftflow-hook-events.log"
        rows = [json.loads(l) for l in log.read_text().splitlines() if '"session_usage"' in l]
        assert len(rows) == 1, log.read_text()
        assert rows[0]["session_id"] == "sess-9"
        assert rows[0]["models"]["claude-opus-5-5"]["output_tokens"] == 7


def test_stop_hook_never_fails_on_bad_transcript():
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, CLAUDE_PROJECT_DIR=tmp, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT))
        payload = {"session_id": "s", "transcript_path": "/nonexistent/x.jsonl"}
        proc = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_stop_persist.py")],
                              input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)
        assert proc.returncode == 0, proc.stderr


def test_cli_reads_log():
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "log"
        prices = Path(tmp) / "prices.json"
        prices.write_text(json.dumps(PRICES))
        rows = [
            {"event": "session_usage", "session_id": "s1", "models": {"claude-opus-5-5": _bucket(out=1_000_000)}, "turns": 2},
            {"event": "agent_usage", "session_id": "s1", "agent_id": "a", "models": {"claude-sonnet-5-5": _bucket(out=1_000_000)}},
            {"event": "pretool_guard", "note": "\"event\": \"session_usage\""},
        ]
        log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        proc = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_session_cost.py"), "--log", str(log),
                               "--prices", str(prices), "--json"], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, proc.stderr
        report = json.loads(proc.stdout)
        assert abs(report["sessions"][0]["total_cost_usd"] - 30.0) < 1e-9, report


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
        except Exception as exc:  # the harness reports every failure
            fail(name, type(exc).__name__ + ": " + str(exc) + "\n" + traceback.format_exc(limit=3))
        else:
            ok(name)
    if _errors:
        for err in _errors:
            print(err, file=sys.stderr)
        print("FAIL (" + str(_passes) + " passed, " + str(len(_errors)) + " failed)", file=sys.stderr)
        return 1
    print("OK (" + str(_passes) + " passed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
