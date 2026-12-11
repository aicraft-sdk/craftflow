#!/usr/bin/env python3
"""Offline checks for tests/live/harvest_routes_route.py (LV-ROUTE): announce parsing and the judge. No claude."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "live"))
rt = importlib.import_module("harvest_routes_route")

passed = failed = 0


def check(label, got, want):
    global passed, failed
    if got == want:
        passed += 1
    else:
        failed += 1
        print("  FAIL %s: got %r want %r" % (label, got, want))


CASES = [
    ("-> ORIENT workflow (signals: how does X work)", "ORIENT", None),
    ("I'll route this.\n-> BUILD workflow (signals: add)\n-> FAST-PATH BUILD (no risk signals)", "BUILD", "FAST"),
    ("-> BUILD workflow (signals: add)\n-> FULL BUILD (risk signals: password)", "BUILD", "FULL"),
    ("-> DIRECT lane (BUILD, no risk signals)", "BUILD", "DIRECT"),
    ("-> DEBUG workflow (signals: crash, fix)\nthen\n-> DIRECT lane (DEBUG, no risk signals)", "DEBUG", "DIRECT"),
    ("-> DEBUG workflow (signals: fix)", "DEBUG", "STANDARD"),
    ("`-> CODEBASE-HEALTH workflow (signals: codebase health)`", "CODEBASE-HEALTH", None),
    ("**→ QA workflow (signals: e2e)**", "QA", None),
    ("-> TRIAGE workflow (signals: triage)\n-> BUILD workflow (handoff)", "TRIAGE", None),
    ("Tokyo is 9 hours ahead of UTC.", None, None),
    ("-> FAST-PATH BUILD [ESCALATED] (verifier FAIL)", "BUILD", "FAST"),
    ("x -> y is a mapping, not a route", None, None),
]
for text, route, lane in CASES:
    got = rt.parse_announce(text)
    check("route of %r" % text[:40], got["route"], route)
    check("lane of %r" % text[:40], got["lane"], lane)

check("8 prompts, one per route", sorted(label for label, _ in rt.PROMPTS), sorted(rt.ROUTES))
ok = [{"label": r, "route": r, "ran": True} for r in rt.ROUTES]
check("all correct passes", rt.judge(ok)[0], "PASS")
one_off = ok[:-1] + [{"label": "CODEBASE-HEALTH", "route": "REVIEW", "ran": True}]
check("7 of 8 passes", rt.judge(one_off)[0], "PASS")
two_off = one_off[:-2] + [{"label": "QA", "route": "BUILD", "ran": True}, one_off[-1]]
check("6 of 8 fails", rt.judge(two_off)[0], "FAIL:routes_6_of_8")
check("a session that never ran fails", rt.judge(ok[:-1] + [{"label": "CODEBASE-HEALTH", "route": None, "ran": False}])[0],
      "FAIL:claude_session_failed")

print("Results: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
