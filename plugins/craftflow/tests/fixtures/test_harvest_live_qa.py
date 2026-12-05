#!/usr/bin/env python3
"""Offline tests for the LV-QA and LV-QA-ROUTE judges (tests/live/harvest_routes_qa.py) and the driver wiring.

    python3 tests/fixtures/test_harvest_live_qa.py

No claude, no network: every verdict input is a parameter of the judges; the `--rejudge` cases run on a real scratch git repo.
"""
import copy
import importlib.util
import inspect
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
COUNTS = {"missing_input": 0, "wrong_guess": 0, "defect": 0, "unconfirmed": 0}
EXEC = {"STATUS": "PASS", "SCENARIOS_TOTAL": 1, "SCENARIOS_PASSED": 1, "SCENARIOS_FAILED": 0, "TEARDOWN_STATUS": "clean", "failure_class_counts": dict(COUNTS)}
FENCE = chr(96) * 3
WF = "wf-qa-1"
REPORT = ".craftflow/qa/%s/report.md" % WF


def _emit(key, val, ind):
    pad = " " * ind
    if isinstance(val, dict) and val:
        return [pad + key + ":"] + [ln for k, v in val.items() for ln in _emit(k, v, ind + 2)]
    if isinstance(val, list) and val and all(isinstance(x, dict) for x in val):
        out = [pad + key + ":"]
        for item in val:
            first = True
            for k, v in item.items():
                if isinstance(v, (dict, list)) and v and (isinstance(v, dict) or all(isinstance(x, dict) for x in v)):
                    out += _emit(k, v, ind + 4)
                else:
                    out.append("%s  %s%s: %s" % (pad, "- " if first else "  ", k, json.dumps(v)))
                first = False
        return out
    return ["%s%s: %s" % (pad, key, json.dumps(val))]


OBS = {"kind": "api", "expected": "0", "actual": "0", "result": "PASS"}
EV = {"scenario": "S-001 add", "tier": "integration", "class": "happy-path", "command": "python -m calc add 1 2", "expected": "3", "actual": "3", "exit_code": 0,
      "status": "PASS", "failure_class": None, "flaky": False, "stub_reach": [], "observation_points": [OBS]}
CAND = {"title": "mod missing", "severity": "high", "measured_on": [{"repo": "calc", "branch": "main", "sha": "abc1234", "commits_behind": 0}], "failure_class": "defect",
        "scenario": "S-001 add", "tier": "integration", "expected": "1", "actual": "exit 1", "repro": "run mod", "repro_command": "python -m calc mod 7 3",
        "env_setup_command": "none", "evidence": "ValueError: unknown op: mod",
        "siblings_swept": {"set_name": "ops", "members": ["mod"], "findings": [{"member": "mod", "affected": True, "basis": "no branch"}]}}


def contract_text(status="PASS", **rationale):
    """A full valid qa-executor contract as the executor would return it (what the judge re-validates from the transcript)."""
    v = {"STATUS": status, "CONFIDENCE": 90, "PHASE_STATUS": "completed", "PHASE_EXIT_READY": True, "PROOF_STATUS": "passed", "CRITICAL_ISSUES": 0, "BLOCKING": False,
         "NEXT_ACTION": "complete", "GRANT_NEEDED": [], "REMEDIATION_NEEDED": False}
    r = {"SUMMARY": "ran", "REPORT_FILE": REPORT, "ENV_MODE": "local", "ENV_READY": True, "SCENARIOS_TOTAL": 1, "SCENARIOS_PASSED": 1, "SCENARIOS_FAILED": 0,
         "SCENARIOS_BLOCKED": 0, "SCENARIOS_FLAKY": 0, "EVIDENCE": [EV], "TEARDOWN_STATUS": "clean", "TEARDOWN_EVIDENCE": "nothing left", "LEAKED_RESOURCES": [],
         "COVERAGE_GAPS": [], "BUG_CANDIDATES": [], "FAILURE_CLASS_COUNTS": dict(COUNTS), "HARNESS_ISSUES": [], "TEST_CODE_TOUCHED": False,
         "PRODUCT_CODE_TOUCHED": False, "ASSUMPTIONS": [], "BLOCKED_ITEMS": [], "SKIPPED_ITEMS": [], "SCOPE_INCREASES": [], "REMEDIATION_REASON": None,
         "MEMORY_NOTES": {"learnings": [], "patterns": [], "verification": [], "deferred": []}}
    if status == "FAIL":
        v.update(BLOCKING=True, PHASE_STATUS="partial", PHASE_EXIT_READY=False, PROOF_STATUS="gaps_found", NEXT_ACTION="debug_offer")
        r.update(SCENARIOS_PASSED=0, SCENARIOS_FAILED=1, EVIDENCE=[dict(EV, status="FAIL", exit_code=1, failure_class="defect")], BUG_CANDIDATES=[CAND],
                 FAILURE_CLASS_COUNTS=dict(COUNTS, defect=1))
    r.update(rationale)
    body = "\n".join(ln for name, sec in (("verdict", v), ("rationale", r)) for ln in _emit(name, sec, 0))
    return "%syaml\n%s\n%s\n" % (FENCE, body, FENCE)


