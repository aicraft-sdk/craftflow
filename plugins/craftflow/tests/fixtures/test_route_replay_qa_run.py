#!/usr/bin/env python3
"""H11: the QA execute and bug-handoff replay checks go RED on a hollow or reverted law (controls for craftflow_route_replay_qa_run.py).

Run: python3 tests/fixtures/test_route_replay_qa_run.py   (non-zero exit on any FAIL)
Each transcript rule has an in-memory mutation control that makes exactly that rule fail; the live checks at the end read
`qa-execute.md` and `qa-bug-handoff.md`.
"""
from __future__ import annotations

import copy
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

r = importlib.import_module("craftflow_route_replay_qa_run")

FIXTURE = PLUGIN_ROOT / "tests" / "fixtures" / "qa-happy-path.json"
_passes = 0
_errors: list = []


def check(name: str, cond: bool, reason: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {reason}")
        print(f"  FAIL: {name}: {reason}")


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def scenario(name: str) -> dict:
    return copy.deepcopy(next(sc for sc in fixture()["scenarios"] if sc["name"].startswith(name)))


def step(sc: dict, op: str, nth: int = 0) -> dict:
    return [s for s in sc["steps"] if s["op"] == op][nth]


def at(sc: dict, op: str, nth: int = 0) -> int:
    return [i for i, s in enumerate(sc["steps"]) if s["op"] == op][nth]


def drop(sc: dict, op: str, nth: int = 0) -> None:
    sc["steps"].pop(at(sc, op, nth))


def dispatch(sc: dict, phase: str) -> dict:
    return next(s for s in sc["steps"] if s["op"] == "dispatch" and s["phase"] == phase)


def broken(name: str, mutate: Callable[[dict], None], expectation: bool = False) -> bool:
    """The mutation makes the check fail. By default the failure must come from the rule under test, not from the scenario's
    `expected` block no longer matching (that comparison has its own controls, `expectation=True`)."""
    sc = scenario(name)
    before = r.sequence_problems(sc)
    mutate(sc)
    return before == [] and any(("fixture expectation:" in p) == expectation for p in r.sequence_problems(sc))


STD, PRB, DEF, MISS, DECL, NONI, INV, UNV, MRG = ("standard-clean", "probe-clean", "valid-fail-with-a-defect", "missing-input", "declined-offer",
                                                     "non-interactive", "invalid-contract", "unverified-debug-fix", "redispatch-merges")


def shape_controls() -> None:
    fx = fixture()
    check("shape: the shipped fixture is well formed", r.shape(fx) == [], str(r.shape(fx)))
    no_next = copy.deepcopy(fx)
    del no_next["expected"]["next_action"]
    check("shape: a fixture without expected.next_action is caught (the machine check would skip it silently)", r.shape(no_next) != [], "")
    for label, mut in (("workflow_type", lambda f: f.update(workflow_type="BUILD")), ("no scenarios", lambda f: f.update(scenarios=[])),
                       ("an unknown op", lambda f: f["scenarios"][0]["steps"].append({"op": "bogus"})),
                       ("a mistyped step", lambda f: f["scenarios"][0]["steps"][0].update(phase=1)),
                       ("an unknown variant", lambda f: f["scenarios"][0].update(variant="deep"))):
        bad = copy.deepcopy(fx)
        mut(bad)
        check(f"shape: {label} is caught", r.shape(bad) != [], "")
    for label, keep in (("every probe scenario", lambda sc: sc["variant"] != "probe"), ("every standard scenario", lambda sc: sc["variant"] != "standard"),
                        ("every JUST_GO scenario", lambda sc: not sc["just_go"]), ("every non-JUST_GO scenario", lambda sc: sc["just_go"])):
        thin = copy.deepcopy(fx)
        thin["scenarios"] = [sc for sc in thin["scenarios"] if keep(sc)]
        check(f"shape: a fixture without {label} is caught (scenario floor)", r.shape(thin) != [] and thin["scenarios"] != [], "")


def graph_controls() -> None:
    for sc in fixture()["scenarios"]:
        check(f"transcript: {sc['name']} is clean", r.sequence_problems(sc) == [], str(r.sequence_problems(sc)))
    check("graph: a standard run that skips plan review is caught", broken(STD, lambda sc: sc["steps"].pop(at(sc, "dispatch", 2))), "")
    check("graph: a probe run that adds plan review is caught", broken(PRB, lambda sc: sc["steps"].insert(
        at(sc, "dispatch", 2), {"op": "dispatch", "phase": "qa-plan-review", "cursor": "qa-plan-review"})), "")
    check("graph: execute before the build is caught", broken(STD, lambda sc: sc["steps"].insert(
        at(sc, "dispatch", 4), copy.deepcopy(step(sc, "dispatch", 7)))), "")
    check("graph: a phase_cursor that is not the dispatched token is caught", broken(STD, lambda sc: dispatch(sc, "qa-build").update(cursor="qa-plan")), "")
    check("graph: preflight before the approval is caught", broken(STD, lambda sc: sc["steps"].insert(at(sc, "approval"), step(sc, "dispatch", 3))), "")
    check("graph: an automatic approval outside JUST_GO is caught", broken(STD, lambda sc: step(sc, "approval").update(auto=True)), "")
    check("graph: a JUST_GO approval that is asked is caught", broken(PRB, lambda sc: step(sc, "approval").update(auto=False)), "")
    check("graph: a transcript that never reaches memory is caught", broken(STD, lambda sc: [drop(sc, "memory"), drop(sc, "memory_finalized"), drop(sc, "report")]), "")


def execute_controls() -> None:
    check("seed: the report copied at plan time is caught", broken(STD, lambda sc: sc["steps"].insert(
        1, {"op": "seed_report", "before": "qa-execute"})), "")
    check("seed: no report seed before execute is caught", broken(STD, lambda sc: drop(sc, "seed_report")), "")
    check("seed: a seed for another phase is caught", broken(STD, lambda sc: step(sc, "seed_report").update(before="qa-build")), "")
    check("task: a standard execute task not blocked on the reviews and the hunt is caught",
          broken(STD, lambda sc: step(sc, "create_task").update(blocked_by=["qa-build"])), "")
    check("task: a standard execute task missing one axis is caught",
          broken(STD, lambda sc: step(sc, "create_task").update(blocked_by=["qa-review:spec", "qa-hunt"])), "")
    check("task: a probe execute task blocked on reviews that never exist is caught",
          broken(PRB, lambda sc: step(sc, "create_task").update(blocked_by=["qa-review:spec", "qa-review:standards", "qa-hunt"])), "")
    check("verdict: an invalid contract without the failure stop is caught", broken(INV, lambda sc: drop(sc, "failure_gate")), "")
    check("verdict: the failure stop under another name is caught", broken(INV, lambda sc: step(sc, "failure_gate").update(gate="qa_failed")), "")
    check("verdict: a PASS with no report on disk that is called valid is caught", broken(INV, lambda sc: step(sc, "return").update(valid=True)), "")
    check("verdict: a memory task over an open failure stop is caught", broken(INV, lambda sc: sc["steps"].__setitem__(
        slice(at(sc, "retry"), at(sc, "retry", 0) + 4), [])), "")
    check("verdict: a valid FAIL raised as a failure stop is caught", broken(DEF, lambda sc: sc["steps"].insert(
        at(sc, "return") + 1, {"op": "failure_gate", "gate": "qa_executor_failed"})), "")
    check("verdict: a valid BLOCKED raised as a failure stop is caught", broken(DEF, lambda sc: (step(sc, "return").update(status="BLOCKED"), sc["steps"].insert(
        at(sc, "return") + 1, {"op": "failure_gate", "gate": "qa_executor_failed"}))), "")
    check("verdict: a retry with no failure stop is caught", broken(STD, lambda sc: sc["steps"].insert(at(sc, "return") + 1, {"op": "retry"})), "")
    check("verdict: a second execute dispatch without a retry is caught", broken(STD, lambda sc: sc["steps"].insert(
        at(sc, "return"), copy.deepcopy(step(sc, "dispatch", 7)))), "")
    check("verdict: a return for a phase that was not dispatched is caught", broken(STD, lambda sc: step(sc, "return").update(phase="re-qa-execute")), "")
    check("memory: the memory task before the topology write is caught", broken(STD, lambda sc: drop(sc, "topology_write")), "")
    check("memory: an unknown topology status is caught", broken(STD, lambda sc: step(sc, "topology_write").update(status="confirmed")), "")
    check("memory: memory_finalized with no memory task is caught", broken(STD, lambda sc: drop(sc, "memory")), "")
    check("memory: the report surfaced before finalization is caught", broken(STD, lambda sc: sc["steps"].insert(at(sc, "memory"), step(sc, "report"))), "")
    check("expectation: an expected value the transcript does not derive is caught", broken(DEF, lambda sc: sc["expected"].update(offers=0), True), "")
    for key in r.EXPECTED_KEYS:
        check(f"expectation: a scenario whose expected lacks `{key}` is caught", broken(DEF, lambda sc, k=key: sc["expected"].pop(k), True), "")


def handoff_controls() -> None:
    check("candidates: a missing-input candidate is caught", broken(DEF, lambda sc: step(sc, "return").update(candidates=["missing-input"])), "")
    check("candidates: a wrong-guess candidate is caught", broken(DEF, lambda sc: step(sc, "return").update(candidates=["defect", "wrong-guess"])), "")
    check("candidates: a defect candidate with no defect failure is caught", broken(DEF, lambda sc: step(sc, "return").update(failures=["wrong-guess"])), "")
    check("candidates: not persisted before memory is caught", broken(DEF, lambda sc: drop(sc, "persist_candidates")), "")
    check("candidates: persisting after the memory task is caught", broken(DEF, lambda sc: sc["steps"].insert(
        at(sc, "memory") + 1, sc["steps"].pop(at(sc, "persist_candidates")))), "")
    check("candidates: a wrong persisted count is caught", broken(DEF, lambda sc: step(sc, "persist_candidates").update(count=2)), "")
    check("offer: no offer for a defect is caught", broken(DECL, lambda sc: [drop(sc, "offer"), drop(sc, "answer"), drop(sc, "record")]), "")
    check("offer: an offer for a missing-input failure is caught", broken(MISS, lambda sc: sc["steps"].append(
        {"op": "offer", "via": "route-advisory", "asked": True})), "")
    check("offer: a second offer is caught", broken(DEF, lambda sc: sc["steps"].insert(at(sc, "offer") + 1, copy.deepcopy(step(sc, "offer")))), "")
    check("offer: a re-offer after a decline is caught", broken(DECL, lambda sc: sc["steps"].append(copy.deepcopy(step(sc, "offer")))), "")
    check("offer: a re-offer after a non-interactive decline is caught", broken(NONI, lambda sc: sc["steps"].append(copy.deepcopy(step(sc, "offer")))), "")
    check("offer: not asked under JUST_GO is caught", broken(DEF, lambda sc: step(sc, "offer").update(asked=False)), "")
    check("offer: through another channel is caught", broken(DEF, lambda sc: step(sc, "offer").update(via="auto")), "")
    check("offer: before memory_finalized is caught", broken(DEF, lambda sc: sc["steps"].insert(at(sc, "memory"), sc["steps"].pop(at(sc, "offer")))), "")
    check("record: a decline recorded as accept is caught", broken(DECL, lambda sc: step(sc, "record").update(kind="accept", reason=None)), "")
    check("record: a user decline with the non-interactive reason is caught", broken(DECL, lambda sc: step(sc, "record").update(reason="non_interactive")), "")
    check("record: a non-interactive answer recorded as a user decline is caught", broken(NONI, lambda sc: step(sc, "record").update(reason="user_declined")), "")
    check("handoff: a DEBUG child without a recorded accept is caught", broken(DEF, lambda sc: drop(sc, "record")), "")
    check("handoff: a DEBUG child minted after a decline is caught", broken(DECL, lambda sc: sc["steps"].append(
        {"op": "handoff", "target": "DEBUG", "input_kind": "bug-context", "accepted": True, "parent_started": False})), "")
    check("handoff: another target is caught", broken(DEF, lambda sc: step(sc, "handoff").update(target="BUILD")), "")
    check("handoff: a brief instead of the bug context is caught", broken(DEF, lambda sc: step(sc, "handoff").update(input_kind="brief")), "")
    check("handoff: a mint that the user did not accept is caught", broken(DEF, lambda sc: step(sc, "handoff").update(accepted=False)), "")
    check("handoff: a mint when the parent log already has handoff_started is caught (idempotency guard)",
          broken(DEF, lambda sc: step(sc, "handoff").update(parent_started=True)), "")
    check("handoff: a second DEBUG mint in one workflow is caught", broken(DEF, lambda sc: sc["steps"].insert(
        at(sc, "handoff") + 1, copy.deepcopy(step(sc, "handoff")))), "")
    check("handoff: a step without the parent_started guard field is a shape error",
          any("parent_started" in p for p in r.shape(dict(fixture(), scenarios=[dict(scenario(DEF), steps=[
              {"op": "handoff", "target": "DEBUG", "input_kind": "bug-context", "accepted": True}])])) ), "")


def merge_controls() -> None:
    """H5: candidates persist only after a valid return, merged by (phase, scenario, repro_command) across preflight and executor returns."""
    check("merge: the redispatch scenario is clean", r.sequence_problems(scenario(MRG)) == [], str(r.sequence_problems(scenario(MRG))))
    check("merge: the invalid return's candidates are never persisted (counting them is caught)",
          broken(MRG, lambda sc: step(sc, "persist_candidates").update(count=3)), "")
    check("merge: dropping the preflight candidates from the merged count is caught", broken(MRG, lambda sc: step(sc, "persist_candidates").update(count=1)), "")
    check("merge: a retried return repeating a key is one candidate, not two (a doubled count is caught)",
          broken(MRG, lambda sc: step(sc, "persist_candidates").update(count=3)), "")
    other = scenario(MRG)
    step(other, "return", 1).update(keys=["qa-execute|S-003 other|curl -s localhost/y"])
    check("merge: a retry returning a different candidate keeps the invalid return's out of the count (preflight + the valid one = 2)",
          r.sequence_problems(other) == [], str(r.sequence_problems(other)))
    check("merge: persisting right after the invalid return is caught", broken(MRG, lambda sc: sc["steps"].insert(
        at(sc, "failure_gate") + 1, {"op": "persist_candidates", "count": 2})), "")
    check("merge: keys that do not line up with the candidates are caught", broken(MRG, lambda sc: step(sc, "return", 1).update(keys=["a|b|c", "d|e|f"])), "")
    check("merge: a preflight return that was never dispatched is caught", broken(MRG, lambda sc: drop(sc, "dispatch", 2)), "")
    check("merge: an invalid preflight return merges nothing (counting it is caught)", broken(MRG, lambda sc: step(sc, "preflight_return").update(valid=False)), "")


def replace_controls() -> None:
    """H11 R2/R14: a valid return REPLACES its phase's stored candidates; a return is persisted once; a BLOCKED return's candidates are offered."""
    def preflight_twice(keys: list, count: int) -> dict:
        sc = scenario(MRG)
        sc["steps"].insert(at(sc, "preflight_return") + 1, {"op": "preflight_return", "valid": True, "keys": keys})
        step(sc, "persist_candidates").update(count=count)
        sc["expected"]["candidates"] = count
        return sc
    clean = preflight_twice([], 1)
    check("replace: a later clean valid return retires that phase's stale candidates", r.sequence_problems(clean) == [], str(r.sequence_problems(clean)))
    check("replace: counting the retired candidate is caught", broken(MRG, lambda sc: (sc["steps"].insert(
        at(sc, "preflight_return") + 1, {"op": "preflight_return", "valid": True, "keys": []}), sc["expected"].update(candidates=2))), "")
    reworded = preflight_twice(["qa-preflight|S-001 health|curl -s localhost:8080/healthz"], 2)
    check("replace: a reworded repro replaces the earlier candidate of its phase instead of doubling", r.sequence_problems(reworded) == [], str(r.sequence_problems(reworded)))
    check("replace: counting the reworded repro twice is caught", broken(MRG, lambda sc: (sc["steps"].insert(
        at(sc, "preflight_return") + 1, {"op": "preflight_return", "valid": True, "keys": ["qa-preflight|S-001 health|curl -s localhost:8080/healthz"]}),
        step(sc, "persist_candidates").update(count=3), sc["expected"].update(candidates=3))), "")
    run, seen = r.Run(scenario(MRG)), []
    for keys in (["qa-execute|S-002 a|cmd one"], ["qa-execute|S-002 a|cmd reworded"], []):
        run.awaiting = "qa-execute"
        run.op_return(0, {"op": "return", "phase": "qa-execute", "status": "FAIL", "valid": True, "report_on_disk": True,
                          "failures": ["defect"] if keys else [], "candidates": ["defect"] * len(keys), "keys": keys})
        seen.append(sorted(run.merged))
    check("replace: successive valid executor returns replace the executor's set (reworded repro, then a clean return)",
          seen == [["qa-execute|S-002 a|cmd one"], ["qa-execute|S-002 a|cmd reworded"], []], str(seen))
    check("persist: a second persist of the same return is caught", broken(DEF, lambda sc: sc["steps"].insert(
        at(sc, "persist_candidates") + 1, copy.deepcopy(step(sc, "persist_candidates")))), "")
    check("offer: candidates persisted from a BLOCKED return and never offered are caught", broken(DECL, lambda sc: (
        step(sc, "return").update(status="BLOCKED"), [drop(sc, "offer"), drop(sc, "answer"), drop(sc, "record")], sc["expected"].update(offers=0, declined=False))), "")


def rerun_controls() -> None:
    check("rerun: no automatic re-run after a verified fix is caught", broken(DEF, lambda sc: drop(sc, "rerun")), "")
    check("rerun: a re-run after an unverified fix is caught", broken(UNV, lambda sc: sc["steps"].append(copy.deepcopy(step(scenario(DEF), "rerun")))), "")
    check("rerun: a re-run before the DEBUG child finalized is caught", broken(DEF, lambda sc: step(sc, "debug_done").update(memory_finalized=False)), "")
    check("rerun: a re-run asked instead of automatic is caught", broken(DEF, lambda sc: step(sc, "rerun").update(auto=False)), "")
    check("rerun: no announce line is caught", broken(DEF, lambda sc: step(sc, "rerun").update(announce=0)), "")
    check("rerun: two announce lines are caught", broken(DEF, lambda sc: step(sc, "rerun").update(announce=2)), "")
    check("rerun: a re-run that loses --source-qa-wf is caught", broken(DEF, lambda sc: step(sc, "rerun").update(source_qa_wf=False)), "")
    check("rerun: a re-run that loses Denied reads is caught", broken(DEF, lambda sc: step(sc, "rerun").update(denied_reads=False)), "")
    check("rerun: a re-run in another phase is caught", broken(DEF, lambda sc: step(sc, "rerun").update(phase="qa-execute")), "")
    check("rerun: a re-run to another target is caught", broken(DEF, lambda sc: step(sc, "rerun").update(target="DEBUG")), "")
    check("rerun: reading qa-execute before qa-bug-handoff is caught", broken(DEF, lambda sc: step(sc, "rerun").update(reads=["qa-execute.md", "qa-bug-handoff.md"])), "")
    check("rerun: reading only qa-execute is caught", broken(DEF, lambda sc: step(sc, "rerun").update(reads=["qa-execute.md"])), "")
    check("rerun: a mint when the parent log already has handoff_started target QA with this source is caught (idempotency guard)",
          broken(DEF, lambda sc: step(sc, "rerun").update(parent_started=True)), "")
    check("rerun: a second re-run is caught", broken(DEF, lambda sc: sc["steps"].append(copy.deepcopy(step(sc, "rerun")))), "")


WIRED = (r.EXECUTE, r.HANDOFF, r.ROUTE_QA, r.WORKFLOW, r.PROTOCOL, r.DEBUG_WF) + tuple(r.REFS + n for n in r.STAGE_FILES)


def live_controls() -> None:
    texts = {r.EXECUTE: "\n".join(p for f, p in r.DOC_PINS if f == r.EXECUTE) + "\n", r.HANDOFF: "\n".join(p for f, p in r.DOC_PINS if f == r.HANDOFF) + "\n"}
    check("pins: a synthetic law with every pin is clean", r.pin_problems(texts.__getitem__) == [], str(r.pin_problems(texts.__getitem__)))
    for file, pin in r.DOC_PINS:
        mutated = dict(texts, **{file: texts[file].replace(pin, "", 1)})
        check(f"pin: dropping {pin!r} from {Path(file).name} is caught", any(repr(pin)[1:-1] in p for p in r.pin_problems(mutated.__getitem__)), "")
    stub = dict(texts, **{r.EXECUTE: "### qa-execute (pending)\n\nNot yet used in this release.\n"})
    check("pin: a stub file is caught", any("stub" in p for p in r.pin_problems(stub.__getitem__)), "")
    big = dict(texts, **{r.HANDOFF: texts[r.HANDOFF] + "x" * r.FILE_CAP})
    check("pin: an oversize file is caught", any("over" in p for p in r.pin_problems(big.__getitem__)), "")
    fenced = dict(texts, **{r.HANDOFF: texts[r.HANDOFF] + "start `debug-investigate` here\n"})
    check("pin: a backticked debug-investigate is caught", any("debug-investigate" in p for p in r.pin_problems(fenced.__getitem__)), "")
    live = r.check_run(fixture(), PLUGIN_ROOT)
    check("live: the shipped law and fixture pass every check", all(p == [] for _name, p in live), str([p for _n, p in live if p][:1])[:600])
    out = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_route_replay_check.py"), "--fixture", str(FIXTURE)],
                         capture_output=True, text=True)
    check("live: the replay CLI registers and passes qa-happy-path.json", out.returncode == 0 and "FAIL" not in out.stdout, out.stdout[-500:] + out.stderr[-300:])
    with tempfile.TemporaryDirectory() as tmp:
        copy_root = Path(tmp) / "craftflow"
        for rel in WIRED:
            (copy_root / rel).parent.mkdir(parents=True, exist_ok=True)
            (copy_root / rel).write_text("### stub (pending)\n\nNot yet used in this release.\n", encoding="utf-8")
        hollow = r.check_run(fixture(), copy_root)
        check("live: a hollow law (stub files) fails the pin check", any(p for name, p in hollow if "doc pins" in name), "")
        check("live: a hollow law (stub files) fails the wiring check", any(p for name, p in hollow if "wiring" in name), "")


