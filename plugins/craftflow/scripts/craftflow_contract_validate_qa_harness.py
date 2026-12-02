#!/usr/bin/env python3
"""
craftflow_contract_validate_qa_harness.py

Cross-field rules for the qa-harness-builder Router Contract that the field-level schema
(schemas/qa-harness-builder.json) cannot express. Used by craftflow_contract_validate_pilot.py
for `--agent qa-harness-builder`. The contract has two modes (MODE: preflight | harness).

Both modes:
  - PRODUCT_CODE_TOUCHED is a boolean; true forces STATUS FAIL.
  - BLOCKING follows STATUS (BLOCKED and FAIL true, PASS false); PASS needs PHASE_STATUS completed, PROOF_STATUS passed,
    CRITICAL_ISSUES 0 and REMEDIATION_NEEDED false, and every CHECKS entry pass.
  - Every REPO_CURRENCY row has a repo and commits_behind as an integer >= 0 or null; null carries a non-empty `reason`.
  - A non-empty GRANT_NEEDED needs STATUS BLOCKED with NEXT_ACTION gate; NEXT_ACTION gate needs
    STATUS BLOCKED and at least one of GRANT_NEEDED, HUMAN_PREREQUISITES, CURRENCY_GATE non-empty.
  - Every CHECKS entry that did not pass carries a classification from the failure vocabulary.
  - Every BUG_CANDIDATES entry carries measured_on; a repo behind its default branch caps the
    severity at `unconfirmed`.
Preflight:
  - CHECKS, HUMAN_PREREQUISITES, REPO_CURRENCY, CURRENCY_GATE and COST_TIER_REACHED are present.
  - SERVICES_PROVISIONED non-empty (preflight booted something) forces STATUS FAIL.
  - Non-empty HUMAN_PREREQUISITES or CURRENCY_GATE forces BLOCKED with NEXT_ACTION gate; non-empty
    BLOCKED_ITEMS forces BLOCKED.
  - A prerequisite carries an acquisition; a gate entry carries repo, commits_behind and three options;
    the gate is derived from REPO_CURRENCY (every repo behind, and no other repo).
  - PASS needs a non-empty CHECKS and a non-empty REPO_CURRENCY.
Harness:
  - MUTATION_CHECKS, RERUN_CLEAN, TEARDOWN_VERIFIED, the scenario counts and TIER_COVERAGE are present.
  - PROOF_STATUS is the floor-met field the router reads: `passed` only with at least one `assertion_falsified`, in any STATUS.
  - A `survived` mutation forces FAIL; `not_applied` is invalid; `blocked` carries failing_assertion
    and blocked_reason; `assertion_falsified` and `survived` carry applied_evidence.
  - PASS needs PHASE_EXIT_READY, at least one `assertion_falsified` (a floor of zero is not a floor;
    the per-unit count comes from the test plan and is judged by the spec-axis review), RERUN_CLEAN,
    TEARDOWN_VERIFIED, artifacts, a manifest, no BLOCKED_ITEMS, and implemented == planned or every
    missing scenario listed in SCENARIOS_UNIMPLEMENTED.

`qa_harness_violations(parsed)` returns [{"field", "reason"}, ...]; it never raises for a malformed
`parsed` (odd shapes are left to the schema pass or reported).
"""
from __future__ import annotations

from typing import Any, List

from craftflow_contract_validate_qa_researcher import _has_content, _nonempty_list, _nonempty_str

CLASSES = ("missing-input", "wrong-guess", "defect")
OUTCOMES = ("assertion_falsified", "blocked", "not_applied", "survived")


