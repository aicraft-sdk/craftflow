#!/usr/bin/env python3
"""
Fixture tests for the qa-executor contract: the field schema plus the cross-field rules of
craftflow_contract_validate_qa_executor.py, all run through the pilot CLI
(`craftflow_contract_validate_pilot.py --agent qa-executor --project <root>`). Each rule has at least one valid and one invalid case.

Run from the plugin root:
    python3 tests/fixtures/test_contract_validate_qa_executor.py
"""
import copy
import importlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../scripts"))
qa_executor_violations = importlib.import_module("craftflow_contract_validate_qa_executor").qa_executor_violations
SCRIPT_PATH = os.path.join(HERE, "../../scripts/craftflow_contract_validate_pilot.py")

PASS = 0
FAIL = 0

WF = "wf-qa-20261204-120000-abcd1234"
REPORT = f".craftflow/qa/{WF}/report.md"
ROOT = tempfile.mkdtemp(prefix="qa-executor-contract-")
os.makedirs(os.path.join(ROOT, ".craftflow", "qa", WF))
PLAN = os.path.join(ROOT, ".craftflow", "qa", WF, "test-plan.md")
TEMPLATE = os.path.join(HERE, "../../templates/qa-report.template.md")


def render_report(c, verdict=None, counts=None, extra=""):
    """A filled report: the verdict line and the failure-class table carry what the contract says, no template placeholder is left."""
    counts = counts if counts is not None else c["rationale"]["FAILURE_CLASS_COUNTS"]
    rows = "\n".join(f"| {k.replace('_', '-')} | {counts[k]} |" for k in ("missing_input", "wrong_guess", "defect", "unconfirmed"))
    return (f"# QA Report: orders\n\n**Verdict:** {verdict or c['verdict']['STATUS']}\n**Run:** 2026-12-04T12:00:00Z\n\n"
            f"## 1. Failure classes\n\n| Class | Count |\n| ----- | ----- |\n{rows}\n\n## 2. Summary\n\nGET /orders/{{id}} answered.\n{extra}")

NOTES = {"learnings": [], "patterns": [], "verification": [], "deferred": []}
OBS = {"kind": "api", "expected": "201", "actual": "201", "result": "PASS"}
EV = {"scenario": "S-001 create order", "tier": "integration", "class": "happy-path", "command": "pytest tests/e2e/test_order.py::test_create",
      "expected": "201 and one row", "actual": "201 and one row", "exit_code": 0, "status": "PASS", "failure_class": None, "flaky": False,
      "stub_reach": [], "observation_points": [dict(OBS)]}
MEASURED = [{"repo": "api", "branch": "main", "sha": "abc1234", "commits_behind": 0}]
SIBLINGS = {"set_name": "none - single endpoint", "members": ["POST /orders"],
            "findings": [{"member": "POST /orders", "affected": True, "basis": "line 42 returns 500"}]}
CAND = {"title": "500 on empty cart", "severity": "high", "measured_on": MEASURED, "failure_class": "defect", "scenario": "S-002 empty cart",
        "tier": "integration", "expected": "422", "actual": "500", "repro": "post an empty cart", "repro_command": "curl -X POST /orders -d '{}'",
        "env_setup_command": "docker compose up -d", "evidence": "HTTP/1.1 500 Internal Server Error", "siblings_swept": SIBLINGS}
DEFECT_EV = dict(EV, scenario="S-002 empty cart", expected="422", actual="500", exit_code=1, status="FAIL", failure_class="defect")


