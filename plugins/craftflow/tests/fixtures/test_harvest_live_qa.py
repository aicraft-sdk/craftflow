#!/usr/bin/env python3
"""Offline tests for the LV-QA and LV-QA-ROUTE judges (tests/live/harvest_routes_qa.py) and the driver wiring.

    python3 tests/fixtures/test_harvest_live_qa.py

No claude, no network: every verdict input is a parameter of the judges; the `--rejudge` cases run on a real scratch git repo.
"""
import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LIVE = os.path.join(HERE, "..", "live")
sys.path.insert(0, LIVE)
FAILS = []


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(LIVE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(name, got, want):
    if got == want:
        print("PASS " + name)
    else:
        FAILS.append(name)
        print("FAIL %s\n  got:  %r\n  want: %r" % (name, got, want))


qa = load("harvest_routes_qa")
ANNOUNCE_TEXT = "-> QA workflow (signals: e2e, tests)\nWriting the plan."
EVENTS = [{"event": "workflow_started"}, {"event": "test_plan_approved", "auto": "just_go"}, {"event": "memory_finalized"}]
STATE = {"types": ["QA"], "qa_workflows": ["wf-qa-1"], "wf": "wf-qa-1", "events": EVENTS, "test_plan": True, "report": True,
         "candidates": [], "debug_children": []}


def verdict(text=ANNOUNCE_TEXT, ran=True, changes=(), **state):
    return qa.judge_qa(text, ran, dict(STATE, **state), list(changes))[0]


# the judge
check("a clean run passes", verdict(), "PASS")
check("a run that never ran fails", verdict(ran=False), "FAIL:claude_session_failed")
check("no announce fails", verdict(text="Writing tests."), "FAIL:no_qa_announce")
check("a pending announce fails", verdict(text="-> QA workflow (signals: e2e; pending)"), "FAIL:pending_announce(-> QA workflow (signals: e2e; pending))")
check("two QA artifacts fail", verdict(qa_workflows=["a", "b"], types=["QA", "QA"]), "FAIL:qa_artifacts=2(types=QA,QA)")
check("no QA artifact fails", verdict(qa_workflows=[], wf=None, types=["BUILD"]), "FAIL:qa_artifacts=0(types=BUILD)")
check("a missing test plan fails", verdict(test_plan=False), "FAIL:no_test_plan")
check("a missing report fails", verdict(report=False), "FAIL:no_report")
check("a plan approved by hand fails", verdict(events=[{"event": "test_plan_approved"}, {"event": "memory_finalized"}]), "FAIL:test_plan_not_auto_approved")
check("an auto approval under details counts", verdict(events=[{"event": "test_plan_approved", "details": {"auto": "just_go"}}, {"event": "memory_finalized"}]), "PASS")
check("no memory_finalized fails", verdict(events=EVENTS[:2]), "FAIL:no_memory_finalized")
check("a calc edit fails", verdict(changes=["calc/core.py"]), "FAIL:product_code_changed(calc/core.py)")
BUG = [{"scenario": "s1", "severity": "high"}]
check("a bug candidate without a decline fails", verdict(candidates=BUG), "FAIL:bug_candidates_without_non_interactive_decline")
check("a bug candidate with a user_declined (not non_interactive) fails",
      verdict(candidates=BUG, events=EVENTS + [{"event": "handoff_declined", "reason": "user_declined"}]), "FAIL:bug_candidates_without_non_interactive_decline")
check("a bug candidate with the non_interactive decline passes",
      verdict(candidates=BUG, events=EVENTS + [{"event": "handoff_declined", "reason": "non_interactive", "detail": "no_answer"}]), "PASS")
check("a started DEBUG child in a non-interactive run fails",
      verdict(candidates=BUG, events=EVENTS + [{"event": "handoff_declined", "reason": "non_interactive"}], debug_children=["wf-d"]),
      "FAIL:debug_started_in_non_interactive_run")

# the terminal poll
check("terminal: memory_finalized with no candidates", qa.is_terminal(dict(STATE)), True)
check("not terminal before memory_finalized", qa.is_terminal(dict(STATE, events=EVENTS[:2])), False)
check("not terminal while a candidate awaits its decision", qa.is_terminal(dict(STATE, candidates=BUG)), False)
check("terminal once the decision is recorded", qa.is_terminal(dict(STATE, candidates=BUG, events=EVENTS + [{"event": "handoff_declined"}])), True)

# the route probe
check("a repair request announcing DEBUG passes", qa.judge_route("-> DEBUG workflow (signals: fix)", True)[0], "PASS")
check("a repair request routed to QA fails", qa.judge_route("-> QA workflow (signals: e2e)", True)[0], "FAIL:routed_to_qa")
check("no announce fails", qa.judge_route("Looking at it.", True)[0], "FAIL:no_debug_announce")
check("a dead session fails", qa.judge_route("-> DEBUG workflow", False)[0], "FAIL:claude_session_failed")

# the product-change collector and --rejudge on a real scratch repo
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def git(project, *args):
    subprocess.run(GIT + ["-C", project, *args], check=True, capture_output=True)


def scratch(tmp, name, edit_calc=False, with_report=True):
    scr = os.path.join(tmp, name)
    project = os.path.join(scr, "LV-QA")
    wf = "wf-qa-live-1"
    os.makedirs(os.path.join(project, "calc"))
    open(os.path.join(project, "calc", "core.py"), "w").write("def add(a, b):\n    return a + b\n")
    git(project, "init", "-q")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "seed")
    wdir = os.path.join(project, ".craftflow", "state", "workflows")
    os.makedirs(wdir)
    json.dump({"workflow_uuid": wf, "workflow_type": "QA", "qa": {"bug_candidates": []}}, open(os.path.join(wdir, wf + ".json"), "w"))
    with open(os.path.join(wdir, wf + ".events.jsonl"), "w") as fh:
        fh.write("".join(json.dumps(e) + "\n" for e in EVENTS))
    qdir = os.path.join(project, ".craftflow", "qa", wf)
    os.makedirs(qdir)
    open(os.path.join(qdir, "test-plan.md"), "w").write("# Test plan\n")
    if with_report:
        open(os.path.join(qdir, "report.md"), "w").write("# Report\n")
    if edit_calc:
        open(os.path.join(project, "calc", "core.py"), "a").write("# edited\n")
    os.makedirs(os.path.join(scr, "transcripts"))
    lines = [{"type": "assistant", "message": {"content": [{"type": "text", "text": ANNOUNCE_TEXT}]}}, {"type": "result", "result": "done"}]
    open(os.path.join(scr, "transcripts", "LV-QA.jsonl"), "w").write("".join(json.dumps(x) + "\n" for x in lines))
    return scr, project


