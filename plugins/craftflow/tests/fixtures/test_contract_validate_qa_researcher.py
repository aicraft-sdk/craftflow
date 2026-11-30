#!/usr/bin/env python3
"""
Fixture tests for the qa-researcher contract: the field schema plus the cross-field
rules of craftflow_contract_validate_qa_researcher.py, all run through the pilot CLI
(`craftflow_contract_validate_pilot.py --agent qa-researcher`).

Run from the plugin root:
    python3 tests/fixtures/test_contract_validate_qa_researcher.py
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT_PATH = os.path.join(HERE, "../../scripts/craftflow_contract_validate_pilot.py")

PASS = 0
FAIL = 0

FLOW = (
    "  USER_FLOW:\n"
    '    - step: "open the report"\n'
    '      observable: "a table"\n'
    "  SYSTEM_FLOW:\n"
    '    - boundary: "api"\n'
    '      action: "queries db"\n'
    '      produces: "rows"\n'
)
SURFACE_OK = (
    "  BEHAVIOUR_SURFACE:\n"
    '    - dimension: "auth"\n'
    '      name: "admin role"\n'
    '      where: "api/guard.py:12"\n'
    '      values: ["admin", "viewer"]\n'
    '      default: "viewer"\n'
    '      enumerated_from: "code"\n'
    "      complete: true\n"
    '      changes: "403 for viewer"\n'
)
SURFACE_INCOMPLETE = SURFACE_OK.replace("complete: true", "complete: false")


def check(name, actual, expected):
    global PASS, FAIL
    if actual == expected:
        print(f"  PASS: {name}")
        PASS += 1
    else:
        print(f"  FAIL: {name}\n    expected: {expected!r}\n    actual:   {actual!r}")
        FAIL += 1


def contract(status="PASS", blocking="false", action="complete", grants="[]", source="code:calc", coverage="full",
             reason="null", flow=FLOW, surface=SURFACE_OK, gaps="[]"):
    return (
        "verdict:\n"
        f"  STATUS: {status}\n"
        f"  BLOCKING: {blocking}\n"
        f"  NEXT_ACTION: {action}\n"
        f"  GRANT_NEEDED: {grants}\n"
        "rationale:\n"
        '  SUMMARY: "scan"\n'
        f'  SOURCE: "{source}"\n'
        f'  SOURCE_COVERAGE: "{coverage}"\n'
        f"  SOURCE_COVERAGE_REASON: {reason}\n"
        f"{flow}"
        f"{surface}"
        "  CONTRADICTIONS: []\n"
        f"  GAPS: {gaps}\n"
        "  DENIED_READ_INCIDENTS: []\n"
        "  MEMORY_NOTES:\n"
        "    learnings: []\n"
        "    patterns: []\n"
        "    verification: []\n"
        "    deferred: []\n"
    )


def run(body):
    p = subprocess.run([sys.executable, SCRIPT_PATH, "--agent", "qa-researcher", "--stdin"],
                       input=body, capture_output=True, text=True)
    try:
        result = json.loads(p.stdout)
    except ValueError:
        return p.returncode, None, p.stdout + p.stderr
    return p.returncode, result, ""


def fields(body):
    code, result, _ = run(body)
    return code, sorted(v["field"] for v in (result or {}).get("violations", []))


print("\n[valid contracts]")
check("full code coverage with flows and a surface is valid", fields(contract()), (0, []))
check("empty coverage with a reason and no flows is valid",
      fields(contract(coverage="empty", reason='"nothing on this feature"', flow="  USER_FLOW: []\n  SYSTEM_FLOW: []\n", surface="  BEHAVIOUR_SURFACE: []\n")), (0, []))
check("unavailable coverage with a reason is valid",
      fields(contract(coverage="unavailable", reason='"jira not reachable"', flow="  USER_FLOW: []\n  SYSTEM_FLOW: []\n", source="tickets", surface="  BEHAVIOUR_SURFACE: []\n")), (0, []))
check("BLOCKED with gate and a grant is valid",
      fields(contract(status="BLOCKED", blocking="true", action="gate", grants='["db_access"]', coverage="partial", reason='"needs db"')), (0, []))
check("a code source, full coverage, empty surface, GAPS reason is valid",
      fields(contract(surface="  BEHAVIOUR_SURFACE: []\n", gaps='["no auth, flag or limit found: scanned guards and env reads"]')), (0, []))

print("\n[field schema]")
code, fs = fields(contract(status="MAYBE"))
check("an unknown STATUS is rejected", (code, "STATUS" in fs), (1, True))
code, fs = fields(contract().replace("  GRANT_NEEDED: []\n", ""))
check("a missing GRANT_NEEDED is rejected", (code, "GRANT_NEEDED" in fs), (1, True))
code, fs = fields(contract(coverage="mostly"))
check("an unknown SOURCE_COVERAGE is rejected", (code, "SOURCE_COVERAGE" in fs), (1, True))

print("\n[cross-field rule 1: BLOCKED needs gate and a grant]")
check("BLOCKED without NEXT_ACTION gate is rejected",
      fields(contract(status="BLOCKED", blocking="true", action="complete", grants='["db_access"]')), (1, ["NEXT_ACTION"]))
check("BLOCKED with an empty GRANT_NEEDED is rejected",
      fields(contract(status="BLOCKED", blocking="true", action="gate", grants="[]")), (1, ["GRANT_NEEDED"]))
check("a grant named on a non-BLOCKED status is rejected",
      fields(contract(status="PASS", action="complete", grants='["db_access"]')), (1, ["GRANT_NEEDED"]))
check("gate on a non-BLOCKED status is rejected",
      fields(contract(status="PASS", action="gate")), (1, ["NEXT_ACTION"]))

print("\n[cross-field rule 2: PASS needs coverage plus flows, or empty/unavailable with a reason]")
check("PASS with full coverage and no flows is rejected",
      fields(contract(flow="  USER_FLOW: []\n  SYSTEM_FLOW: []\n")), (1, ["SOURCE_COVERAGE"]))
check("PASS with empty coverage and no reason is rejected",
      fields(contract(coverage="empty", reason="null", flow="  USER_FLOW: []\n  SYSTEM_FLOW: []\n", surface="  BEHAVIOUR_SURFACE: []\n")), (1, ["SOURCE_COVERAGE_REASON"]))
check("PASS with unavailable coverage and a blank reason is rejected",
      fields(contract(coverage="unavailable", reason='""', flow="  USER_FLOW: []\n  SYSTEM_FLOW: []\n", surface="  BEHAVIOUR_SURFACE: []\n")), (1, ["SOURCE_COVERAGE_REASON"]))
check("a FAIL status is not held to the flow rule",
      fields(contract(status="FAIL", blocking="true", flow="  USER_FLOW: []\n  SYSTEM_FLOW: []\n")), (0, []))

print("\n[cross-field rule 3: every surface entry has enumerated_from and complete]")
no_enum = SURFACE_OK.replace('      enumerated_from: "code"\n', "")
no_complete = SURFACE_OK.replace("      complete: true\n", "")
check("a surface entry without enumerated_from is rejected", fields(contract(surface=no_enum)), (1, ["BEHAVIOUR_SURFACE"]))
check("a surface entry without complete is rejected", fields(contract(surface=no_complete)), (1, ["BEHAVIOUR_SURFACE"]))
check("a non-boolean complete is rejected", fields(contract(surface=SURFACE_OK.replace("complete: true", 'complete: "no"'))), (1, ["BEHAVIOUR_SURFACE"]))
check("a second entry that lacks the fields is rejected even when the first is fine",
      fields(contract(surface=SURFACE_OK + '    - dimension: "limit"\n      name: "MAX_ROWS"\n')), (1, ["BEHAVIOUR_SURFACE"]))

print("\n[cross-field rule 4: code + full + empty surface needs a GAPS reason]")
check("code, full, empty surface, no GAPS is rejected",
      fields(contract(source="code", surface="  BEHAVIOUR_SURFACE: []\n")), (1, ["GAPS"]))
check("code:{repo}, full, empty surface, no GAPS is rejected",
      fields(contract(source="code:api", surface="  BEHAVIOUR_SURFACE: []\n")), (1, ["GAPS"]))
check("a non-code source with an empty surface needs no GAPS reason",
      fields(contract(source="tickets", surface="  BEHAVIOUR_SURFACE: []\n")), (0, []))
check("code with partial coverage and an empty surface needs no GAPS reason",
      fields(contract(source="code", coverage="partial", reason='"half the repo"', surface="  BEHAVIOUR_SURFACE: []\n")), (0, []))

print("\n[blank list entries do not count as content]")
check("a USER_FLOW of one empty mapping and no SYSTEM_FLOW does not satisfy PASS",
      fields(contract(flow="  USER_FLOW:\n    - {}\n  SYSTEM_FLOW: []\n")), (1, ["SOURCE_COVERAGE"]))
check("a SYSTEM_FLOW of one blank string does not satisfy PASS",
      fields(contract(flow='  USER_FLOW: []\n  SYSTEM_FLOW: [""]\n')), (1, ["SOURCE_COVERAGE"]))
check("GRANT_NEEDED of one blank string does not satisfy BLOCKED",
      fields(contract(status="BLOCKED", blocking="true", action="gate", grants='[""]', coverage="partial", reason='"needs db"')), (1, ["GRANT_NEEDED"]))
check("a blank string does not make a non-BLOCKED grant list non-empty",
      fields(contract(grants='[""]')), (0, []))

print("\n[BLOCKING follows STATUS]")
check("BLOCKED with BLOCKING false is rejected",
      fields(contract(status="BLOCKED", blocking="false", action="gate", grants='["db_access"]', coverage="partial", reason='"needs db"')), (1, ["BLOCKING"]))
check("PASS with BLOCKING true is rejected", fields(contract(blocking="true")), (1, ["BLOCKING"]))
check("FAIL with BLOCKING true is allowed", fields(contract(status="FAIL", blocking="true")), (0, []))

print("\n[PASS with partial coverage says what is missing]")
check("PASS with partial coverage and neither reason nor GAPS is rejected",
      fields(contract(coverage="partial", reason="null")), (1, ["SOURCE_COVERAGE_REASON"]))
check("PASS with partial coverage and a reason is valid",
      fields(contract(coverage="partial", reason='"half the repo"')), (0, []))
check("PASS with partial coverage and a GAPS entry is valid",
      fields(contract(coverage="partial", reason="null", gaps='["services/ not read"]')), (0, []))
check("PASS with partial coverage and only a blank GAPS entry is rejected",
      fields(contract(coverage="partial", reason="null", gaps='[""]')), (1, ["SOURCE_COVERAGE_REASON"]))

print("\n[an incomplete surface entry needs a GAPS entry]")
check("complete false with no GAPS is rejected", fields(contract(surface=SURFACE_INCOMPLETE)), (1, ["GAPS"]))
check("complete false with a blank GAPS entry is rejected", fields(contract(surface=SURFACE_INCOMPLETE, gaps='[""]')), (1, ["GAPS"]))
check("complete false with a GAPS entry is valid",
      fields(contract(surface=SURFACE_INCOMPLETE, gaps='["roles live in the db, not enumerated"]')), (0, []))

print("\n[fail closed]")
code, result, _ = run("not yaml at all")
check("an unparseable body is invalid, not a crash", (code, result["valid"]), (1, False))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