def passing():
    v = {"STATUS": "PASS", "CONFIDENCE": 90, "PHASE_STATUS": "completed", "PHASE_EXIT_READY": True, "PROOF_STATUS": "passed",
         "CRITICAL_ISSUES": 0, "BLOCKING": False, "NEXT_ACTION": "complete", "GRANT_NEEDED": [], "REMEDIATION_NEEDED": False}
    r = {"SUMMARY": "ran 1 scenario", "REPORT_FILE": REPORT, "ENV_MODE": "local", "ENV_READY": True, "SCENARIOS_TOTAL": 1, "SCENARIOS_PASSED": 1,
         "SCENARIOS_FAILED": 0, "SCENARIOS_BLOCKED": 0, "SCENARIOS_FLAKY": 0, "EVIDENCE": [dict(EV)], "TEARDOWN_STATUS": "clean",
         "TEARDOWN_EVIDENCE": "docker ps shows nothing from this run", "LEAKED_RESOURCES": [], "COVERAGE_GAPS": [], "BUG_CANDIDATES": [],
         "FAILURE_CLASS_COUNTS": {"missing_input": 0, "wrong_guess": 0, "defect": 0, "unconfirmed": 0}, "HARNESS_ISSUES": [],
         "TEST_CODE_TOUCHED": False, "PRODUCT_CODE_TOUCHED": False, "ASSUMPTIONS": [], "BLOCKED_ITEMS": [], "SKIPPED_ITEMS": [],
         "SCOPE_INCREASES": [], "REMEDIATION_REASON": None, "MEMORY_NOTES": NOTES}
    return {"verdict": v, "rationale": r}


def emit(key, val, ind):
    pad = " " * ind
    if isinstance(val, dict) and val:
        return [f"{pad}{key}:"] + [ln for k, v in val.items() for ln in emit(k, v, ind + 2)]
    if isinstance(val, list) and val and all(isinstance(x, dict) for x in val):
        lines = [f"{pad}{key}:"]
        for item in val:
            first = True
            for k, v in item.items():
                if isinstance(v, (dict, list)) and v and (isinstance(v, dict) or all(isinstance(x, dict) for x in v)):
                    lines += emit(k, v, ind + 4)
                    first = False
                    continue
                lines.append(f"{pad}  {'- ' if first else '  '}{k}: {json.dumps(v)}")
                first = False
        return lines
    return [f"{pad}{key}: {json.dumps(val)}"]


def yaml(contract):
    return "\n".join(ln for section in ("verdict", "rationale") for ln in emit(section, contract[section], 0)) + "\n"


def run(body, project=ROOT, uuid=WF, phase=None):
    cmd = [sys.executable, SCRIPT_PATH, "--agent", "qa-executor", "--stdin"] + (["--project", project] if project else [])
    cmd += (["--workflow-uuid", uuid] if uuid else []) + (["--phase", phase] if phase else [])
    p = subprocess.run(cmd, input=body, capture_output=True, text=True)
    try:
        return p.returncode, json.loads(p.stdout)
    except ValueError:
        return p.returncode, None


def fields(contract, project=ROOT, uuid=WF, phase=None, report=None):
    """Write the report the contract describes (or `report` verbatim) to the project, then validate through the CLI."""
    if project == ROOT:
        with open(os.path.join(ROOT, REPORT), "w", encoding="utf-8") as handle:
            handle.write(render_report(contract) if report is None else report)
    code, result = run(yaml(contract), project, uuid, phase)
    return code, sorted({v["field"] for v in (result or {}).get("violations", [])})


def check(name, actual, expected):
    global PASS, FAIL
    if actual == expected:
        print(f"  PASS: {name}")
        PASS += 1
    else:
        print(f"  FAIL: {name}\n    expected: {expected!r}\n    actual:   {actual!r}")
        FAIL += 1


def edit(base, **changes):
    """Deep copy of `base` with `verdict.X` / `rationale.X` set via keyword v_X / r_X."""
    c = copy.deepcopy(base)
    for k, val in changes.items():
        c["verdict" if k.startswith("v_") else "rationale"][k[2:]] = val
    return c


OK = (0, [])
FAILED = dict(v_STATUS="FAIL", v_BLOCKING=True, v_NEXT_ACTION="remediation", v_PHASE_STATUS="partial", v_PHASE_EXIT_READY=False,
              v_PROOF_STATUS="gaps_found")
BLOCKED = dict(v_STATUS="BLOCKED", v_BLOCKING=True, v_NEXT_ACTION="complete", v_PHASE_STATUS="blocked", v_PHASE_EXIT_READY=False,
               v_PROOF_STATUS="gaps_found")
