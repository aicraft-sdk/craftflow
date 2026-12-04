#!/usr/bin/env python3
"""
M4: the pilot parser rejects what it cannot read (block scalars, duplicate keys, unparseable lines inside the contract) instead of
dropping or overwriting it. Split from test_contract_validate_pilot.py to keep that file under the line cap.

Run from the plugin root:
    python3 tests/fixtures/test_contract_validate_parser_checked.py
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../scripts"))

from craftflow_contract_validate_pilot import parse_block_yaml

SCRIPT_PATH = os.path.join(os.path.dirname(__file__), "../../scripts/craftflow_contract_validate_pilot.py")
PASS = 0
FAIL = 0


def check(name, actual, expected):
    global PASS, FAIL
    if actual == expected:
        print(f"  PASS: {name}")
        PASS += 1
    else:
        print(f"  FAIL: {name}")
        print(f"    expected: {expected!r}")
        print(f"    actual:   {actual!r}")
        FAIL += 1


def run_cli(agent, text, *extra):
    proc = subprocess.run([sys.executable, SCRIPT_PATH, "--agent", agent, "--stdin", *extra], input=text, capture_output=True, text=True)
    return proc.returncode, json.loads(proc.stdout)


VALID_BUILDER_YAML = """\
verdict:
  STATUS: PASS
  CONFIDENCE: 90
  PHASE_ID: "phase-1"
  PHASE_STATUS: completed
  PHASE_EXIT_READY: true
  CHECKPOINT_TYPE: none
  PROOF_STATUS: passed
  TDD_RED_EXIT: 1
  TDD_GREEN_EXIT: 0
  CRITICAL_ISSUES: 0
  BLOCKING: false
  NEXT_ACTION: review
  REMEDIATION_NEEDED: false
  REQUIRES_REMEDIATION: false
  REMEDIATION_SCOPE_REQUESTED: N/A
rationale:
  SUMMARY: "built the contract validator fixture"
  INPUTS: []
  EXPECTED_ARTIFACTS: []
  SCENARIOS:
    - name: "scenario one"
      given: "state"
      when: "action"
      then: "result"
      command: "npm test"
      expected: "pass"
      actual: "pass"
      exit_code: 0
      status: PASS
  ASSUMPTIONS: []
  DECISIONS: []
  BLOCKED_ITEMS: []
  SKIPPED_ITEMS: []
  SCOPE_INCREASES: []
  REMEDIATION_REASON: null
  MEMORY_NOTES:
    learnings: []
    patterns: []
    verification: []
    deferred: []