def _entries(value: Any) -> List[Any]:
    return [x for x in value if _has_content(x)] if isinstance(value, list) else []


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def qa_harness_violations(parsed: dict) -> List[dict]:
    out: List[dict] = []

    def bad(field: str, reason: str) -> None:
        out.append({"field": field, "reason": reason})

    verdict = parsed.get("verdict") if isinstance(parsed, dict) else None
    rationale = parsed.get("rationale") if isinstance(parsed, dict) else None
    if not isinstance(verdict, dict) or not isinstance(rationale, dict):
        return out  # the schema pass already reports the missing sections
    mode, status, action = verdict.get("MODE"), verdict.get("STATUS"), verdict.get("NEXT_ACTION")
    if mode not in ("preflight", "harness"):
        return out  # the schema pass reports a missing or unknown MODE

    prereqs, currency_gate = rationale.get("HUMAN_PREREQUISITES"), rationale.get("CURRENCY_GATE")
    grants = verdict.get("GRANT_NEEDED")

    # Both modes: the verdict, the gate pairing, the product boundary.
    touched = rationale.get("PRODUCT_CODE_TOUCHED")
    if not isinstance(touched, bool):
        bad("PRODUCT_CODE_TOUCHED", "PRODUCT_CODE_TOUCHED is a boolean")
    elif touched and status != "FAIL":
        bad("PRODUCT_CODE_TOUCHED", "PRODUCT_CODE_TOUCHED true forces STATUS FAIL")
    if status == "BLOCKED" and verdict.get("BLOCKING") is not True:
        bad("BLOCKING", "BLOCKED needs BLOCKING true")
    if status == "PASS" and verdict.get("BLOCKING") is True:
        bad("BLOCKING", "PASS needs BLOCKING false")
    if status == "FAIL" and verdict.get("BLOCKING") is not True:
        bad("BLOCKING", "FAIL needs BLOCKING true")
    if status == "PASS":
        if verdict.get("PHASE_STATUS") != "completed":
            bad("PHASE_STATUS", "PASS needs PHASE_STATUS completed")
        for field, want in (("PROOF_STATUS", "passed"), ("CRITICAL_ISSUES", 0), ("REMEDIATION_NEEDED", False)):
            if verdict.get(field) != want or type(verdict.get(field)) is not type(want):  # 0.0 and False are not the integer 0
                bad(field, f"PASS needs {field} {want if not isinstance(want, bool) else str(want).lower()}")
    if _nonempty_list(grants) and status != "BLOCKED":
        bad("GRANT_NEEDED", "GRANT_NEEDED is non-empty only with STATUS BLOCKED")
    if _nonempty_list(grants) and status == "BLOCKED" and action != "gate":
        bad("NEXT_ACTION", "BLOCKED with a GRANT_NEEDED entry needs NEXT_ACTION gate")
    if action == "gate":
        if status != "BLOCKED":
            bad("NEXT_ACTION", "NEXT_ACTION gate is only for STATUS BLOCKED")
        elif not (_nonempty_list(grants) or _nonempty_list(prereqs) or _nonempty_list(currency_gate)):
            bad("NEXT_ACTION", "a gate names what it waits for: GRANT_NEEDED, HUMAN_PREREQUISITES or CURRENCY_GATE is empty")
    checks = rationale.get("CHECKS")
    for index, entry in enumerate(_entries(checks), start=1):
        if not isinstance(entry, dict) or entry.get("result") not in ("pass", "fail"):
            bad("CHECKS", f"entry {index} has no result pass or fail")
        elif entry["result"] != "pass" and entry.get("classification") not in CLASSES:
            bad("CHECKS", f"failing entry {index} needs a classification of {'|'.join(CLASSES)}")
    if status == "PASS" and any(not isinstance(e, dict) or e.get("result") != "pass" for e in _entries(checks)):
        bad("CHECKS", "a PASS needs every check to pass")
    for index, entry in enumerate(_entries(rationale.get("REPO_CURRENCY")), start=1):
        behind = entry.get("commits_behind", "<absent>") if isinstance(entry, dict) else "<absent>"
        if not isinstance(entry, dict) or not _nonempty_str(entry.get("repo")) or not (behind is None or (_int(behind) and behind >= 0)):
            bad("REPO_CURRENCY", f"entry {index} needs a repo and commits_behind as an integer >= 0 or null")
        elif behind is None and not _nonempty_str(entry.get("reason")):
            bad("REPO_CURRENCY", f"entry {index} has commits_behind null and needs a non-empty reason")
    for index, entry in enumerate(_entries(rationale.get("BUG_CANDIDATES")), start=1):
        measured = entry.get("measured_on") if isinstance(entry, dict) else None
        if not isinstance(measured, list) or not any(isinstance(m, dict) and "commits_behind" in m for m in measured):
            bad("BUG_CANDIDATES", f"entry {index} has no measured_on with commits_behind")
        elif any(isinstance(m, dict) and m.get("commits_behind") is not None and not (_int(m["commits_behind"]) and m["commits_behind"] >= 0) for m in measured):
            bad("BUG_CANDIDATES", f"entry {index} has a measured_on commits_behind that is not an integer >= 0 or null")
        elif any(isinstance(m, dict) and (m["commits_behind"] is None or m["commits_behind"] > 0) for m in measured if isinstance(m, dict) and "commits_behind" in m) \
                and entry.get("severity") != "unconfirmed":
            bad("BUG_CANDIDATES", f"entry {index} was measured on a stale or unmeasurable checkout (commits_behind > 0 or null) and must be severity unconfirmed")

    if mode == "preflight":
        _preflight(rationale, verdict, bad)
    else:
        _harness(rationale, verdict, bad)
    return out