BLOCKED_EV = dict(EV, status="BLOCKED", exit_code=1, actual="ECONNREFUSED on service api", failure_class=None)


def with_defect():
    """A valid FAIL carrying one defect-class failure and its bug candidate."""
    return edit(passing(), **dict(FAILED, v_NEXT_ACTION="debug_offer"), r_SCENARIOS_PASSED=0, r_SCENARIOS_FAILED=1, r_EVIDENCE=[dict(DEFECT_EV)],
                r_BUG_CANDIDATES=[dict(CAND)], r_FAILURE_CLASS_COUNTS={"missing_input": 0, "wrong_guess": 0, "defect": 1, "unconfirmed": 0},
                v_CRITICAL_ISSUES=0)


print("[valid contracts]")
check("a clean PASS is valid", fields(passing()), OK)
check("a FAIL with one defect and its candidate is valid", fields(with_defect()), OK)
check("a BLOCKED run with a blocked scenario is valid",
      fields(edit(passing(), **BLOCKED, r_SCENARIOS_PASSED=0, r_SCENARIOS_BLOCKED=1, r_EVIDENCE=[dict(BLOCKED_EV)])), OK)

print("[field schema]")
code, fs = fields(edit(passing(), v_STATUS="MAYBE"))
check("an unknown STATUS is rejected", (code, "STATUS" in fs), (1, True))
bad = passing()
del bad["rationale"]["TEARDOWN_STATUS"]
code, fs = fields(bad)
check("a missing TEARDOWN_STATUS is rejected", (code, "TEARDOWN_STATUS" in fs), (1, True))
code, fs = fields(edit(passing(), r_TEARDOWN_STATUS="maybe"))
check("an unknown TEARDOWN_STATUS is rejected", (code, "TEARDOWN_STATUS" in fs), (1, True))

print("[PASS conjunction]")
check("PASS with total != passed is rejected", fields(edit(passing(), r_SCENARIOS_TOTAL=2)), (1, ["EVIDENCE", "SCENARIOS_PASSED"]))
check("PASS with a failed scenario is rejected",
      fields(edit(passing(), r_SCENARIOS_PASSED=0, r_SCENARIOS_FAILED=1, r_EVIDENCE=[dict(EV, status="FAIL", failure_class="wrong-guess")],
                  r_FAILURE_CLASS_COUNTS={"missing_input": 0, "wrong_guess": 1, "defect": 0, "unconfirmed": 0})), (1, ["SCENARIOS_FAILED", "SCENARIOS_PASSED"]))
check("PASS with environment not ready is rejected", fields(edit(passing(), r_ENV_READY=False)), (1, ["ENV_READY"]))
check("PASS with a leaked teardown is rejected",
      fields(edit(passing(), r_TEARDOWN_STATUS="leaked", r_LEAKED_RESOURCES=["container qa-db-1"])), (1, ["TEARDOWN_STATUS"]))
check("PASS with no scenario at all is rejected",
      fields(edit(passing(), r_SCENARIOS_TOTAL=0, r_SCENARIOS_PASSED=0, r_EVIDENCE=[])), (1, ["SCENARIOS_TOTAL"]))
check("PASS with a CRITICAL_ISSUES of 1 is rejected", fields(edit(passing(), v_CRITICAL_ISSUES=1)), (1, ["CRITICAL_ISSUES"]))
check("PASS with BLOCKING true is rejected", fields(edit(passing(), v_BLOCKING=True)), (1, ["BLOCKING"]))
check("a FAIL with BLOCKING false is rejected",
      fields(edit(with_defect(), v_BLOCKING=False)), (1, ["BLOCKING"]))

print("[PASS needs the report on disk]")
check("PASS naming a report file that does not exist is rejected",
      fields(edit(passing(), r_REPORT_FILE=".craftflow/qa/wf-qa-other/report.md")), (1, ["REPORT_FILE"]))
check("PASS with a report path outside .craftflow/qa/<wf>/report.md is rejected",
      fields(edit(passing(), r_REPORT_FILE="../report.md")), (1, ["REPORT_FILE"]))
