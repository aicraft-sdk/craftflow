#!/usr/bin/env python3
"""H11 regression guard: the stop gate never nudges a QA workflow onward (SPEC-0018 / ADR-0055, QA route is advisory).

Run: python3 tests/fixtures/test_craftflow_stop_gate_qa.py
A QA artifact keeps a QA token in `phase_cursor` and has no `normalized_phases` (that array is BUILD's), so the next phase stays
unresolved. This pins existing behaviour: it guards the day the QA route goes live, it was not red first.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any, Dict, List

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

core = importlib.import_module("craftflow_stop_gate_core")

QA_TOKENS = ("qa", "qa-research", "qa-plan", "qa-plan-review", "qa-re-plan", "qa-plan-review-2", "qa-preflight", "qa-build",
             "re-qa-build", "qa-review", "qa-hunt", "qa-execute", "re-qa-execute")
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


def facts_for(artifact: Dict[str, Any]) -> Dict[str, Any]:
    return core.base_facts(workflow=core.workflow_facts(artifact, lambda p: True))


def main() -> int:
    for token in QA_TOKENS:
        facts = facts_for({"workflow_type": "QA", "phase_cursor": token, "phase_status": {}})
        nxt = core.next_phase(facts)
        check(f"{token}: no next phase resolves", nxt["phase"] is None and nxt["case"] == "none" and nxt["resolution"] == "unresolved", str(nxt))
        hits = core.hard_rules(facts)
        check(f"{token}: H09 and H02 hold the stop", "H09_no_next_phase" in hits and "H02_not_build_or_no_plan" in hits, str(hits))
        verdict = core.decide(hits, [], "other", None, facts["settings"])
        check(f"{token}: the verdict is needs_human with no action", verdict["verdict"] == "needs_human" and verdict["would_action"] == "none", str(verdict))
    phases = [{"phase_id": pid, "title": "t", "objective": "", "checks": [], "files": []} for pid in ("P1", "P2")]
    build = facts_for({"workflow_type": "BUILD", "plan_file": "docs/plans/x.md", "phase_cursor": "P1",
                       "phase_status": {"P1": {"status": "completed"}}, "normalized_phases": phases})
    nxt = core.next_phase(build)
    check("control: a BUILD artifact with normalized_phases does resolve its next phase (so QA's unresolved is meaningful)",
          nxt["phase"] is not None and nxt["phase"]["id"] == "P2" and nxt["resolution"] == "id_match", str(nxt))
    qa_with_phases = facts_for({"workflow_type": "QA", "phase_cursor": "P1", "phase_status": {"P1": {"status": "completed"}},
                                "normalized_phases": phases})
    check("control: H02 still holds a QA artifact that did carry normalized_phases",
          "H02_not_build_or_no_plan" in core.hard_rules(qa_with_phases), str(core.hard_rules(qa_with_phases)))
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