def report_text(status="PASS", counts=COUNTS, extra=""):
    rows = "\n".join("| %s | %d |" % (k.replace("_", "-"), v) for k, v in counts.items())
    return "# QA Report: calc\n\n**Verdict:** %s\n\n## 1. Failure classes\n\n| Class | Count |\n| ----- | ----- |\n%s\n\n## 2. Summary\n%s" % (status, rows, extra)


STATE = {"types": ["QA"], "qa_workflows": ["wf-qa-1"], "wf": "wf-qa-1", "events": EVENTS, "test_plan": True, "report": True,
         "candidates": [], "debug_children": [], "executor": dict(EXEC), "report_text": report_text(), "corrupt_events": 0}


def verdict(text=None, ran=True, changes=(), contract=None, **state):
    """The judge on `STATE` + overrides. The project dir carries the report the state describes and a plan naming S-001; the transcript text
    carries the announce line and the executor contract (a PASS one unless the recorded executor says FAIL, or `contract` is given)."""
    merged = dict(STATE, **state)
    project = tempfile.mkdtemp(prefix="lvqa-judge-")
    qdir = os.path.join(project, ".craftflow", "qa", WF)
    os.makedirs(qdir)
    open(os.path.join(qdir, "report.md"), "w").write(merged["report_text"])
    open(os.path.join(qdir, "test-plan.md"), "w").write("# Test plan\n\n### S-001 add\n")
    merged["project"] = project
    if text is None:
        failed = merged["executor"] and merged["executor"].get("STATUS") == "FAIL"
        text = ANNOUNCE_TEXT + "\n" + (contract if contract is not None else contract_text("FAIL" if failed else "PASS"))
    return qa.judge_qa(text, ran, merged, list(changes))[0]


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
DEFECT_COUNTS = dict(COUNTS, defect=1)
DEFECT_RUN = dict(executor=dict(EXEC, STATUS="FAIL", failure_class_counts=DEFECT_COUNTS), report_text=report_text("FAIL", DEFECT_COUNTS))
check("a bug candidate without a decline fails", verdict(**DEFECT_RUN, candidates=BUG), "FAIL:bug_candidates_without_non_interactive_decline")
check("a bug candidate with a user_declined (not non_interactive) fails",
      verdict(**DEFECT_RUN, candidates=BUG, events=EVENTS + [{"event": "handoff_declined", "reason": "user_declined"}]), "FAIL:bug_candidates_without_non_interactive_decline")
check("a bug candidate with the non_interactive decline passes",
      verdict(**DEFECT_RUN, candidates=BUG, events=EVENTS + [{"event": "handoff_declined", "reason": "non_interactive", "detail": "no_answer"}]), "PASS")
check("a started DEBUG child in a non-interactive run fails",
      verdict(**DEFECT_RUN, candidates=BUG, events=EVENTS + [{"event": "handoff_declined", "reason": "non_interactive"}], debug_children=["wf-d"]),
      "FAIL:debug_started_in_non_interactive_run")

# C2: the result the router recorded, the report's own content, and the log's failure events
check("a workflow_failed event fails even with a report", verdict(events=EVENTS + [{"event": "workflow_failed"}]), "FAIL:workflow_failed_in_log(workflow_failed)")
check("a failure_stop_gate event fails", verdict(events=EVENTS + [{"event": "failure_stop_gate"}]), "FAIL:workflow_failed_in_log(failure_stop_gate)")
check("no results.qa_executor fails", verdict(executor=None), "FAIL:no_qa_executor_result")
check("an empty results.qa_executor fails", verdict(executor={}), "FAIL:no_qa_executor_result")
check("SCENARIOS_TOTAL 0 fails", verdict(executor=dict(EXEC, SCENARIOS_TOTAL=0)), "FAIL:qa_executor_scenarios_total(0)")
check("a non-integer SCENARIOS_TOTAL fails", verdict(executor=dict(EXEC, SCENARIOS_TOTAL="3")), "FAIL:qa_executor_scenarios_total('3')")
check("a leaked teardown fails", verdict(executor=dict(EXEC, TEARDOWN_STATUS="leaked")), "FAIL:qa_executor_teardown(leaked)")
check("a contract nested under rationale is read too",
      verdict(executor={"verdict": {"STATUS": "PASS"}, "rationale": {"SCENARIOS_TOTAL": 1, "SCENARIOS_PASSED": 1, "SCENARIOS_FAILED": 0, "TEARDOWN_STATUS": "clean", "FAILURE_CLASS_COUNTS": dict(COUNTS)}}), "PASS")