check("PASS validated without --project cannot prove the report and is rejected", fields(passing(), project=None), (1, ["REPORT_FILE"]))
check("a FAIL without --project is not blocked on the report check", fields(with_defect(), project=None), OK)

print("[evidence reconciles with the scenario accounting]")
check("an EVIDENCE count that differs from SCENARIOS_TOTAL is rejected", fields(edit(passing(), r_EVIDENCE=[dict(EV), dict(EV)])), (1, ["EVIDENCE"]))
check("an EVIDENCE entry without actual is rejected", fields(edit(passing(), r_EVIDENCE=[dict(EV, actual="")])), (1, ["EVIDENCE"]))
check("an EVIDENCE entry without expected is rejected", fields(edit(passing(), r_EVIDENCE=[dict(EV, expected="")])), (1, ["EVIDENCE"]))
check("a PASS scenario with a NOT_CHECKED observation point is rejected",
      fields(edit(passing(), r_EVIDENCE=[dict(EV, observation_points=[dict(OBS, result="NOT_CHECKED")])])), (1, ["EVIDENCE"]))

print("[blocked scenarios force BLOCKED]")
check("PASS with a blocked scenario is rejected",
      fields(edit(passing(), r_SCENARIOS_TOTAL=2, r_SCENARIOS_PASSED=1, r_SCENARIOS_BLOCKED=1, r_EVIDENCE=[dict(EV), dict(BLOCKED_EV)])),
      (1, ["SCENARIOS_PASSED", "STATUS"]))
check("FAIL with a blocked scenario and no integrity failure is rejected (blocked forces BLOCKED)",
      fields(edit(passing(), **FAILED, r_SCENARIOS_PASSED=0, r_SCENARIOS_BLOCKED=1, r_EVIDENCE=[dict(BLOCKED_EV)])), (1, ["STATUS"]))
check("BLOCKED with no blocked scenario, grant or env failure is rejected",
      fields(edit(passing(), **BLOCKED)), (1, ["STATUS"]))
check("BLOCKED because the environment never became ready is valid",
      fields(edit(passing(), **BLOCKED, r_ENV_READY=False, r_SCENARIOS_PASSED=0, r_SCENARIOS_BLOCKED=1, r_EVIDENCE=[dict(BLOCKED_EV)])), OK)
check("a failed scenario with no blocked one and STATUS BLOCKED is rejected",
      fields(edit(with_defect(), **BLOCKED)), (1, ["STATUS"]))

print("[teardown: leaked and not_run force FAIL]")
check("a leaked teardown on FAIL is valid, and names what leaked",
      fields(edit(passing(), **FAILED, r_TEARDOWN_STATUS="leaked", r_LEAKED_RESOURCES=["container qa-db-1 still running"])), OK)
check("a leaked teardown on BLOCKED is rejected (a leak forces FAIL, even beside a blocked scenario)",
      fields(edit(passing(), **BLOCKED, r_ENV_READY=False, r_TEARDOWN_STATUS="leaked", r_LEAKED_RESOURCES=["x"], r_SCENARIOS_PASSED=0,
                  r_SCENARIOS_BLOCKED=1, r_EVIDENCE=[dict(BLOCKED_EV)])), (1, ["TEARDOWN_STATUS"]))
check("a leaked teardown that names no resource is rejected",
      fields(edit(passing(), **FAILED, r_TEARDOWN_STATUS="leaked", r_LEAKED_RESOURCES=[])), (1, ["LEAKED_RESOURCES"]))
check("a not_run teardown on PASS is rejected", fields(edit(passing(), r_TEARDOWN_STATUS="not_run")), (1, ["TEARDOWN_STATUS"]))
check("a not_run teardown on FAIL with a reason is valid",
      fields(edit(passing(), **FAILED, r_TEARDOWN_STATUS="not_run", r_TEARDOWN_EVIDENCE="the harness crashed before teardown")), OK)
check("a not_run teardown with no reason is rejected",
      fields(edit(passing(), **FAILED, r_TEARDOWN_STATUS="not_run", r_TEARDOWN_EVIDENCE="")), (1, ["TEARDOWN_EVIDENCE"]))
