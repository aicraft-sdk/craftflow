#!/usr/bin/env python3
"""
Fixture tests for the qa-harness-builder contract: the field schema plus the cross-field rules of
craftflow_contract_validate_qa_harness.py, all run through the pilot CLI
(`craftflow_contract_validate_pilot.py --agent qa-harness-builder`). Each rule has at least one valid and one invalid case.

Run from the plugin root:
    python3 tests/fixtures/test_contract_validate_qa_harness.py
"""
import copy
import importlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../scripts"))
qa_harness_violations = importlib.import_module("craftflow_contract_validate_qa_harness").qa_harness_violations
SCRIPT_PATH = os.path.join(HERE, "../../scripts/craftflow_contract_validate_pilot.py")

PASS = 0
FAIL = 0

NOTES = {"learnings": [], "patterns": [], "verification": [], "deferred": []}
COMMON_V = {"MODE": "preflight", "STATUS": "PASS", "CONFIDENCE": 90, "PHASE_STATUS": "completed", "PHASE_EXIT_READY": True,
            "PROOF_STATUS": "passed", "CRITICAL_ISSUES": 0, "BLOCKING": False, "NEXT_ACTION": "complete", "GRANT_NEEDED": [],
            "REMEDIATION_NEEDED": False}
COMMON_R = {"SUMMARY": "built", "ARTIFACTS_CREATED": [], "HARNESS_MANIFEST": None, "ENV_MODE": "local", "SERVICES_PROVISIONED": [],
            "PRODUCT_CODE_TOUCHED": False, "TESTABILITY_BLOCKERS": [], "ASSUMPTIONS": [], "BLOCKED_ITEMS": [], "SKIPPED_ITEMS": [],
            "SCOPE_INCREASES": [], "REMEDIATION_REASON": None, "MEMORY_NOTES": NOTES}
REPO = {"repo": "api", "path": "/w/api", "branch": "main", "head_sha": "abc1234", "default_branch": "origin/main", "commits_behind": 0, "dirty": False}
CHECK = {"tier": "T1", "command": "command -v node", "expected": "a path", "actual": "/usr/bin/node", "result": "pass"}
OPTIONS = ["measure as checked out", "measure against the branch as checked out", "pull forward to the default branch"]
GATE = {"repo": "api", "commits_behind": 3, "dirty": False, "failure_class": "wrong-guess", "options": OPTIONS}
MUT = {"targets": "assert total == 42", "applied_evidence": "sed -i ... && pytest -> 1 failed", "outcome": "assertion_falsified",
       "failing_assertion": "test_total"}
CAND = {"title": "500 on empty cart", "severity": "high", "measured_on": [{"repo": "api", "branch": "main", "sha": "abc1234", "commits_behind": 0}],
        "scenario": "T1 check", "surface_tier": "integration", "expected": "200", "actual": "500", "repro": "post empty cart",
        "repro_command": "curl -X POST /cart"}


def preflight():
    v, r = dict(COMMON_V), dict(COMMON_R)
    r.update({"COST_TIER_REACHED": "T2", "CHECKS": [dict(CHECK)], "HUMAN_PREREQUISITES": [], "ENV_PLAN_CORRECTIONS": [],
              "REPO_CURRENCY": [dict(REPO)], "CURRENCY_GATE": [], "SETUP_RECORD": ".craftflow/qa/env/k/setup.md",
              "SETUP_RECORD_STALE": False, "BUG_CANDIDATES": []})
    return {"verdict": v, "rationale": r}


def harness():
    v, r = dict(COMMON_V, MODE="harness", NEXT_ACTION="review"), dict(COMMON_R)
    r.update({"ARTIFACTS_CREATED": ["tests/e2e/a.spec.ts"], "HARNESS_MANIFEST": "tests/e2e/manifest.json", "SCENARIOS_IMPLEMENTED": 4,
              "SCENARIOS_PLANNED": 4, "SCENARIOS_UNIMPLEMENTED": [], "TIER_COVERAGE": {"integration": 2, "e2e_backend": 2, "ui": 0},
              "MUTATION_CHECKS": [dict(MUT)], "LIVENESS_PROBES": [], "READINESS_GATES": [], "RERUN_CLEAN": True, "TEARDOWN_VERIFIED": True})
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


def run(body):
    p = subprocess.run([sys.executable, SCRIPT_PATH, "--agent", "qa-harness-builder", "--stdin"],
                       input=body, capture_output=True, text=True)
    try:
        result = json.loads(p.stdout)
    except ValueError:
        return p.returncode, None
    return p.returncode, result


