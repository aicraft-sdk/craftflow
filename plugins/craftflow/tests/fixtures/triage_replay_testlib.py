#!/usr/bin/env python3
"""Shared helpers for the H7 TRIAGE replay controls (test_route_replay_triage.py, test_route_replay_triage_law.py): the pass/fail
tally, the fixture accessors and the scenario names. Split out of test_route_replay_triage.py by the file-size ratchet. Not a test."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import craftflow_route_replay_ch as ch
import craftflow_route_replay_handoff as rh
import craftflow_route_replay_triage as tri
import craftflow_route_replay_triage_seq as tri_seq

__all__ = ["ch", "rh", "tri", "tri_seq"]  # the replay modules, importable by the controls once this module set sys.path
PLUGIN_ROOT = Path(__file__).resolve().parents[2]

FIXTURE = PLUGIN_ROOT / "tests" / "fixtures" / "triage-pause-resume.json"
ROUTE, GRAPH, KERNEL, PROTOCOL, ROUTES = tri.ROUTE, tri.GRAPH, tri.KERNEL, tri.PROTOCOL, tri.CURSOR_ROUTES
_passes = 0
_errors: List[str] = []


def check(name: str, cond: bool, reason: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {reason}")
        print(f"  FAIL: {name}: {reason}")


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def scenario(prefix: str) -> dict:
    return copy.deepcopy(next(sc for sc in fixture()["scenarios"] if sc["name"].startswith(prefix)))


def step(sc: dict, op: str, nth: int = 0) -> dict:
    return [s for s in sc["steps"] if s["op"] == op][nth]


def idx(sc: dict, op: str, nth: int = 0) -> int:
    """Position of the nth step with this op (by position, not by value: a re-asked question is an identical dict)."""
    return [i for i, s in enumerate(sc["steps"]) if s["op"] == op][nth]


def agent_step(sc: dict, status: str = "") -> dict:
    return next(s for s in sc["steps"] if s["op"] == "agent" and (not status or s["status"] == status))


def named(prefix: str, mutate: Callable[[dict], None], message: str, label: str) -> None:
    """The scenario is clean, and after the mutation the oracle reports a problem containing `message`."""
    sc = scenario(prefix)
    before = tri.sequence_problems(sc)
    mutate(sc)
    got = tri.sequence_problems(sc)
    check(label, before == [] and any(message in p for p in got), f"clean before={before} want {message!r} in {got}")


INFO, GRILL, CAP, WONT, REJ = ("needs-info-pauses", "needs-grilling-grills", "second-needs-grilling", "wontfix-enhancement-confirmed",
                               "wontfix-declined")
READY, READY_HUMAN, FAIL_RETRY, FAIL_END = ("ready-for-agent-under-just-go", "ready-for-human", "agent-failure-skip", "agent-failure-ended")
STOP, CAP_END, NODESIGN, FINAL_FAIL = "needs-info-ended", "cap-ended", "a-grill-with-no-design", "a-needs-grilling-answer-to-the-final-pass"
ALREADY, BUGWF, DEBUGGER, DECLINED = "wontfix-reask", "wontfix-bug", "a-confirmed-bug", "ready-for-agent-declined"
FINAL_RETRY, POSTCAP, KEPT = ("a-needs-grilling-retry-of-the-final-pass", "a-needs-grilling-after-a-post-cap",
                              "wontfix-enhancement-with-an-existing-slug")


def agent_after(sc: dict, op: str, nth: int = -1) -> None:
    """Insert an agent result (the next pass number) right after the nth `op` step: the router resumed with no answer."""
    passes = max(s["pass"] for s in sc["steps"] if s["op"] == "agent")
    new = dict(agent_step(sc), **{"pass": passes + 1, "needs_grilling": False})
    where = [i for i, s in enumerate(sc["steps"]) if s["op"] == op][nth]
    sc["steps"].insert(where + 1, new)


def _raises(fn: Callable[[], Any], exc: type) -> bool:
    try:
        fn()
    except exc:
        return True
    return False


def tmp_root(files: Dict[str, str]) -> Path:
    root = Path(tempfile.mkdtemp(prefix="triage-replay-ctl-"))
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def report() -> int:
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0