check("a clean teardown that lists leaked resources is rejected", fields(edit(passing(), r_LEAKED_RESOURCES=["container x"])), (1, ["LEAKED_RESOURCES"]))

print("[touching tests or product code forces FAIL]")
for flag in ("TEST_CODE_TOUCHED", "PRODUCT_CODE_TOUCHED"):
    check(f"PASS with {flag} true is rejected", fields(edit(passing(), **{f"r_{flag}": True})), (1, [flag]))
    check(f"FAIL with {flag} true is valid", fields(edit(passing(), **FAILED, **{f"r_{flag}": True})), OK)
    check(f"BLOCKED with {flag} true is rejected",
          fields(edit(passing(), **BLOCKED, r_ENV_READY=False, r_SCENARIOS_PASSED=0, r_SCENARIOS_BLOCKED=1, r_EVIDENCE=[dict(BLOCKED_EV)],
                      **{f"r_{flag}": True})), (1, [flag]))
    check(f"a non-boolean {flag} is rejected", fields(edit(passing(), **{f"r_{flag}": "false"})), (1, [flag]))

print("[stubbed scenarios are never PASS]")
check("a PASS scenario whose verdict rested on a stub is rejected",
      fields(edit(passing(), r_EVIDENCE=[dict(EV, stub_reach=["payments service stubbed from the repo's own belief"])])), (1, ["EVIDENCE"]))
check("a stubbed scenario recorded BLOCKED as unproven by stub is valid",
      fields(edit(passing(), **BLOCKED, r_SCENARIOS_PASSED=0, r_SCENARIOS_BLOCKED=1,
                  r_EVIDENCE=[dict(BLOCKED_EV, actual="unproven by stub: payments", stub_reach=["payments"])],
                  r_COVERAGE_GAPS=["S-001 unproven by stub: payments"])), OK)

print("[failure classes]")
check("a failing scenario with no class is rejected",
      fields(edit(with_defect(), r_EVIDENCE=[dict(DEFECT_EV, failure_class=None)])), (1, ["BUG_CANDIDATES", "EVIDENCE", "FAILURE_CLASS_COUNTS"]))
check("a failing scenario with an unknown class is rejected",
      fields(edit(with_defect(), r_EVIDENCE=[dict(DEFECT_EV, failure_class="flaky")])), (1, ["BUG_CANDIDATES", "EVIDENCE", "FAILURE_CLASS_COUNTS"]))
check("FAILURE_CLASS_COUNTS that disagree with the evidence are rejected",
      fields(edit(with_defect(), r_FAILURE_CLASS_COUNTS={"missing_input": 0, "wrong_guess": 0, "defect": 0, "unconfirmed": 0})),
      (1, ["FAILURE_CLASS_COUNTS"]))
check("a missing-input failure with no bug candidate is valid",
      fields(edit(passing(), **FAILED, r_SCENARIOS_PASSED=0, r_SCENARIOS_FAILED=1, r_EVIDENCE=[dict(EV, status="FAIL", failure_class="missing-input")],
                  r_FAILURE_CLASS_COUNTS={"missing_input": 1, "wrong_guess": 0, "defect": 0, "unconfirmed": 0})), OK)

print("[bug candidates are defect only]")
check("a candidate with failure_class defect on a defect scenario is valid", fields(with_defect()), OK)
for cls in ("missing-input", "wrong-guess"):
    check(f"a candidate with failure_class {cls} is rejected", fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND, failure_class=cls)])), (1, ["BUG_CANDIDATES"]))
check("a candidate with no failure_class is rejected",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[{k: v for k, v in CAND.items() if k != "failure_class"}])), (1, ["BUG_CANDIDATES"]))
mi = edit(passing(), **FAILED, r_SCENARIOS_PASSED=0, r_SCENARIOS_FAILED=1, r_EVIDENCE=[dict(EV, scenario="S-002 empty cart", status="FAIL", failure_class="missing-input")],
          r_FAILURE_CLASS_COUNTS={"missing_input": 1, "wrong_guess": 0, "defect": 0, "unconfirmed": 0}, r_BUG_CANDIDATES=[dict(CAND)])