def fields(contract):
    code, result = run(yaml(contract))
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
BLOCKED_GATE = dict(v_STATUS="BLOCKED", v_BLOCKING=True, v_NEXT_ACTION="gate", v_PHASE_STATUS="blocked", v_PHASE_EXIT_READY=False,
                    v_PROOF_STATUS="human_needed")

print("[valid contracts]")
check("a clean preflight PASS is valid", fields(preflight()), OK)
check("a clean harness PASS is valid", fields(harness()), OK)
check("a preflight BLOCKED on a human prerequisite is valid",
      fields(edit(preflight(), **BLOCKED_GATE, r_HUMAN_PREREQUISITES=[{"item": "API key", "why": "login", "acquisition": "vault read x", "blocks": "e2e"}])), OK)
check("a preflight BLOCKED on a currency gate is valid",
      fields(edit(preflight(), **BLOCKED_GATE, r_CURRENCY_GATE=[GATE], r_REPO_CURRENCY=[dict(REPO, commits_behind=3)])), OK)

print("[field schema]")
code, fs = fields(edit(preflight(), v_STATUS="MAYBE"))
check("an unknown STATUS is rejected", (code, "STATUS" in fs), (1, True))
code, fs = fields(edit(preflight(), v_MODE="build"))
check("an unknown MODE is rejected", (code, "MODE" in fs), (1, True))
bad = preflight()
del bad["rationale"]["PRODUCT_CODE_TOUCHED"]
code, fs = fields(bad)
check("a missing PRODUCT_CODE_TOUCHED is rejected", (code, "PRODUCT_CODE_TOUCHED" in fs), (1, True))

print("[both modes: PRODUCT_CODE_TOUCHED forces FAIL]")
check("preflight PASS with product code touched is rejected", fields(edit(preflight(), r_PRODUCT_CODE_TOUCHED=True)), (1, ["PRODUCT_CODE_TOUCHED"]))
check("harness PASS with product code touched is rejected", fields(edit(harness(), r_PRODUCT_CODE_TOUCHED=True)), (1, ["PRODUCT_CODE_TOUCHED"]))
check("harness FAIL with product code touched is valid",
      fields(edit(harness(), r_PRODUCT_CODE_TOUCHED=True, v_STATUS="FAIL", v_BLOCKING=True, v_NEXT_ACTION="remediation", v_PHASE_STATUS="partial",
                  v_PHASE_EXIT_READY=False, v_PROOF_STATUS="gaps_found")), OK)

print("[both modes: gate pairing]")
check("gate with no grant, prerequisite or currency entry is rejected",
      fields(edit(preflight(), **BLOCKED_GATE)), (1, ["NEXT_ACTION"]))
check("gate with a grant is valid", fields(edit(harness(), **BLOCKED_GATE, v_GRANT_NEEDED=["package_install"])), OK)
check("a grant named on a PASS is rejected", fields(edit(harness(), v_GRANT_NEEDED=["db_access"])), (1, ["GRANT_NEEDED"]))
check("a blank grant name does not open a gate",
      fields(edit(harness(), **BLOCKED_GATE, v_GRANT_NEEDED=[""])), (1, ["NEXT_ACTION"]))
check("BLOCKED on a grant without NEXT_ACTION gate is rejected",
      fields(edit(harness(), **dict(BLOCKED_GATE, v_NEXT_ACTION="abort"), v_GRANT_NEEDED=["db_access"])), (1, ["NEXT_ACTION"]))
check("gate on a PASS is rejected even when a prerequisite is listed",
      fields(edit(preflight(), v_NEXT_ACTION="gate", r_HUMAN_PREREQUISITES=[{"item": "k", "why": "w", "acquisition": "a", "blocks": "b"}])),
      (1, ["HUMAN_PREREQUISITES", "NEXT_ACTION"]))
check("BLOCKED with BLOCKING false is rejected",
      fields(edit(harness(), **dict(BLOCKED_GATE, v_BLOCKING=False), v_GRANT_NEEDED=["db_access"])), (1, ["BLOCKING"]))
check("PASS with BLOCKING true is rejected", fields(edit(harness(), v_BLOCKING=True)), (1, ["BLOCKING"]))

