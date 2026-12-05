#!/usr/bin/env python3
"""The TaskCompleted guard holds a `qa-execute` / `re-qa-execute` agent task open until the validated executor contract is recorded
(`results.qa_executor`) unless the run stopped at `qa_executor_failed`, so the router cannot close the execute phase on prose. Live LV-QA runs 1 and 3 closed it without ever running
the validator, and the judge then found no executor result.

Run from the plugin root:
    python3 tests/fixtures/test_task_completed_guard_qa.py
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.abspath(os.path.join(HERE, "..", ".."))
GUARD = os.path.join(PLUGIN, "scripts", "craftflow_task_completed_guard.py")
WF = "wf-qa-20261205-120000-abcd1234"
PASS = 0
FAIL = 0


def check(name, actual, expected):
    global PASS, FAIL
    if actual == expected:
        print(f"  PASS: {name}")
        PASS += 1
    else:
        print(f"  FAIL: {name}\n    expected: {expected!r}\n    actual:   {actual!r}")
        FAIL += 1


def project(artifact):
    root = tempfile.mkdtemp(prefix="qa-task-guard-")
    wdir = os.path.join(root, ".craftflow", "state", "workflows")
    os.makedirs(wdir)
    if artifact is not None:
        with open(os.path.join(wdir, WF + ".json"), "w", encoding="utf-8") as handle:
            json.dump(dict({"workflow_uuid": WF, "workflow_type": "QA", "results": {}}, **artifact), handle)
    return root


def complete(root, phase="qa-execute", kind="agent"):
    """(exit code, stderr) of the guard for a completed task of this phase."""
    description = (f"wf:{WF}\nkind:{kind}\norigin:router\nphase:{phase}\nplan:.craftflow/qa/{WF}/test-plan.md\nscope:N/A\n"
                   "reason:Execute scenarios and produce report")
    payload = {"task_id": "7", "task_subject": "CRAFTFLOW qa-executor: Run test plan and report", "task_description": description}
    env = dict(os.environ, CLAUDE_PROJECT_DIR=root, CLAUDE_PLUGIN_ROOT=PLUGIN)
    p = subprocess.run([sys.executable, GUARD], input=json.dumps(payload), capture_output=True, text=True, env=env)
    return p.returncode, p.stderr


EXECUTOR = {"verdict": {"STATUS": "PASS"}, "rationale": {"SCENARIOS_TOTAL": 1}}

print("[qa-execute completion needs the recorded executor contract]")
code, err = complete(project({}))
check("an unrecorded executor return blocks the task", code, 2)
check("the block names the validator call that records it", "--agent qa-executor" in err and "--record" in err, True)
check("a recorded executor return lets the task complete", complete(project({"results": {"qa_executor": EXECUTOR}}))[0], 0)
check("a re-qa-execute task is held the same way", complete(project({}), phase="re-qa-execute")[0], 2)
check("a failure stop (pending_gate qa_executor_failed) lets the task close without a record", complete(project({"pending_gate": "qa_executor_failed"}))[0], 0)
check("an artifact that is not on disk blocks", complete(project(None))[0], 2)

print("[other tasks are untouched]")
check("a qa-build task needs no executor record", complete(project({}), phase="qa-build")[0], 0)
check("a non-agent task of the phase needs no executor record", complete(project({}), kind="workflow")[0], 0)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