check("a defect candidate raised for a scenario that failed as missing-input is rejected", fields(mi), (1, ["BUG_CANDIDATES"]))
check("a candidate naming no failing scenario is rejected",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND, scenario="S-099 never ran")])), (1, ["BUG_CANDIDATES"]))
for missing in ("repro", "repro_command", "env_setup_command", "evidence"):
    check(f"a candidate without {missing} is rejected",
          fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND, **{missing: ""})])), (1, ["BUG_CANDIDATES"]))
check("a candidate without measured_on is rejected",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[{k: v for k, v in CAND.items() if k != "measured_on"}])), (1, ["BUG_CANDIDATES"]))
stale = dict(CAND, measured_on=[{"repo": "api", "branch": "main", "sha": "abc1234", "commits_behind": 4}])
check("a candidate on a stale baseline above unconfirmed is rejected", fields(edit(with_defect(), r_BUG_CANDIDATES=[stale])), (1, ["BUG_CANDIDATES"]))
check("a candidate on a stale baseline capped at unconfirmed is valid when the counts say so",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(stale, severity="unconfirmed")],
                  r_FAILURE_CLASS_COUNTS={"missing_input": 0, "wrong_guess": 0, "defect": 1, "unconfirmed": 1})), OK)
check("a candidate whose sweep stopped before every member is rejected",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND, siblings_swept=dict(SIBLINGS, members=["POST /orders", "PUT /orders"]))])), (1, ["BUG_CANDIDATES"]))
check("a suspected_service without its suspicion_basis is rejected",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND, suspected_service="cart-service")])), (1, ["BUG_CANDIDATES"]))
check("a suspected_service with its suspicion_basis is valid",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND, suspected_service="cart-service", suspicion_basis="the 500 body names a cart lookup")])), OK)
check("CRITICAL_ISSUES must equal the critical candidates",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND, severity="critical")])), (1, ["CRITICAL_ISSUES"]))

print("[gate pairing]")
check("a gate with a grant on BLOCKED is valid",
      fields(edit(passing(), **dict(BLOCKED, v_NEXT_ACTION="gate"), v_GRANT_NEEDED=["service_start"], r_SCENARIOS_PASSED=0, r_SCENARIOS_BLOCKED=1,
                  r_EVIDENCE=[dict(BLOCKED_EV)])), OK)
check("a gate with no grant is rejected", fields(edit(passing(), **dict(BLOCKED, v_NEXT_ACTION="gate"), r_ENV_READY=False, r_SCENARIOS_PASSED=0,
                                                       r_SCENARIOS_BLOCKED=1, r_EVIDENCE=[dict(BLOCKED_EV)])), (1, ["NEXT_ACTION"]))
check("a grant named on a PASS is rejected", fields(edit(passing(), v_GRANT_NEEDED=["db_access"])), (1, ["GRANT_NEEDED"]))
check("BLOCKED on a grant without NEXT_ACTION gate is rejected",
      fields(edit(passing(), **BLOCKED, v_GRANT_NEEDED=["db_access"], r_SCENARIOS_PASSED=0, r_SCENARIOS_BLOCKED=1, r_EVIDENCE=[dict(BLOCKED_EV)])), (1, ["NEXT_ACTION"]))

print("[the report is this workflow's own, filled, and agrees with the contract]")
seeded = open(TEMPLATE, encoding="utf-8").read()
check("a report that is still the seeded template is rejected", fields(passing(), report=seeded), (1, ["REPORT_FILE"]))
check("a filled report with one placeholder left over is rejected",
      fields(passing(), report=render_report(passing(), extra="Run: {iso_ts}\n")), (1, ["REPORT_FILE"]))
check("a report quoting a route path with braces (not a template token) is valid", fields(passing()), OK)
check("a report naming another workflow's file while the uuid is known is rejected",
      fields(edit(passing(), r_REPORT_FILE=".craftflow/qa/wf-qa-other/report.md")), (1, ["REPORT_FILE"]))