"""

print("[parser: block scalars, duplicate keys and unparseable lines are violations]")
rc, result = run_cli("component-builder", VALID_BUILDER_YAML)
check("the valid builder body raises no parse violation", (rc, result["violations"]), (0, []))
check("leading prose before verdict: is not inside the contract and is ignored",
      run_cli("component-builder", "Here is my contract:\n" + VALID_BUILDER_YAML)[0], 0)
for indicator in ("|", ">", "|-", ">-", "|+", ">+"):
    body = VALID_BUILDER_YAML.replace('  SUMMARY: "built the contract validator fixture"', f"  SUMMARY: {indicator}\n    built the fixture", 1)
    rc, result = run_cli("component-builder", body)
    check(f"a block scalar indicator {indicator!r} as a value is rejected",
          (rc, result["valid"], any("block scalar" in v["reason"] for v in result["violations"])), (1, False, True))
body = VALID_BUILDER_YAML.replace("  STATUS: PASS\n", "  STATUS: FAIL\n  STATUS: PASS\n", 1)
rc, result = run_cli("component-builder", body)
check("a duplicate key inside verdict is rejected (the later value does not silently win)",
      (rc, result["valid"], any("duplicate key" in v["reason"] for v in result["violations"])), (1, False, True))
body = VALID_BUILDER_YAML.replace("      status: PASS\n", "      status: FAIL\n      status: PASS\n", 1)
rc, result = run_cli("component-builder", body)
check("a duplicate key inside a list-item mapping is rejected",
      (rc, result["valid"], any("duplicate key" in v["reason"] for v in result["violations"])), (1, False, True))
body = VALID_BUILDER_YAML.replace('  SUMMARY: "built the contract validator fixture"\n', '  SUMMARY: "built the contract validator fixture"\n  this line is not yaml at all\n', 1)
rc, result = run_cli("component-builder", body)
check("an unparseable line inside the contract is rejected",
      (rc, result["valid"], any("unparseable" in v["reason"] for v in result["violations"])), (1, False, True))
check("parse_block_yaml still returns only the dict (library callers are unchanged)", isinstance(parse_block_yaml(VALID_BUILDER_YAML), dict), True)

print("[parser: an indented contract is checked like a column-0 one (R1/R15)]")
def indented(text):
    return "\n".join(("    " + l) if l else l for l in text.split("\n"))
def reasons(result):
    return " | ".join(v["reason"] for v in result["violations"])
body = VALID_BUILDER_YAML.replace("  STATUS: PASS\n", "  STATUS: FAIL\n  STATUS: PASS\n", 1)
rc, result = run_cli("component-builder", indented(body))
check("a duplicate key inside an INDENTED contract is rejected", (rc, "duplicate key" in reasons(result)), (1, True))
body = VALID_BUILDER_YAML.replace('  SUMMARY: "built the contract validator fixture"', "  SUMMARY: |\n    built", 1)
rc, result = run_cli("component-builder", indented(body))
check("a block scalar inside an INDENTED contract is rejected", (rc, "block scalar" in reasons(result)), (1, True))
body = VALID_BUILDER_YAML.replace('  SUMMARY: "built the contract validator fixture"\n', '  SUMMARY: "x"\n  not yaml at all\n', 1)
rc, result = run_cli("component-builder", indented(body))
check("an unparseable line inside an INDENTED contract is rejected", (rc, "unparseable" in reasons(result)), (1, True))
rc, result = run_cli("component-builder", "verdict: {}\nrationale: {}\n")
check("a root verdict/rationale that never opened a block fails closed", (rc, "never opened" in reasons(result)), (1, True))
body = VALID_BUILDER_YAML.replace("  ASSUMPTIONS: []\n", "  ASSUMPTIONS:\n    - |\n      text\n", 1)
rc, result = run_cli("component-builder", body)
check("a bare `- |` list item is rejected", (rc, "block scalar" in reasons(result)), (1, True))
body = VALID_BUILDER_YAML.replace("  ASSUMPTIONS: []\n", "  ASSUMPTIONS:\n    - first\n    stray: dropped\n", 1)
rc, result = run_cli("component-builder", body)
check("a key:value line under a list container is not silently dropped", (rc, "inside a list" in reasons(result)), (1, True))
body = VALID_BUILDER_YAML.replace("  ASSUMPTIONS: []\n", "  ASSUMPTIONS:\n    - { a: 1 }\n", 1)
rc, result = run_cli("component-builder", body)
check("an inline flow mapping in a list item is a clear violation", (rc, "flow mapping" in reasons(result)), (1, True))
body = VALID_BUILDER_YAML.replace("  CONFIDENCE: 90\n", "  CONFIDENCE: { a: 1 }\n", 1)
rc, result = run_cli("component-builder", body)
check("an inline flow mapping as a value is a clear violation", (rc, "flow mapping" in reasons(result)), (1, True))
check("an empty {} is still fine", run_cli("component-builder", VALID_BUILDER_YAML.replace("  MEMORY_NOTES:\n    learnings: []\n    patterns: []\n    verification: []\n    deferred: []\n", "  MEMORY_NOTES: {}\n"))[0], 0)


print(f"\n{PASS} PASS, {FAIL} FAIL")
sys.exit(1 if FAIL else 0)