print("[both modes: every failing check carries a class]")
failing = dict(CHECK, result="fail", actual="missing")
fail_v = dict(v_STATUS="FAIL", v_BLOCKING=True, v_NEXT_ACTION="remediation", v_PHASE_STATUS="partial", v_PHASE_EXIT_READY=False,
              v_PROOF_STATUS="gaps_found")
check("a failing check with a class is valid",
      fields(edit(preflight(), **fail_v, r_CHECKS=[dict(failing, classification="defect")])), OK)
check("a failing check without a class is rejected",
      fields(edit(preflight(), **fail_v, r_CHECKS=[failing])), (1, ["CHECKS"]))
check("a failing check with an unknown class is rejected",
      fields(edit(preflight(), **fail_v, r_CHECKS=[dict(failing, classification="flaky")])), (1, ["CHECKS"]))
check("a failing check without a class is rejected in harness mode too",
      fields(edit(harness(), **fail_v, r_CHECKS=[failing])), (1, ["CHECKS"]))

check("a check with an unknown result is rejected", fields(edit(preflight(), **fail_v, r_CHECKS=[dict(CHECK, result="maybe", classification="defect")])), (1, ["CHECKS"]))

print("[both modes: bug candidates carry the measured baseline]")
check("a candidate on a current baseline may be high severity",
      fields(edit(preflight(), r_BUG_CANDIDATES=[CAND])), OK)
check("a candidate without measured_on is rejected",
      fields(edit(preflight(), r_BUG_CANDIDATES=[{k: v for k, v in CAND.items() if k != "measured_on"}])), (1, ["BUG_CANDIDATES"]))
behind = dict(CAND, measured_on=[{"repo": "api", "branch": "main", "sha": "abc1234", "commits_behind": 2}])
check("a candidate on a stale baseline above unconfirmed is rejected",
      fields(edit(preflight(), r_BUG_CANDIDATES=[behind])), (1, ["BUG_CANDIDATES"]))
check("a candidate on a stale baseline capped at unconfirmed is valid",
      fields(edit(preflight(), r_BUG_CANDIDATES=[dict(behind, severity="unconfirmed")])), OK)

no_tier = preflight()
del no_tier["rationale"]["COST_TIER_REACHED"]
check("a preflight without COST_TIER_REACHED is rejected", fields(no_tier), (1, ["COST_TIER_REACHED"]))

print("[preflight: never boots]")
check("SERVICES_PROVISIONED on a preflight PASS is rejected", fields(edit(preflight(), r_SERVICES_PROVISIONED=["db"])), (1, ["SERVICES_PROVISIONED"]))
check("SERVICES_PROVISIONED on a preflight FAIL is valid",
      fields(edit(preflight(), **fail_v, r_SERVICES_PROVISIONED=["db"])), OK)
check("a harness build may provision services", fields(edit(harness(), r_SERVICES_PROVISIONED=["db"])), OK)

print("[preflight: prerequisites and currency force BLOCKED with a gate]")
need = [{"item": "API key", "why": "login", "acquisition": "vault read x", "blocks": "e2e"}]
check("prerequisites on a PASS are rejected", fields(edit(preflight(), r_HUMAN_PREREQUISITES=need)), (1, ["HUMAN_PREREQUISITES"]))
check("prerequisites on a FAIL are rejected", fields(edit(preflight(), **fail_v, r_HUMAN_PREREQUISITES=need)), (1, ["HUMAN_PREREQUISITES"]))
check("prerequisites on BLOCKED without a gate are rejected",
      fields(edit(preflight(), **dict(BLOCKED_GATE, v_NEXT_ACTION="abort"), r_HUMAN_PREREQUISITES=need)), (1, ["HUMAN_PREREQUISITES"]))
stale = dict(r_CURRENCY_GATE=[GATE], r_REPO_CURRENCY=[dict(REPO, commits_behind=3)])
check("a currency gate on a PASS is rejected", fields(edit(preflight(), **stale)), (1, ["CURRENCY_GATE"]))
check("a currency gate on a FAIL is rejected", fields(edit(preflight(), **fail_v, **stale)), (1, ["CURRENCY_GATE"]))
check("a prerequisite without an acquisition recipe is rejected",
      fields(edit(preflight(), **BLOCKED_GATE, r_HUMAN_PREREQUISITES=[dict(need[0], acquisition="")])), (1, ["HUMAN_PREREQUISITES"]))