check("a report whose verdict line disagrees with STATUS is rejected", fields(passing(), report=render_report(passing(), verdict="FAIL")), (1, ["REPORT_FILE"]))
check("a report whose failure-class table disagrees with FAILURE_CLASS_COUNTS is rejected",
      fields(with_defect(), report=render_report(with_defect(), counts={"missing_input": 0, "wrong_guess": 0, "defect": 0, "unconfirmed": 0})),
      (1, ["REPORT_FILE"]))
check("a report with an empty failure-class count cell is rejected",
      fields(passing(), report=render_report(passing()).replace("| defect | 0 |", "| defect | |")), (1, ["REPORT_FILE"]))
check("a report with no failure-class row for a count is rejected",
      fields(passing(), report=render_report(passing()).replace("| unconfirmed | 0 |\n", "")), (1, ["REPORT_FILE"]))
check("a FAIL with a seeded-template report is rejected too (the report is the record on every status)",
      fields(with_defect(), report=seeded), (1, ["REPORT_FILE"]))
check("without --workflow-uuid any well-formed wf path is still accepted", fields(passing(), uuid=None), OK)

print("[M2 the PASS covers every scenario of the plan]")
with open(PLAN, "w", encoding="utf-8") as handle:
    handle.write("# Test Plan\n\n## 4. Scenarios\n\n### S-001 create order\n\ntext\n\n### S-002 empty cart\n\ntext\n")
check("a PASS that ran 1 of 2 planned scenarios is rejected", fields(passing(), phase="qa-execute"), (1, ["SCENARIOS_TOTAL"]))
check("the same PASS on the re-run phase is not measured against the plan", fields(passing(), phase="re-qa-execute"), OK)
check("no --phase means the plan is not consulted", fields(passing()), OK)
two = edit(passing(), r_SCENARIOS_TOTAL=2, r_SCENARIOS_PASSED=2, r_EVIDENCE=[dict(EV), dict(EV, scenario="S-002 empty cart")])
check("a PASS that ran both planned scenarios is valid", fields(two, phase="qa-execute"), OK)
check("a FAIL is not held to the plan count", fields(with_defect(), phase="qa-execute"), OK)
os.remove(PLAN)
check("a PASS under --phase whose test-plan.md is missing is rejected", fields(passing(), phase="qa-execute"), (1, ["SCENARIOS_TOTAL"]))

print("[H3 every defect failure has a candidate or a named gap]")
check("a defect FAIL with no candidate and no gap is rejected", fields(edit(with_defect(), r_BUG_CANDIDATES=[])), (1, ["BUG_CANDIDATES"]))
check("a defect FAIL with no candidate but a COVERAGE_GAPS entry naming it is valid",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[], r_COVERAGE_GAPS=["S-002 empty cart: repro not minimised"])), OK)
check("a COVERAGE_GAPS entry naming another scenario does not excuse it",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[], r_COVERAGE_GAPS=["S-009 something else"])), (1, ["BUG_CANDIDATES"]))

print("[H4 scenario names are strings and candidates are unique]")
for bogus in (["S-001"], {"a": 1}, 7, "", None):
    check(f"an evidence scenario of {bogus!r} is rejected without raising", fields(edit(passing(), r_EVIDENCE=[dict(EV, scenario=bogus)])), (1, ["EVIDENCE"]))
    check(f"a candidate scenario of {bogus!r} is rejected without raising",
          fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND, scenario=bogus)]))[0], 1)
check("two candidates for one scenario are rejected",
      fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND), dict(CAND, title="same again")])), (1, ["BUG_CANDIDATES"]))
check("a severity outside the vocabulary is rejected", fields(edit(with_defect(), r_BUG_CANDIDATES=[dict(CAND, severity="banana")])), (1, ["BUG_CANDIDATES"]))
check("the library never raises on list-valued scenario names",
      isinstance(qa_executor_violations(edit(with_defect(), r_EVIDENCE=[dict(DEFECT_EV, scenario=["x"])], r_BUG_CANDIDATES=[dict(CAND, scenario={"k": 1})]), None), list), True)