def _preflight(rationale: dict, verdict: dict, bad: Any) -> None:
    status, action = verdict.get("STATUS"), verdict.get("NEXT_ACTION")
    for field in ("CHECKS", "HUMAN_PREREQUISITES", "REPO_CURRENCY", "CURRENCY_GATE"):
        if not isinstance(rationale.get(field), list):
            bad(field, f"a preflight contract carries {field} as a list")
    if not _nonempty_str(rationale.get("COST_TIER_REACHED")):
        bad("COST_TIER_REACHED", "a preflight contract names the tier it reached")
    prereqs, gate = _entries(rationale.get("HUMAN_PREREQUISITES")), _entries(rationale.get("CURRENCY_GATE"))
    if _nonempty_list(rationale.get("SERVICES_PROVISIONED")) and status != "FAIL":
        bad("SERVICES_PROVISIONED", "preflight never boots a service: a non-empty SERVICES_PROVISIONED forces STATUS FAIL")
    for field, found in (("HUMAN_PREREQUISITES", prereqs), ("CURRENCY_GATE", gate)):
        if found and (status != "BLOCKED" or action != "gate"):
            bad(field, f"a non-empty {field} forces STATUS BLOCKED with NEXT_ACTION gate")
    if _nonempty_list(rationale.get("BLOCKED_ITEMS")) and status != "BLOCKED":
        bad("BLOCKED_ITEMS", "a non-empty BLOCKED_ITEMS forces STATUS BLOCKED in preflight")
    for index, entry in enumerate(prereqs, start=1):
        if not isinstance(entry, dict) or not _nonempty_str(entry.get("acquisition")):
            bad("HUMAN_PREREQUISITES", f"entry {index} has no acquisition recipe")
    for index, entry in enumerate(gate, start=1):
        options = entry.get("options") if isinstance(entry, dict) else None
        if not isinstance(entry, dict) or not _nonempty_str(entry.get("repo")) or not _int(entry.get("commits_behind")):
            bad("CURRENCY_GATE", f"entry {index} needs repo and an integer commits_behind")
        elif not (isinstance(options, list) and len(options) == 3 and all(_nonempty_str(o) for o in options)):
            bad("CURRENCY_GATE", f"entry {index} needs exactly three non-empty options")
    behind = {e.get("repo") for e in _entries(rationale.get("REPO_CURRENCY"))
              if isinstance(e, dict) and _int(e.get("commits_behind")) and e["commits_behind"] > 0}
    gated = {e.get("repo") for e in gate if isinstance(e, dict)}
    if behind != gated:
        bad("CURRENCY_GATE", f"the gate is derived from REPO_CURRENCY: repos behind are {sorted(map(str, behind))}, gated {sorted(map(str, gated))}")
    if status == "PASS":
        for field in ("CHECKS", "REPO_CURRENCY"):
            if not _nonempty_list(rationale.get(field)):
                bad(field, f"a preflight PASS measured something: {field} is non-empty")