check("a prerequisite with no acquisition key is rejected",
      fields(edit(preflight(), **BLOCKED_GATE, r_HUMAN_PREREQUISITES=[{"item": "API key", "why": "login", "blocks": "e2e"}])), (1, ["HUMAN_PREREQUISITES"]))
check("blocked items on a PASS are rejected", fields(edit(preflight(), r_BLOCKED_ITEMS=["no docker"])), (1, ["BLOCKED_ITEMS"]))
check("blocked items on BLOCKED are valid",
      fields(edit(preflight(), **dict(BLOCKED_GATE, v_NEXT_ACTION="abort"), r_BLOCKED_ITEMS=["denied grant: db_access"])), OK)
check("a preflight PASS needs every check to pass",
      fields(edit(preflight(), r_CHECKS=[dict(failing, classification="defect")])), (1, ["CHECKS"]))

print("[preflight: currency gate entries and derivation]")
behind_repo = dict(r_REPO_CURRENCY=[dict(REPO, commits_behind=3)])
check("a gate entry without commits_behind is rejected",
      fields(edit(preflight(), **BLOCKED_GATE, **behind_repo, r_CURRENCY_GATE=[{k: v for k, v in GATE.items() if k != "commits_behind"}])), (1, ["CURRENCY_GATE"]))
check("a gate entry with only two options is rejected",
      fields(edit(preflight(), **BLOCKED_GATE, **behind_repo, r_CURRENCY_GATE=[dict(GATE, options=OPTIONS[:2])])), (1, ["CURRENCY_GATE"]))
check("a gate entry with a blank option is rejected",
      fields(edit(preflight(), **BLOCKED_GATE, **behind_repo, r_CURRENCY_GATE=[dict(GATE, options=OPTIONS[:2] + [""])])), (1, ["CURRENCY_GATE"]))
check("a repo behind its default branch with no gate entry is rejected",
      fields(edit(preflight(), **behind_repo)), (1, ["CURRENCY_GATE"]))
check("a gate entry for a repo that is not behind is rejected",
      fields(edit(preflight(), **BLOCKED_GATE, r_CURRENCY_GATE=[GATE])), (1, ["CURRENCY_GATE"]))
check("an unmeasured repo (commits_behind null) with its reason needs no gate entry",
      fields(edit(preflight(), r_REPO_CURRENCY=[dict(REPO, default_branch=None, commits_behind=None, reason="detached HEAD")])), OK)
no_repo = preflight()
del no_repo["rationale"]["REPO_CURRENCY"]
check("a preflight without REPO_CURRENCY is rejected", fields(no_repo), (1, ["REPO_CURRENCY"]))

print("[harness: mutation floor and survivors]")
check("a survived mutation on a PASS is rejected",
      fields(edit(harness(), r_MUTATION_CHECKS=[dict(MUT), dict(MUT, outcome="survived")])), (1, ["MUTATION_CHECKS"]))
check("a survived mutation on a FAIL is valid",
      fields(edit(harness(), **fail_v, r_MUTATION_CHECKS=[dict(MUT), dict(MUT, outcome="survived")])), OK)
check("an empty MUTATION_CHECKS on a PASS is rejected", fields(edit(harness(), r_MUTATION_CHECKS=[])), (1, ["MUTATION_CHECKS"]))
blocked_mut = dict(MUT, outcome="blocked", blocked_reason="no seam")
check("only blocked mutations on a PASS is rejected", fields(edit(harness(), r_MUTATION_CHECKS=[blocked_mut])), (1, ["MUTATION_CHECKS"]))
check("a blocked mutation beside a falsified one is valid", fields(edit(harness(), r_MUTATION_CHECKS=[dict(MUT), blocked_mut])), OK)
check("a blocked mutation without blocked_reason is rejected",
      fields(edit(harness(), r_MUTATION_CHECKS=[dict(MUT), dict(blocked_mut, blocked_reason="")])), (1, ["MUTATION_CHECKS"]))
check("a not_applied mutation is rejected", fields(edit(harness(), r_MUTATION_CHECKS=[dict(MUT), dict(MUT, outcome="not_applied")])), (1, ["MUTATION_CHECKS"]))
check("a falsified mutation without failing_assertion does not meet the floor",
      fields(edit(harness(), r_MUTATION_CHECKS=[dict(MUT, failing_assertion="")])), (1, ["MUTATION_CHECKS"]))
check("a mutation without applied_evidence is rejected",
      fields(edit(harness(), r_MUTATION_CHECKS=[dict(MUT, applied_evidence="")])), (1, ["MUTATION_CHECKS"]))