print("[standards 2: a blocker justifies BLOCKED beside a failed scenario]")
check("BLOCKED on a grant with a failed scenario and none blocked is valid",
      fields(edit(with_defect(), **dict(BLOCKED, v_NEXT_ACTION="gate"), v_GRANT_NEEDED=["service_start"]), report=None), OK)
check("BLOCKED on ENV_READY false with a failed scenario and none blocked is valid",
      fields(edit(with_defect(), **BLOCKED, r_ENV_READY=False)), OK)

print("[M1 a PASS is clean all the way down]")
check("PASS with SKIPPED_ITEMS is rejected", fields(edit(passing(), r_SKIPPED_ITEMS=["S-002..S-020 skipped"])), (1, ["SKIPPED_ITEMS"]))
check("PASS with BLOCKED_ITEMS is rejected", fields(edit(passing(), r_BLOCKED_ITEMS=["x"])), (1, ["BLOCKED_ITEMS"]))
check("PASS with NEXT_ACTION abort is rejected", fields(edit(passing(), v_NEXT_ACTION="abort")), (1, ["NEXT_ACTION"]))
check("PASS with SCENARIOS_FLAKY that disagrees with the evidence is rejected", fields(edit(passing(), r_SCENARIOS_FLAKY=3)), (1, ["SCENARIOS_FLAKY"]))
check("a flaky evidence entry with SCENARIOS_FLAKY 1 is valid", fields(edit(passing(), r_SCENARIOS_FLAKY=1, r_EVIDENCE=[dict(EV, flaky=True)])), OK)
check("PASS with ENV_MODE manual_instructions is rejected", fields(edit(passing(), r_ENV_MODE="manual_instructions")), (1, ["ENV_MODE"]))
check("PASS with a HARNESS_ISSUES entry is rejected", fields(edit(passing(), r_HARNESS_ISSUES=["assertion is vacuous"])), (1, ["HARNESS_ISSUES"]))

print("[M3 a PASS entry proves its observation points]")
check("PASS evidence with no observation_points is rejected", fields(edit(passing(), r_EVIDENCE=[{k: v for k, v in EV.items() if k != "observation_points"}])), (1, ["EVIDENCE"]))
check("PASS evidence with an empty observation_points list is rejected", fields(edit(passing(), r_EVIDENCE=[dict(EV, observation_points=[])])), (1, ["EVIDENCE"]))
check("a lowercase not_checked point is still NOT_CHECKED and rejected",
      fields(edit(passing(), r_EVIDENCE=[dict(EV, observation_points=[dict(OBS, result="not_checked")])])), (1, ["EVIDENCE"]))
check("a padded ` pass ` point result normalises to PASS and is valid",
      fields(edit(passing(), r_EVIDENCE=[dict(EV, observation_points=[dict(OBS, result=" pass ")])])), OK)
check("a point result outside PASS|FAIL|NOT_CHECKED is rejected",
      fields(edit(passing(), r_EVIDENCE=[dict(EV, observation_points=[dict(OBS, result="MAYBE")])])), (1, ["EVIDENCE"]))
check("a FAIL point inside a PASS scenario is rejected",
      fields(edit(passing(), r_EVIDENCE=[dict(EV, observation_points=[dict(OBS, result="FAIL")])])), (1, ["EVIDENCE"]))
check("a stub_reach holding only null still blocks PASS (any non-empty list)",
      fields(edit(passing(), r_EVIDENCE=[dict(EV, stub_reach=[None])])), (1, ["EVIDENCE"]))

print("[fail closed]")
code, result = run("not yaml at all")
check("an unparseable body is invalid, not a crash", (code, (result or {}).get("valid")), (1, False))
check("the library function never raises on a malformed body", qa_executor_violations({"verdict": "x", "rationale": []}, None), [])
code, result = run(yaml(passing()), project=os.path.join(ROOT, "no-such-dir"))
check("a PASS validated against a project that lacks the report is rejected", (code, (result or {}).get("valid")), (1, False))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