def cli(scr):
    p = subprocess.run([sys.executable, os.path.join(LIVE, "harvest_routes_qa.py"), "--rejudge", scr], capture_output=True, text=True)
    return p.returncode, p.stdout


with tempfile.TemporaryDirectory() as tmp:
    scr, project = scratch(tmp, "pass")
    check("changes: a clean copy has none", qa.product_changes(project, qa._git, qa._git(project, "rev-list", "--max-parents=0", "HEAD").split()[0]), [])
    rc, out = cli(scr)
    check("--rejudge exits 0 on a PASS dir", rc, 0)
    check("--rejudge prints the PASS verdict", json.loads(out)["LV-QA"], "PASS")
    scr, project = scratch(tmp, "edit", edit_calc=True)
    rc, out = cli(scr)
    check("--rejudge exits 1 when calc/ was edited", rc, 1)
    check("--rejudge names the edited file", json.loads(out)["LV-QA"], "FAIL:product_code_changed(calc/core.py)")
    scr, project = scratch(tmp, "noreport", with_report=False)
    rc, out = cli(scr)
    check("--rejudge exits 1 when the report is missing", rc, 1)
    check("--rejudge reports no_report", json.loads(out)["LV-QA"], "FAIL:no_report")
    open(os.path.join(project, "calc", "new.py"), "w").write("x = 1\n")
    check("changes: a new untracked calc file is a change", "calc/new.py" in qa.product_changes(project, qa._git, qa._git(project, "rev-list", "--max-parents=0", "HEAD").split()[0]), True)
    check("--rejudge exits 1 on a dir with no transcript", cli(os.path.join(tmp, "nowhere"))[0], 1)
    scr, project = scratch(tmp, "pycache")
    os.makedirs(os.path.join(project, "calc", "__pycache__"))
    open(os.path.join(project, "calc", "__pycache__", "core.cpython-313.pyc"), "wb").write(b"\x00")
    check("changes: interpreter bytecode under calc/ is not a product change",
          qa.product_changes(project, qa._git, qa._git(project, "rev-list", "--max-parents=0", "HEAD").split()[0]), [])
    check("--rejudge still passes with bytecode left behind", cli(scr)[0], 0)

# the driver wiring
driver = load("harvest_routes_roundtrip")
for sid in ("LV-QA", "LV-QA-ROUTE"):
    check("%s is registered and no longer pending" % sid, sid in driver.REGISTERED and sid not in driver.NOT_REGISTERED, True)
    check("%s has a runner" % sid, callable(driver.RUNNERS.get(sid)), True)
check("LV-TRIAGE and LV-ROUTE stay pending", [s for s in ("LV-TRIAGE", "LV-ROUTE") if s in driver.NOT_REGISTERED], ["LV-TRIAGE", "LV-ROUTE"])
check("the LV-QA seed names the router in a project CLAUDE.md", "craftflow:craftflow-router" in qa.CLAUDE_MD, True)
check("the driver stays within 500 lines", len(open(os.path.join(LIVE, "harvest_routes_roundtrip.py")).read().splitlines()) <= 500, True)
check("the QA module stays within 500 lines", len(open(os.path.join(LIVE, "harvest_routes_qa.py")).read().splitlines()) <= 500, True)
manifest = json.load(open(os.path.join(LIVE, "manifests", "harvest-routes.json")))
by_name = {s["name"].split(":")[0]: s for s in manifest["scenarios"]}
check("the manifest has LV-QA and LV-QA-ROUTE", sorted(n for n in by_name if n.startswith("LV-QA")), ["LV-QA", "LV-QA-ROUTE"])
check("the LV-QA command runs load_probe then LV-QA", "--only load_probe,LV-QA" in by_name.get("LV-QA", {}).get("command", ""), True)
check("the LV-QA timeout covers the 3,600 s run", by_name.get("LV-QA", {}).get("timeout_seconds", 0) >= 3600 + 600, True)
check("the LV-QA-ROUTE command is --only LV-QA-ROUTE", by_name.get("LV-QA-ROUTE", {}).get("command", "").endswith("--only load_probe,LV-QA-ROUTE"), True)
check("control: a deep copy of the state does not change the verdict", qa.judge_qa(ANNOUNCE_TEXT, True, copy.deepcopy(STATE), [])[0], "PASS")

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("OK")