print("[harness: what a PASS needs]")
check("PASS with PHASE_STATUS partial is rejected", fields(edit(harness(), v_PHASE_STATUS="partial")), (1, ["PHASE_STATUS"]))
check("PASS with PHASE_EXIT_READY false is rejected", fields(edit(harness(), v_PHASE_EXIT_READY=False)), (1, ["PHASE_EXIT_READY"]))
check("PASS with fewer scenarios implemented than planned is rejected",
      fields(edit(harness(), r_SCENARIOS_IMPLEMENTED=3)), (1, ["SCENARIOS_IMPLEMENTED"]))
check("PASS with a listed gap for the missing scenario is valid",
      fields(edit(harness(), r_SCENARIOS_IMPLEMENTED=3, r_SCENARIOS_UNIMPLEMENTED=[{"scenario": "S4", "reason": "needs a seam"}])), OK)
check("PASS with RERUN_CLEAN false is rejected", fields(edit(harness(), r_RERUN_CLEAN=False)), (1, ["RERUN_CLEAN"]))
check("PASS with TEARDOWN_VERIFIED false is rejected", fields(edit(harness(), r_TEARDOWN_VERIFIED=False)), (1, ["TEARDOWN_VERIFIED"]))
check("PASS with no artifacts is rejected", fields(edit(harness(), r_ARTIFACTS_CREATED=[])), (1, ["ARTIFACTS_CREATED"]))
check("PASS with a null manifest is rejected", fields(edit(harness(), r_HARNESS_MANIFEST=None)), (1, ["HARNESS_MANIFEST"]))
check("PASS with blocked items is rejected", fields(edit(harness(), r_BLOCKED_ITEMS=["no seam"])), (1, ["BLOCKED_ITEMS"]))
check("a FAIL harness is not held to the PASS requirements",
      fields(edit(harness(), **fail_v, r_RERUN_CLEAN=False, r_MUTATION_CHECKS=[])), OK)
no_mut = harness()
del no_mut["rationale"]["MUTATION_CHECKS"]
check("a harness contract without MUTATION_CHECKS is rejected", fields(no_mut), (1, ["MUTATION_CHECKS"]))
no_rerun = edit(harness(), **fail_v)
del no_rerun["rationale"]["RERUN_CLEAN"]
check("a FAIL harness contract without RERUN_CLEAN is still rejected", fields(no_rerun), (1, ["RERUN_CLEAN"]))

print("[both modes: a PASS is clean on every proof field]")
check("harness PASS with PROOF_STATUS gaps_found is rejected", fields(edit(harness(), v_PROOF_STATUS="gaps_found")), (1, ["PROOF_STATUS"]))
check("preflight PASS with PROOF_STATUS human_needed is rejected", fields(edit(preflight(), v_PROOF_STATUS="human_needed")), (1, ["PROOF_STATUS"]))
check("PASS with CRITICAL_ISSUES 1 is rejected", fields(edit(harness(), v_CRITICAL_ISSUES=1)), (1, ["CRITICAL_ISSUES"]))
check("PASS with REMEDIATION_NEEDED true is rejected", fields(edit(harness(), v_REMEDIATION_NEEDED=True)), (1, ["REMEDIATION_NEEDED"]))
check("PASS with a failing check is rejected in harness mode too",
      fields(edit(harness(), r_CHECKS=[dict(failing, classification="defect")])), (1, ["CHECKS"]))

print("[harness: PROOF_STATUS passed means the mutation floor is met]")
blocked_only = dict(r_MUTATION_CHECKS=[blocked_mut])
check("BLOCKED with an unmet floor claiming PROOF_STATUS passed is rejected",
      fields(edit(harness(), **dict(BLOCKED_GATE, v_PROOF_STATUS="passed"), v_GRANT_NEEDED=["db_access"], **blocked_only)), (1, ["PROOF_STATUS"]))
check("BLOCKED with an unmet floor reporting gaps_found is valid",
      fields(edit(harness(), **dict(BLOCKED_GATE, v_PROOF_STATUS="gaps_found"), v_GRANT_NEEDED=["db_access"], **blocked_only)), OK)
check("FAIL with an empty MUTATION_CHECKS claiming PROOF_STATUS passed is rejected",
      fields(edit(harness(), **dict(fail_v, v_PROOF_STATUS="passed"), r_MUTATION_CHECKS=[])), (1, ["PROOF_STATUS"]))
