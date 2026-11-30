#!/usr/bin/env python3
"""Tests for craftflow_qa_plan_gates.py: the mandatory-section gate and the amendment sweep gate.

    python3 tests/fixtures/test_craftflow_qa_plan_gates.py
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(HERE, "..", "..", "scripts", "craftflow_qa_plan_gates.py")
FAILS = []

TEST_PLAN = """# Test Plan: x
## 0. Constraints
none
## 2. Coverage plan
| class | n |
| happy-path | 3 |
## 7. Known gaps
- no load test
## 8. Open decisions
none
"""
ENV_PLAN = """# Test Environment Plan: x
## 1. Topology
web
## 9. Teardown
| 1 | down | docker compose down | docker ps shows nothing |
## 10. Re-runnability
idempotent
"""

GOOD_REPORT = """### Router Contract (MACHINE-READABLE)
rationale:
  AMENDED_FILES:
    - feature-map.md r2
    - test-plan.md r2
    - env-plan.md r2
  STALE_SWEEP:
    - fact: "retry limit is 3"
      search: "grep -rn 'retry limit' .craftflow/qa/wf"
      hits: 0
  RECONCILIATION_RERUN: "classes 12 = tiers 12 = waves 12 = total 12"
"""


def check(name, got, want):
    if got == want:
        print("PASS " + name)
    else:
        FAILS.append(name)
        print("FAIL %s\n  got:  %r\n  want: %r" % (name, got, want))


def run(args):
    p = subprocess.run([sys.executable, CLI] + args, capture_output=True, text=True)
    lines = p.stdout.strip().splitlines()
    return p.returncode, (json.loads(lines[-1]) if lines else None)


def sections(test_plan, env_plan):
    with tempfile.TemporaryDirectory() as d:
        if test_plan is not None:
            open(os.path.join(d, "test-plan.md"), "w").write(test_plan)
        if env_plan is not None:
            open(os.path.join(d, "env-plan.md"), "w").write(env_plan)
        return run(["sections", "--dir", d])


def sweep(report):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "report.md")
        open(path, "w").write(report)
        return run(["sweep", "--report", path])


# sections
code, out = sections(TEST_PLAN, ENV_PLAN)
check("complete plans pass", (code, out["ok"]), (0, True))
code, out = sections(TEST_PLAN.replace("## 7. Known gaps\n- no load test\n", ""), ENV_PLAN)
check("a deleted test-plan section fails with exit 2", (code, out["ok"], out["missing"]), (2, False, ["test-plan.md: ## 7. Known gaps"]))
code, out = sections(TEST_PLAN, ENV_PLAN.replace("## 10. Re-runnability\nidempotent\n", ""))
check("a deleted env-plan section fails", (code, out["missing"]), (2, ["env-plan.md: ## 10. Re-runnability"]))
code, out = sections(TEST_PLAN.replace("- no load test", "N/A — nothing is deferred"), ENV_PLAN)
check("a section marked N/A with a reason passes", (code, out["ok"]), (0, True))
code, out = sections(TEST_PLAN.replace("- no load test", "N/A"), ENV_PLAN)
check("N/A without a reason fails", (code, out["missing"]), (2, ["test-plan.md: ## 7. Known gaps"]))
code, out = sections(TEST_PLAN.replace("- no load test\n", "\n"), ENV_PLAN)
check("a present but empty section fails", (code, out["missing"]), (2, ["test-plan.md: ## 7. Known gaps"]))
code, out = sections(TEST_PLAN, None)
check("a missing env-plan.md fails", (code, out["ok"]), (2, False))
code, out = sections(None, None)
check("both files missing reports both", (code, len(out["missing"])), (2, 2))
code, out = run(["sections", "--dir", "/nonexistent-qa-dir-xyz"])
check("a missing directory fails with exit 2", (code, out["ok"]), (2, False))

# sweep
code, out = sweep(GOOD_REPORT)
check("a valid report passes", (code, out["ok"]), (0, True))
code, out = sweep(GOOD_REPORT.replace("    - env-plan.md r2\n", ""))
check("an amendment missing env-plan fails", (code, out["ok"], [p for p in out["problems"] if "env-plan.md" in p] != []), (2, False, True))
code, out = sweep(GOOD_REPORT.replace("test-plan.md r2", "test-plan.md"))
check("an amended file without an rN marker fails", (code, [p for p in out["problems"] if "test-plan.md" in p] != []), (2, True))
code, out = sweep(GOOD_REPORT.replace("hits: 0", "hits: 2"))
check("an unjustified non-zero count fails", (code, [p for p in out["problems"] if "STALE_SWEEP" in p] != []), (2, True))
code, out = sweep(GOOD_REPORT.replace("hits: 0", 'hits: 2\n      justified: "the retracted claim is quoted in section 8 as history"'))
check("a justified non-zero count passes", (code, out["ok"]), (0, True))
code, out = sweep(GOOD_REPORT.replace("      hits: 0\n", ""))
check("a sweep entry with no count fails", (code, [p for p in out["problems"] if "STALE_SWEEP" in p] != []), (2, True))
code, out = sweep(GOOD_REPORT.replace("  STALE_SWEEP:", "  STALE:"))
check("a missing STALE_SWEEP fails", (code, [p for p in out["problems"] if "STALE_SWEEP" in p] != []), (2, True))
code, out = sweep(GOOD_REPORT.replace('  RECONCILIATION_RERUN: "classes 12 = tiers 12 = waves 12 = total 12"\n', "  RECONCILIATION_RERUN:\n"))
check("an empty RECONCILIATION_RERUN fails", (code, [p for p in out["problems"] if "RECONCILIATION_RERUN" in p] != []), (2, True))
code, out = sweep(GOOD_REPORT.replace("  AMENDED_FILES:\n    - feature-map.md r2\n    - test-plan.md r2\n    - env-plan.md r2\n", "  AMENDED_FILES: []\n"))
check("an empty AMENDED_FILES fails", (code, [p for p in out["problems"] if "AMENDED_FILES" in p] != []), (2, True))
code, out = run(["sweep", "--report", "/nonexistent-report-xyz.md"])
check("a missing report file fails with exit 2", (code, out["ok"]), (2, False))
code, out = sweep("")
check("an empty report fails all three fields", (code, len(out["problems"])), (2, 3))
for bad in ("no", "false", "n/a", "none", "N/A", "'no'", "tbd", "TBD", "todo", "-", "na", "not applicable", "Not Applicable"):
    code, out = sweep(GOOD_REPORT.replace("hits: 0", "hits: 2\n      justified: " + bad))
    check("justified %s does not justify a non-zero count" % bad, (code, [p for p in out["problems"] if "STALE_SWEEP" in p] != []), (2, True))

# unusable input must stay inside the 0/2 contract, never a traceback exit 1
with tempfile.TemporaryDirectory() as d:
    binary = os.path.join(d, "binary.md")
    open(binary, "wb").write(b"\xff\xfe\x00\x80 not utf-8")
    code, out = run(["sweep", "--report", binary])
    check("a binary report fails with exit 2 and ok false", (code, out["ok"] if out else None), (2, False))
    code, out = run(["sweep", "--report", d])
    check("a directory in place of the report fails with exit 2", (code, out["ok"] if out else None), (2, False))
with tempfile.TemporaryDirectory() as d:
    open(os.path.join(d, "test-plan.md"), "wb").write(b"\xff\xfe\x00\x80")
    open(os.path.join(d, "env-plan.md"), "w").write(ENV_PLAN)
    code, out = run(["sections", "--dir", d])
    check("a binary test-plan.md fails sections with exit 2", (code, out["ok"] if out else None), (2, False))
with tempfile.TemporaryDirectory() as d:
    os.mkdir(os.path.join(d, "test-plan.md"))
    open(os.path.join(d, "env-plan.md"), "w").write(ENV_PLAN)
    code, out = run(["sections", "--dir", d])
    check("a directory named test-plan.md fails sections with exit 2", (code, out["ok"] if out else None), (2, False))

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("PASS")