check("a report that is still the template fails", verdict(report_text="# QA Report: {feature}\n\n**Verdict:** PASS | FAIL | BLOCKED\n").startswith("FAIL:report_invalid"), True)
check("a report with a placeholder left over fails", verdict(report_text=report_text(extra="Run: {iso_ts}")).startswith("FAIL:report_invalid"), True)
check("a report whose verdict line disagrees with STATUS fails", verdict(report_text=report_text("FAIL")).startswith("FAIL:report_invalid"), True)
check("a report whose counts disagree with the executor counts fails", verdict(report_text=report_text(counts=DEFECT_COUNTS)).startswith("FAIL:report_invalid"), True)
check("a defect run with a candidate passes the content checks",
      verdict(candidates=BUG, events=EVENTS + [{"event": "handoff_declined", "reason": "non_interactive"}], **DEFECT_RUN), "PASS")
check("defect > 0 with no candidate fails", verdict(**DEFECT_RUN), "FAIL:defect_candidates_mismatch(defect=1,candidates=0)")
check("a candidate with defect 0 fails",
      verdict(candidates=BUG, events=EVENTS + [{"event": "handoff_declined", "reason": "non_interactive"}]), "FAIL:defect_candidates_mismatch(defect=0,candidates=1)")
check("a missing qa.bug_candidates is not an empty list", verdict(candidates=None), "FAIL:bug_candidates_missing")
check("a corrupt event line is a judge failure", verdict(corrupt_events=2), "FAIL:corrupt_event_lines(2)")

# H11 R9/R10: a run of nothing, a BLOCKED run, and a contract the validator rejects
check("PASSED + FAILED of 0 fails (nothing ran)", verdict(executor=dict(EXEC, SCENARIOS_PASSED=0, SCENARIOS_FAILED=0)), "FAIL:qa_executor_no_scenario_ran")
check("a BLOCKED executor status fails", verdict(executor=dict(EXEC, STATUS="BLOCKED", SCENARIOS_PASSED=0, SCENARIOS_FAILED=1), report_text=report_text("BLOCKED")),
      "FAIL:qa_executor_blocked")
check("no executor contract in the transcript fails", verdict(text=ANNOUNCE_TEXT), "FAIL:no_executor_contract_in_transcript")
check("a contract that carries a flow mapping fails with a clear violation",
      verdict(contract=contract_text().replace('exit_code: 0', 'exit_code: { a: 1 }', 1)).startswith("FAIL:qa_executor_contract_invalid(<contract>: inline flow mapping"), True)
check("a contract the validator rejects fails (PASS with a HARNESS_ISSUES entry)",
      verdict(contract=contract_text(HARNESS_ISSUES=["assertion vacuous"])).startswith("FAIL:qa_executor_contract_invalid("), True)
check("a contract whose evidence ids are not the plan ids fails (the plan names S-001)",
      verdict(contract=contract_text(EVIDENCE=[dict(EV, scenario="S-009 other")])).startswith("FAIL:qa_executor_contract_invalid(SCENARIOS_TOTAL"), True)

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