check("FAIL with the floor met may report PROOF_STATUS passed",
      fields(edit(harness(), **dict(fail_v, v_PROOF_STATUS="passed"), r_PRODUCT_CODE_TOUCHED=True)), OK)

print("[both modes: PRODUCT_CODE_TOUCHED is a bool, FAIL is blocking]")
for mode_name, base in (("preflight", preflight()), ("harness", harness())):
    for junk in ("yes", None, 1):
        check(f"{mode_name}: PRODUCT_CODE_TOUCHED {junk!r} is a violation of the cross-field validator itself",
              [v["field"] for v in qa_harness_violations(edit(base, r_PRODUCT_CODE_TOUCHED=junk))], ["PRODUCT_CODE_TOUCHED"])
check("FAIL with BLOCKING false is rejected", fields(edit(harness(), **dict(fail_v, v_BLOCKING=False))), (1, ["BLOCKING"]))
check("FAIL with product code touched and BLOCKING false is rejected",
      fields(edit(harness(), **dict(fail_v, v_BLOCKING=False), r_PRODUCT_CODE_TOUCHED=True)), (1, ["BLOCKING"]))

print("[preflight: a PASS measured something]")
check("a preflight PASS with an empty REPO_CURRENCY is rejected", fields(edit(preflight(), r_REPO_CURRENCY=[])), (1, ["REPO_CURRENCY"]))
check("a preflight PASS with an empty CHECKS is rejected", fields(edit(preflight(), r_CHECKS=[])), (1, ["CHECKS"]))
check("a preflight BLOCKED may carry an empty CHECKS",
      fields(edit(preflight(), **BLOCKED_GATE, r_CHECKS=[], r_HUMAN_PREREQUISITES=need)), OK)

print("[REPO_CURRENCY rows and measured_on carry typed baselines]")
for label, row in (("a blank repo", dict(REPO, repo="")), ("a negative commits_behind", dict(REPO, commits_behind=-1)),
                   ("a string commits_behind", dict(REPO, commits_behind="3")), ("a bool commits_behind", dict(REPO, commits_behind=True)),
                   ("a missing commits_behind", {k: v for k, v in REPO.items() if k != "commits_behind"}),
                   ("a null commits_behind without a reason", dict(REPO, default_branch=None, commits_behind=None)),
                   ("a null commits_behind with a blank reason", dict(REPO, default_branch=None, commits_behind=None, reason=" "))):
    check(f"a REPO_CURRENCY row with {label} is rejected", fields(edit(preflight(), r_REPO_CURRENCY=[row])), (1, ["REPO_CURRENCY"]))
check("a REPO_CURRENCY row is checked in harness mode too",
      fields(edit(harness(), r_REPO_CURRENCY=[dict(REPO, repo="")])), (1, ["REPO_CURRENCY"]))
unmeasured = dict(CAND, measured_on=[{"repo": "api", "branch": "main", "sha": "abc1234", "commits_behind": None}])
check("a candidate measured on an unmeasurable baseline (null) is capped at unconfirmed",
      fields(edit(preflight(), r_BUG_CANDIDATES=[unmeasured])), (1, ["BUG_CANDIDATES"]))
check("a candidate on an unmeasurable baseline at unconfirmed is valid",
      fields(edit(preflight(), r_BUG_CANDIDATES=[dict(unmeasured, severity="unconfirmed")])), OK)
for junk in (0.0, 1.0, False, "0"):
    check(f"PASS with CRITICAL_ISSUES {junk!r} is rejected (an integer 0 is required)",
          [v["field"] for v in qa_harness_violations(edit(harness(), v_CRITICAL_ISSUES=junk))], ["CRITICAL_ISSUES"])
for junk in ("2", True):
    check(f"a candidate whose measured_on commits_behind is {junk!r} is rejected",
          fields(edit(preflight(), r_BUG_CANDIDATES=[dict(CAND, measured_on=[{"repo": "api", "commits_behind": junk}])])), (1, ["BUG_CANDIDATES"]))

print("[fail closed]")
code, result = run("not yaml at all")
check("an unparseable body is invalid, not a crash", (code, (result or {}).get("valid")), (1, False))
code, result = run("verdict:\n  STATUS: \"PASS\"\nrationale:\n  SUMMARY: \"x\"\n")
check("a body with no MODE is invalid", (code, (result or {}).get("valid")), (1, False))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
