#!/usr/bin/env python3
"""
craftflow_contract_validate_qa_executor.py

Cross-field rules for the qa-executor Router Contract that the field-level schema (schemas/qa-executor.json) cannot
express. Used by craftflow_contract_validate_pilot.py for `--agent qa-executor [--project <root>]`.

Verdict and boundary:
  - BLOCKING follows STATUS (BLOCKED and FAIL true, PASS false).
  - TEST_CODE_TOUCHED and PRODUCT_CODE_TOUCHED are booleans; true forces FAIL. A leaked or not_run teardown forces FAIL.
    These integrity failures outrank a blocked scenario: the status is FAIL, never BLOCKED.
  - SCENARIOS_BLOCKED > 0 forces BLOCKED (unless an integrity failure forces FAIL). BLOCKED names what blocked: a blocked
    scenario, an environment that never became ready, or a GRANT_NEEDED entry. A failed scenario never reports BLOCKED
    when nothing is blocked.
  - NEXT_ACTION gate needs BLOCKED and a non-empty GRANT_NEEDED, and a non-empty GRANT_NEEDED needs BLOCKED with gate.
PASS needs:
  - total == passed, failed == 0 (blocked == 0 by the rule above), at least one scenario, TEARDOWN_STATUS clean, ENV_READY true,
    PHASE_STATUS completed, PHASE_EXIT_READY true, PROOF_STATUS passed, CRITICAL_ISSUES 0, REMEDIATION_NEEDED false;
  - REPORT_FILE is `.craftflow/qa/<wf>/report.md` and exists under `--project` (a PASS validated without `--project` cannot
    prove the report and is invalid; any other status checks the file only when `--project` is given).
Evidence:
  - len(EVIDENCE) == SCENARIOS_TOTAL and the PASS/FAIL/BLOCKED entries match the three counts.
  - Each entry has a non-empty command, expected and actual, a status, a list `stub_reach`; FAIL needs a `failure_class` of the
    failure vocabulary; a PASS entry has no NOT_CHECKED observation point and an empty `stub_reach` (unproven by stub is never PASS).
  - FAILURE_CLASS_COUNTS carries missing_input, wrong_guess, defect and unconfirmed, equal to what the evidence and candidates derive.
Teardown: leaked names LEAKED_RESOURCES and says what was checked; not_run says why; clean lists no leak.
Bug candidates (defect only, at emission):
  - failure_class is `defect`, and the candidate's `scenario` names an EVIDENCE entry that failed with class `defect`.
  - repro, repro_command, env_setup_command and evidence are non-empty; measured_on carries commits_behind (a repo behind or
    unmeasurable caps the severity at `unconfirmed`); siblings_swept lists every member with a finding for each; a suspected_service
    comes with its suspicion_basis. CRITICAL_ISSUES equals the number of critical candidates.

`qa_executor_violations(parsed, project=None)` returns [{"field", "reason"}, ...]; it never raises for a malformed `parsed`.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, List, Optional

from craftflow_contract_validate_qa_researcher import _has_content, _nonempty_list, _nonempty_str

CLASSES = ("missing-input", "wrong-guess", "defect")
STATUSES = ("PASS", "FAIL", "BLOCKED")
COUNT_KEYS = ("missing_input", "wrong_guess", "defect", "unconfirmed")
REPORT_RE = re.compile(r"^\.craftflow/qa/wf-[A-Za-z0-9-]+/report\.md$")


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _entries(value: Any) -> List[Any]:
    return [x for x in value if _has_content(x)] if isinstance(value, list) else []


def _dicts(value: Any) -> List[dict]:
    return [x for x in _entries(value) if isinstance(x, dict)]


def qa_executor_violations(parsed: dict, project: Optional[str] = None) -> List[dict]:
    out: List[dict] = []

    def bad(field: str, reason: str) -> None:
        out.append({"field": field, "reason": reason})

    verdict = parsed.get("verdict") if isinstance(parsed, dict) else None
    rationale = parsed.get("rationale") if isinstance(parsed, dict) else None
    if not isinstance(verdict, dict) or not isinstance(rationale, dict):
        return out  # the schema pass already reports the missing sections
    status, action = verdict.get("STATUS"), verdict.get("NEXT_ACTION")
    if status not in STATUSES:
        return out  # the schema pass reports an unknown STATUS
    grants = verdict.get("GRANT_NEEDED")

    _verdict_rules(verdict, rationale, status, action, grants, bad)
    evidence = _evidence_rules(rationale, status, bad)
    _teardown_rules(rationale, status, bad)
    candidates = _candidate_rules(rationale, evidence, bad)
    _count_rules(verdict, rationale, evidence, candidates, bad)
    _report_rules(rationale, status, project, bad)
    return out


def _verdict_rules(verdict: dict, rationale: dict, status: str, action: Any, grants: Any, bad: Any) -> None:
    for flag in ("TEST_CODE_TOUCHED", "PRODUCT_CODE_TOUCHED"):
        value = rationale.get(flag)
        if not isinstance(value, bool):
            bad(flag, f"{flag} is a boolean")
        elif value and status != "FAIL":
            bad(flag, f"{flag} true forces STATUS FAIL: the executor witnesses, it never repairs")
    if status == "PASS" and verdict.get("BLOCKING") is True:
        bad("BLOCKING", "PASS needs BLOCKING false")
    if status != "PASS" and verdict.get("BLOCKING") is not True:
        bad("BLOCKING", f"{status} needs BLOCKING true")
    counts = {k: rationale.get(k) for k in ("SCENARIOS_TOTAL", "SCENARIOS_PASSED", "SCENARIOS_FAILED", "SCENARIOS_BLOCKED")}
    if not all(_int(v) and v >= 0 for v in counts.values()):
        bad("SCENARIOS_TOTAL", "the scenario counts are integers >= 0")
        return
    total, passed, failed, blocked = counts.values()
    integrity = (rationale.get("TEST_CODE_TOUCHED") is True or rationale.get("PRODUCT_CODE_TOUCHED") is True
                 or rationale.get("TEARDOWN_STATUS") in ("leaked", "not_run"))
    if status == "PASS":
        if total != passed:
            bad("SCENARIOS_PASSED", "PASS needs SCENARIOS_TOTAL == SCENARIOS_PASSED")
        if failed != 0:
            bad("SCENARIOS_FAILED", "PASS needs SCENARIOS_FAILED 0")
        if total < 1:
            bad("SCENARIOS_TOTAL", "a PASS ran at least one scenario: a run of nothing proves nothing")
        if rationale.get("ENV_READY") is not True:
            bad("ENV_READY", "PASS needs ENV_READY true")
        if rationale.get("TEARDOWN_STATUS") != "clean":
            bad("TEARDOWN_STATUS", "PASS needs TEARDOWN_STATUS clean")
        if verdict.get("PHASE_STATUS") != "completed":
            bad("PHASE_STATUS", "PASS needs PHASE_STATUS completed")
        if verdict.get("PHASE_EXIT_READY") is not True:
            bad("PHASE_EXIT_READY", "PASS needs PHASE_EXIT_READY true")
        if verdict.get("PROOF_STATUS") != "passed":
            bad("PROOF_STATUS", "PASS needs PROOF_STATUS passed")
        if verdict.get("REMEDIATION_NEEDED") is not False:
            bad("REMEDIATION_NEEDED", "PASS needs REMEDIATION_NEEDED false")
    if blocked > 0 and not integrity and status != "BLOCKED":
        bad("STATUS", "SCENARIOS_BLOCKED > 0 forces STATUS BLOCKED: blocked is never rounded to PASS or FAIL")
    if status == "BLOCKED" and not integrity:
        if not (blocked > 0 or rationale.get("ENV_READY") is False or _nonempty_list(grants)):
            bad("STATUS", "BLOCKED names what blocked: a blocked scenario, ENV_READY false or a GRANT_NEEDED entry")
        elif failed > 0 and blocked == 0:
            bad("STATUS", "a failed scenario with nothing blocked is STATUS FAIL, not BLOCKED")
    if _nonempty_list(grants) and status != "BLOCKED":
        bad("GRANT_NEEDED", "GRANT_NEEDED is non-empty only with STATUS BLOCKED")
    if _nonempty_list(grants) and status == "BLOCKED" and action != "gate":
        bad("NEXT_ACTION", "BLOCKED with a GRANT_NEEDED entry needs NEXT_ACTION gate")
    if action == "gate" and (status != "BLOCKED" or not _nonempty_list(grants)):
        bad("NEXT_ACTION", "NEXT_ACTION gate needs STATUS BLOCKED and a non-empty GRANT_NEEDED")


def _evidence_rules(rationale: dict, status: str, bad: Any) -> List[dict]:
    raw = rationale.get("EVIDENCE")
    entries = _entries(raw)
    good = [e for e in entries if isinstance(e, dict)]
    if len(good) != len(entries):
        bad("EVIDENCE", "every EVIDENCE entry is a mapping")
    total = rationale.get("SCENARIOS_TOTAL")
    if _int(total) and len(entries) != total:
        bad("EVIDENCE", f"EVIDENCE has {len(entries)} entries, SCENARIOS_TOTAL is {total}: the accounting must reconcile")
    seen = {s: sum(1 for e in good if e.get("status") == s) for s in STATUSES}
    for key, state in (("SCENARIOS_PASSED", "PASS"), ("SCENARIOS_FAILED", "FAIL"), ("SCENARIOS_BLOCKED", "BLOCKED")):
        if _int(rationale.get(key)) and rationale[key] != seen[state]:
            bad("EVIDENCE", f"{seen[state]} entries have status {state}, {key} is {rationale[key]}")
    for index, entry in enumerate(good, start=1):
        for key in ("command", "expected", "actual"):
            if not _nonempty_str(entry.get(key)):
                bad("EVIDENCE", f"entry {index} has no {key}: `ran successfully` is not evidence")
        if entry.get("status") not in STATUSES:
            bad("EVIDENCE", f"entry {index} has no status of {'|'.join(STATUSES)}")
        elif entry["status"] == "FAIL" and entry.get("failure_class") not in CLASSES:
            bad("EVIDENCE", f"failing entry {index} needs a failure_class of {'|'.join(CLASSES)}")
        if not isinstance(entry.get("stub_reach"), list):
            bad("EVIDENCE", f"entry {index} has no stub_reach list (an empty list means no stub)")
        if entry.get("status") == "PASS":
            if _nonempty_list(entry.get("stub_reach")):
                bad("EVIDENCE", f"entry {index} passed on a stub: unproven by stub is never PASS")
            if any(isinstance(p, dict) and p.get("result") == "NOT_CHECKED" for p in _dicts(entry.get("observation_points"))):
                bad("EVIDENCE", f"entry {index} passed with a NOT_CHECKED observation point: an unchecked point is an untested assertion")
    return good


def _teardown_rules(rationale: dict, status: str, bad: Any) -> None:
    teardown = rationale.get("TEARDOWN_STATUS")
    leaked, evidence = rationale.get("LEAKED_RESOURCES"), rationale.get("TEARDOWN_EVIDENCE")
    if teardown in ("leaked", "not_run") and status != "FAIL":
        bad("TEARDOWN_STATUS", f"TEARDOWN_STATUS {teardown} forces STATUS FAIL")
    if teardown == "leaked" and not _nonempty_list(leaked):
        bad("LEAKED_RESOURCES", "a leaked teardown names what leaked")
    if teardown == "clean" and _nonempty_list(leaked):
        bad("LEAKED_RESOURCES", "a clean teardown lists no leaked resource")
    if teardown in ("leaked", "not_run") and not _nonempty_str(evidence):
        bad("TEARDOWN_EVIDENCE", "TEARDOWN_EVIDENCE says what was checked (leaked) or why teardown never ran (not_run)")


def _candidate_rules(rationale: dict, evidence: List[dict], bad: Any) -> List[dict]:
    candidates = _dicts(rationale.get("BUG_CANDIDATES"))
    if len(candidates) != len(_entries(rationale.get("BUG_CANDIDATES"))):
        bad("BUG_CANDIDATES", "every BUG_CANDIDATES entry is a mapping")
    defects = {e.get("scenario") for e in evidence if e.get("status") == "FAIL" and e.get("failure_class") == "defect"}
    for index, entry in enumerate(candidates, start=1):
        if entry.get("failure_class") != "defect":
            bad("BUG_CANDIDATES", f"entry {index} has failure_class {entry.get('failure_class')!r}: only a defect becomes a bug candidate")
        if entry.get("scenario") not in defects:
            bad("BUG_CANDIDATES", f"entry {index} names scenario {entry.get('scenario')!r}, which is no failing EVIDENCE entry of class defect")
        for key in ("repro", "repro_command", "env_setup_command", "evidence"):
            if not _nonempty_str(entry.get(key)):
                bad("BUG_CANDIDATES", f"entry {index} has no {key}: a report a debugger cannot start from is noise")
        _measured(entry, index, bad)
        _siblings(entry, index, bad)
        if _nonempty_str(entry.get("suspected_service")) and not _nonempty_str(entry.get("suspicion_basis")):
            bad("BUG_CANDIDATES", f"entry {index} has a suspected_service and no suspicion_basis: a suspicion is a hint and carries its basis")
    return candidates


def _measured(entry: dict, index: int, bad: Any) -> None:
    measured = entry.get("measured_on")
    if not isinstance(measured, list) or not any(isinstance(m, dict) and "commits_behind" in m for m in measured):
        bad("BUG_CANDIDATES", f"entry {index} has no measured_on with commits_behind")
        return
    rows = [m for m in measured if isinstance(m, dict) and "commits_behind" in m]
    if any(m["commits_behind"] is not None and not (_int(m["commits_behind"]) and m["commits_behind"] >= 0) for m in rows):
        bad("BUG_CANDIDATES", f"entry {index} has a measured_on commits_behind that is not an integer >= 0 or null")
    elif any(m["commits_behind"] is None or m["commits_behind"] > 0 for m in rows) and entry.get("severity") != "unconfirmed":
        bad("BUG_CANDIDATES", f"entry {index} was measured on a stale or unmeasurable checkout (commits_behind > 0 or null) and must be severity unconfirmed")


def _siblings(entry: dict, index: int, bad: Any) -> None:
    swept = entry.get("siblings_swept")
    if not isinstance(swept, dict) or not _nonempty_str(swept.get("set_name")) or not _nonempty_list(swept.get("members")):
        bad("BUG_CANDIDATES", f"entry {index} needs siblings_swept with a set_name and the members enumerated before comparing")
    elif len(_entries(swept.get("findings"))) < len(_entries(swept["members"])):
        bad("BUG_CANDIDATES", f"entry {index} has fewer sibling findings than members: the sweep stopped at the first interesting answer")


def _count_rules(verdict: dict, rationale: dict, evidence: List[dict], candidates: List[dict], bad: Any) -> None:
    derived = {
        "missing_input": sum(1 for e in evidence if e.get("status") == "FAIL" and e.get("failure_class") == "missing-input"),
        "wrong_guess": sum(1 for e in evidence if e.get("status") == "FAIL" and e.get("failure_class") == "wrong-guess"),
        "defect": sum(1 for e in evidence if e.get("status") == "FAIL" and e.get("failure_class") == "defect"),
        "unconfirmed": sum(1 for c in candidates if c.get("severity") == "unconfirmed"),
    }
    counts = rationale.get("FAILURE_CLASS_COUNTS")
    if not isinstance(counts, dict) or any(not _int(counts.get(k)) for k in COUNT_KEYS):
        bad("FAILURE_CLASS_COUNTS", f"FAILURE_CLASS_COUNTS carries an integer for each of {', '.join(COUNT_KEYS)}, zeros included")
    elif any(counts[k] != derived[k] for k in COUNT_KEYS):
        bad("FAILURE_CLASS_COUNTS", f"FAILURE_CLASS_COUNTS {({k: counts[k] for k in COUNT_KEYS})} does not match the evidence and candidates {derived}")
    critical = sum(1 for c in candidates if c.get("severity") == "critical")
    if verdict.get("CRITICAL_ISSUES") != critical or not _int(verdict.get("CRITICAL_ISSUES")):
        bad("CRITICAL_ISSUES", f"CRITICAL_ISSUES counts the critical bug candidates ({critical})")


def _report_rules(rationale: dict, status: str, project: Optional[str], bad: Any) -> None:
    report = rationale.get("REPORT_FILE")
    if not isinstance(report, str) or not REPORT_RE.fullmatch(report):
        bad("REPORT_FILE", "REPORT_FILE is `.craftflow/qa/<workflow_uuid>/report.md`, project-relative")
    elif project is not None:
        if not (Path(project) / report).is_file():
            bad("REPORT_FILE", f"{report} is not a file under the project: prose is not a report")
    elif status == "PASS":
        bad("REPORT_FILE", "a PASS needs the report on disk: validate with --project so the file can be checked")