def wiring_controls() -> None:
    live = {rel: (PLUGIN_ROOT / rel).read_text(encoding="utf-8") for rel in WIRED}
    check("wiring: the shipped files are clean", r.wiring_problems(live.__getitem__) == [], str(r.wiring_problems(live.__getitem__)))

    def caught(rel: str, old: str, new: str, needle: str, every: bool = False) -> bool:
        assert old in live[rel], f"the control needs {old!r} in {rel}"
        mutated = dict(live, **{rel: live[rel].replace(old, new, -1 if every else 1)})
        return any(needle in p for p in r.wiring_problems(mutated.__getitem__))

    for heading in r.ROUTE_HEADINGS:
        check(f"wiring: dropping {heading!r} from route-qa.md is caught", caught(r.ROUTE_QA, heading + "\n", "### x\n", heading), "")
    for heading in r.WORKFLOW_HEADINGS:
        check(f"wiring: dropping {heading!r} from qa-workflow.md is caught", caught(r.WORKFLOW, heading + "\n", "### x\n", heading), "")
    for text in r.NONINTERACTIVE:
        check(f"wiring: dropping {text!r} from the non-interactive rule is caught", caught(r.ROUTE_QA, text, "x", "non-interactive rule", every=True), "")
    check("wiring: dropping the halting-gate rule from route-qa.md is caught", caught(r.ROUTE_QA, r.HALT_RULE, "x", "halting-gate rule"), "")
    check("wiring: dropping the non-interactive disposition of the sources question is caught",
          caught(r.REFS + "qa-research.md", "On a non-interactive host (`_shared/route-qa.md` `### QA gates and JUST_GO`) ask nothing", "x", "qa-research.md"), "")
    check("wiring: dropping the non-interactive disposition of the quarantine question is caught",
          caught(r.REFS + "qa-research.md", "On a non-interactive host ask nothing: state the assumption that nothing is quarantined", "x", "qa-research.md"), "")
    check("wiring: dropping the non-interactive disposition of the repo-set confirmation is caught",
          caught(r.REFS + "qa-research.md", "On a non-interactive host the confirmation takes the measured set", "x", "qa-research.md"), "")
    check("wiring: dropping the topology-proposal disposition of qa-plan.md is caught",
          caught(r.REFS + "qa-plan.md", r.PLAN_ASSUMES[0], "x", "qa-plan.md"), "")
    check("wiring: dropping the test-target clause (a request the code lacks is no contradiction) is caught",
          caught(r.REFS + "qa-research.md", "is a test target, expected to fail as a defect", "x", "qa-research.md"), "")
    for gate in r.HALTING_GATES:
        check(f"wiring: the halting-gate rule names {gate}", gate in r.halt_rule_text(live[r.ROUTE_QA]), "")
    for gate in ("qa_grant_needed", "qa_test_plan_approval", "qa-human-checkpoint", "qa-grant-cap-*"):
        check(f"wiring: the halting-gate rule covers {gate}", gate in r.HALTING_GATES, "")
    check("wiring: dropping the early end-the-run rule from QA preparation is caught", caught(r.ROUTE_QA, r.EARLY_RULE, "x", "early rule"), "")
    check("wiring: dropping the QA-versus-BUILD prohibition from QA preparation is caught", caught(r.ROUTE_QA, r.NO_ROUTE_QUESTION, "x", "QA-versus-BUILD"), "")
    check("wiring: dropping the effort rule from QA preparation is caught", caught(r.ROUTE_QA, r.EFFORT_RULE, "x", "sets the effort"), "")
    check("wiring: the early rule sits in QA preparation, before the gates", live[r.ROUTE_QA].find(r.EARLY_RULE) < live[r.ROUTE_QA].find("### QA scope"), "")
    check("wiring: a dormant announce in route-qa.md is caught", caught(r.ROUTE_QA, "### QA preparation\n", "### QA preparation\n\nNot yet available; pending\n", "dormant"), "")
    check("wiring: a dormant stub in qa-workflow.md is caught", caught(r.WORKFLOW, "### QA start\n", "### QA start (pending\n", "dormant"), "")
    check("wiring: a missing phase token is caught", caught(r.ROUTE_QA, "`re-qa-execute`", "`re-qa-exec`", "re-qa-execute", every=True), "")
    check("wiring: a failure class dropped from the vocabulary is caught", caught(r.ROUTE_QA, "`wrong-guess`", "wrong", "wrong-guess", every=True), "")
    check("wiring: the stage files out of order are caught",
          caught(r.WORKFLOW, "`references/qa-execute.md`: `qa-execute`", "`references/qa-bug-handoff.md`: `qa-execute`", "stage files"), "")
    check("wiring: an unmapped dispatcher row is caught",
          caught(r.PROTOCOL, "| `qa-execute`, `re-qa-execute` | `craftflow:qa-executor` |", "| `qa-execute`, `re-qa-execute` | `craftflow:component-builder` |", "dispatcher row"), "")
    check("wiring: a missing scaffold line is caught", caught(r.PROTOCOL, "- `## QA Bug Context` (built", "- `## QA Context` (built", "scaffold line"), "")
    check("wiring: a DEBUG line over 200 B is caught", caught(r.DEBUG_WF, "runs the QA re-run.", "runs the QA re-run." + " x" * 100, "<= 200 B"), "")
    check("wiring: a missing DEBUG line is caught", caught(r.DEBUG_WF, "## QA Bug Context", "## QA Bug", "<= 200 B"), "")
    check("wiring: an oversize route file is caught",
          any("over" in p for p in r.wiring_problems(dict(live, **{r.ROUTE_QA: live[r.ROUTE_QA] + "x" * r.FILE_CAP}).__getitem__)), "")


def main() -> int:
    for fn in (shape_controls, graph_controls, execute_controls, handoff_controls, merge_controls, replace_controls, rerun_controls, live_controls, wiring_controls):
        print(f"[{fn.__name__}]")
        fn()
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