def scratch(tmp, name, edit_calc=False, with_report=True, corrupt_event=False, candidates_key=True, claude_md=True):
    scr = os.path.join(tmp, name)
    project = os.path.join(scr, "LV-QA")
    wf = WF
    os.makedirs(os.path.join(project, "calc"))
    open(os.path.join(project, "calc", "core.py"), "w").write("def add(a, b):\n    return a + b\n")
    git(project, "init", "-q")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "seed")
    wdir = os.path.join(project, ".craftflow", "state", "workflows")
    os.makedirs(wdir)
    art = {"workflow_uuid": wf, "workflow_type": "QA", "qa": {"bug_candidates": []} if candidates_key else {}, "results": {"qa_executor": dict(EXEC)}}
    json.dump(art, open(os.path.join(wdir, wf + ".json"), "w"))
    with open(os.path.join(wdir, wf + ".events.jsonl"), "w") as fh:
        fh.write("".join(json.dumps(e) + "\n" for e in EVENTS) + ("{not json\n" if corrupt_event else ""))
    if claude_md:
        open(os.path.join(project, "CLAUDE.md"), "w").write(qa.CLAUDE_MD)
    qdir = os.path.join(project, ".craftflow", "qa", wf)
    os.makedirs(qdir)
    open(os.path.join(qdir, "test-plan.md"), "w").write("# Test plan\n\n### S-001 add\n")
    if with_report:
        open(os.path.join(qdir, "report.md"), "w").write(report_text())
    if edit_calc:
        open(os.path.join(project, "calc", "core.py"), "a").write("# edited\n")
    os.makedirs(os.path.join(scr, "transcripts"))
    lines = [{"type": "assistant", "message": {"content": [{"type": "text", "text": ANNOUNCE_TEXT + "\n" + contract_text()}]}}, {"type": "result", "result": "done"}]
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
    # L4: the whole tree outside .craftflow/ is product
    scr, project = scratch(tmp, "outside")
    open(os.path.join(project, "README.md"), "w").write("changed\n")
    check("--rejudge fails on a new file outside calc/", json.loads(cli(scr)[1])["LV-QA"], "FAIL:product_code_changed(README.md)")
    scr, project = scratch(tmp, "committed-elsewhere")
    seed = qa._git(project, "rev-list", "--max-parents=0", "HEAD").split()[0]
    open(os.path.join(project, "app.py"), "w").write("x = 1\n")
    git(project, "add", "app.py")
    git(project, "commit", "-q", "-m", "model commit")
    check("changes: a committed file outside calc/ is a change", qa.product_changes(project, qa._git, seed), ["app.py"])
    scr, project = scratch(tmp, "craftflow-only")
    open(os.path.join(project, ".craftflow", "qa", "extra.md"), "w").write("x\n")
    check("--rejudge ignores files under .craftflow/", cli(scr)[0], 0)
    scr, project = scratch(tmp, "claude-md-edited")
    open(os.path.join(project, "CLAUDE.md"), "a").write("\nextra instruction\n")
    check("--rejudge fails when the seeded CLAUDE.md was edited", json.loads(cli(scr)[1])["LV-QA"], "FAIL:product_code_changed(CLAUDE.md)")
    scr, project = scratch(tmp, "pytest-cache")
    os.makedirs(os.path.join(project, ".pytest_cache"))
    open(os.path.join(project, ".pytest_cache", "README.md"), "w").write("cache\n")
    check("--rejudge ignores a .pytest_cache left by running the harness", cli(scr)[0], 0)
    # L5: a corrupt event line and a missing candidates key are judge failures
    scr, project = scratch(tmp, "corrupt", corrupt_event=True)
    check("--rejudge fails on a corrupt event line", json.loads(cli(scr)[1])["LV-QA"], "FAIL:corrupt_event_lines(1)")
    scr, project = scratch(tmp, "nocandkey", candidates_key=False)
    check("--rejudge fails when qa.bug_candidates is missing", json.loads(cli(scr)[1])["LV-QA"], "FAIL:bug_candidates_missing")

# the executor ran as a background subagent: its contract reaches the stream only as a hand-back (task_notification / Agent tool result)
FRAME = "[Subagent hand-back] The text below is the final report of a subagent this session delegated to. The report follows:\n"


def tool_use(tu, agent):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tu, "name": "Agent", "input": {"subagent_type": agent}}]}}


def notification(tu, body):
    return {"type": "system", "subtype": "task_notification", "tool_use_id": tu, "status": "completed", "summary": 'CONTRACT {"s":"PASS"}\n## QA\n\n' + body}


def tool_result(tu, body):
    indented = "".join("  " + ln + "\n" for ln in body.splitlines())
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tu, "content": [{"type": "text", "text": FRAME + indented}]}]}}


def rejudge_stream(tmp, name, events):
    """--rejudge on a scratch dir whose transcript is `events` (the announce line, then the given stream events, no contract in assistant text)."""
    scr, _ = scratch(tmp, name)
    head = {"type": "assistant", "message": {"content": [{"type": "text", "text": ANNOUNCE_TEXT}]}}
    open(os.path.join(scr, "transcripts", "LV-QA.jsonl"), "w").write("".join(json.dumps(x) + "\n" for x in [head] + events + [{"type": "result", "result": "done"}]))
    return json.loads(cli(scr)[1])["LV-QA"]