def _harness(rationale: dict, verdict: dict, bad: Any) -> None:
    status = verdict.get("STATUS")
    for field, ok in (("MUTATION_CHECKS", isinstance(rationale.get("MUTATION_CHECKS"), list)),
                      ("RERUN_CLEAN", isinstance(rationale.get("RERUN_CLEAN"), bool)),
                      ("TEARDOWN_VERIFIED", isinstance(rationale.get("TEARDOWN_VERIFIED"), bool)),
                      ("SCENARIOS_IMPLEMENTED", _int(rationale.get("SCENARIOS_IMPLEMENTED")) and _int(rationale.get("SCENARIOS_PLANNED"))),
                      ("SCENARIOS_UNIMPLEMENTED", isinstance(rationale.get("SCENARIOS_UNIMPLEMENTED"), list)),
                      ("TIER_COVERAGE", isinstance(rationale.get("TIER_COVERAGE"), dict))):
        if not ok:
            bad(field, f"a harness contract carries a well-formed {field}")
    mutations = _entries(rationale.get("MUTATION_CHECKS"))
    for index, entry in enumerate(mutations, start=1):
        outcome = entry.get("outcome") if isinstance(entry, dict) else None
        if outcome not in OUTCOMES:
            bad("MUTATION_CHECKS", f"entry {index} has no outcome of {'|'.join(OUTCOMES)}")
        elif outcome == "not_applied":
            bad("MUTATION_CHECKS", f"entry {index} is not_applied: apply it with evidence or record it blocked")
        elif outcome == "blocked" and not (_nonempty_str(entry.get("failing_assertion")) and _nonempty_str(entry.get("blocked_reason"))):
            bad("MUTATION_CHECKS", f"blocked entry {index} needs failing_assertion and blocked_reason")
        elif outcome in ("assertion_falsified", "survived") and not _nonempty_str(entry.get("applied_evidence")):
            bad("MUTATION_CHECKS", f"entry {index} has no applied_evidence")
        elif outcome == "assertion_falsified" and not _nonempty_str(entry.get("failing_assertion")):
            bad("MUTATION_CHECKS", f"falsified entry {index} names no failing_assertion")
    floor_met = any(isinstance(e, dict) and e.get("outcome") == "assertion_falsified" for e in mutations)
    if status != "PASS" and not floor_met and verdict.get("PROOF_STATUS") == "passed":  # a PASS reports the floor below
        bad("PROOF_STATUS", "PROOF_STATUS passed claims the mutation floor is met: with no assertion_falsified it is gaps_found")
    survived = any(isinstance(e, dict) and e.get("outcome") == "survived" for e in mutations)
    if survived and status != "FAIL":
        bad("MUTATION_CHECKS", "a survived mutation forces STATUS FAIL")
    if status != "PASS":
        return
    if not floor_met:
        bad("MUTATION_CHECKS", "PASS needs at least one assertion_falsified mutation: a floor of zero is not a floor")
    if verdict.get("PHASE_EXIT_READY") is not True:
        bad("PHASE_EXIT_READY", "PASS needs PHASE_EXIT_READY true")
    for field in ("RERUN_CLEAN", "TEARDOWN_VERIFIED"):
        if rationale.get(field) is not True:
            bad(field, f"PASS needs {field} true")
    if not _nonempty_list(rationale.get("ARTIFACTS_CREATED")):
        bad("ARTIFACTS_CREATED", "PASS needs a non-empty ARTIFACTS_CREATED")
    if not _nonempty_str(rationale.get("HARNESS_MANIFEST")):
        bad("HARNESS_MANIFEST", "PASS needs a non-null HARNESS_MANIFEST")
    if _nonempty_list(rationale.get("BLOCKED_ITEMS")):
        bad("BLOCKED_ITEMS", "PASS needs BLOCKED_ITEMS empty")
    done, planned = rationale.get("SCENARIOS_IMPLEMENTED"), rationale.get("SCENARIOS_PLANNED")
    if _int(done) and _int(planned) and done < planned and len(_entries(rationale.get("SCENARIOS_UNIMPLEMENTED"))) < planned - done:
        bad("SCENARIOS_IMPLEMENTED", "PASS needs implemented == planned, or every missing scenario listed in SCENARIOS_UNIMPLEMENTED")