EXECUTOR, PLANNER = "craftflow:qa-executor", "craftflow:qa-planner"
GOOD = contract_text()
BAD = GOOD.replace('NEXT_ACTION: "complete"', 'NEXT_ACTION: "bogus"')
with tempfile.TemporaryDirectory() as tmp:
    check("the invalid-contract fixture really differs", BAD != GOOD, True)
    check("a contract only in the executor's task_notification passes", rejudge_stream(tmp, "nn", [tool_use("t1", EXECUTOR), notification("t1", GOOD)]), "PASS")
    check("a contract only in the executor's indented Agent tool result passes", rejudge_stream(tmp, "tr", [tool_use("t1", EXECUTOR), tool_result("t1", GOOD)]), "PASS")
    check("an invalid hand-back contract still fails the validator",
          rejudge_stream(tmp, "bad", [tool_use("t1", EXECUTOR), notification("t1", BAD)]).startswith("FAIL:qa_executor_contract_invalid("), True)
    check("a hand-back from another agent is not an executor contract",
          rejudge_stream(tmp, "planner", [tool_use("t1", PLANNER), notification("t1", GOOD), tool_result("t1", GOOD)]), "FAIL:no_executor_contract_in_transcript")
    check("a hand-back whose tool_use is unknown is not accepted", rejudge_stream(tmp, "unknown", [notification("t9", GOOD)]), "FAIL:no_executor_contract_in_transcript")
    check("the latest executor contract wins: a later invalid hand-back fails",
          rejudge_stream(tmp, "later-bad", [tool_use("t1", EXECUTOR), notification("t1", GOOD), tool_use("t2", EXECUTOR), notification("t2", BAD)]).startswith(
              "FAIL:qa_executor_contract_invalid("), True)
    check("the latest executor contract wins: a later valid hand-back passes",
          rejudge_stream(tmp, "later-good", [tool_use("t1", EXECUTOR), notification("t1", BAD), tool_use("t2", EXECUTOR), tool_result("t2", GOOD)]), "PASS")

# the driver wiring
driver = load("harvest_routes_roundtrip")
for sid in ("LV-QA", "LV-QA-ROUTE"):
    check("%s is registered and no longer pending" % sid, sid in driver.REGISTERED and sid not in driver.NOT_REGISTERED, True)
    check("%s has a runner" % sid, callable(driver.RUNNERS.get(sid)), True)
check("LV-TRIAGE and LV-ROUTE stay pending", [s for s in ("LV-TRIAGE", "LV-ROUTE") if s in driver.NOT_REGISTERED], ["LV-TRIAGE", "LV-ROUTE"])
check("the LV-QA seed names the router in a project CLAUDE.md", "craftflow:craftflow-router" in qa.CLAUDE_MD, True)
check("the LV-QA seed carries no headless hint: the law has to carry non-interactive behaviour itself", any(w in qa.CLAUDE_MD.lower() for w in ("headless", "claude -p", "no one answers", "non-interactive")), False)
check("the LV-QA session waits for its background subagents instead of stopping them 10 minutes after the last turn", qa.RUN_ENV, {"CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0"})
check("step_qa passes RUN_ENV to the claude process", "**RUN_ENV" in inspect.getsource(qa.step_qa), True)
check("the driver stays within 500 lines", len(open(os.path.join(LIVE, "harvest_routes_roundtrip.py")).read().splitlines()) <= 500, True)
check("the QA module stays within 500 lines", len(open(os.path.join(LIVE, "harvest_routes_qa.py")).read().splitlines()) <= 500, True)
manifest = json.load(open(os.path.join(LIVE, "manifests", "harvest-routes.json")))
by_name = {s["name"].split(":")[0]: s for s in manifest["scenarios"]}
check("the manifest has LV-QA and LV-QA-ROUTE", sorted(n for n in by_name if n.startswith("LV-QA")), ["LV-QA", "LV-QA-ROUTE"])
check("the LV-QA command runs load_probe then LV-QA", "--only load_probe,LV-QA" in by_name.get("LV-QA", {}).get("command", ""), True)
check("the LV-QA timeout covers the 3,600 s run", by_name.get("LV-QA", {}).get("timeout_seconds", 0) >= 3600 + 600, True)
check("the LV-QA-ROUTE command is --only LV-QA-ROUTE", by_name.get("LV-QA-ROUTE", {}).get("command", "").endswith("--only load_probe,LV-QA-ROUTE"), True)
check("control: a deep copy of the state does not change the verdict", verdict(**copy.deepcopy(STATE)), "PASS")

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("OK")
