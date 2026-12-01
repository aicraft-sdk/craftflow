#!/usr/bin/env python3
"""H9: the QA grants and preflight replay checks go RED on a hollow or reverted law (controls for craftflow_route_replay_qa_grants.py).

Run: python3 tests/fixtures/test_route_replay_qa_grants.py   (non-zero exit on any FAIL)
Each transcript rule has an in-memory mutation control that makes it fail; the live checks at the end read
`qa-preflight-and-grants.md`.
"""
from __future__ import annotations

import copy
import importlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Callable

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

g = importlib.import_module("craftflow_route_replay_qa_grants")
qa = importlib.import_module("craftflow_route_replay_qa")

FIXTURE = PLUGIN_ROOT / "tests" / "fixtures" / "qa-planning-replay.json"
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
    return copy.deepcopy(next(sc for sc in fixture()["grants"] if sc["name"].startswith(name)))


def step(sc: dict, op: str, nth: int = 0) -> dict:
    return [s for s in sc["steps"] if s["op"] == op][nth]


def drop(sc: dict, op: str, nth: int = 0) -> None:
    sc["steps"].pop([i for i, s in enumerate(sc["steps"]) if s["op"] == op][nth])


def broken(name: str, mutate: Callable[[dict], None], expectation: bool = False) -> bool:
    """The mutation makes the check fail. By default the failure must come from the rule under test, not from the
    scenario's `expected` block no longer matching (that comparison has its own controls, `expectation=True`)."""
    sc = scenario(name)
    fn = g.negotiation_problems if sc["kind"] == "negotiation" else g.gate_problems
    before = fn(sc)
    mutate(sc)
    return before == [] and any(("fixture expectation:" in p) == expectation for p in fn(sc))


def shape_controls() -> None:
    grants = fixture()["grants"]
    check("shape: the shipped grants list is well formed", g.shape(grants) == [], str(g.shape(grants)))
    check("shape: a fixture without a grants list is caught", g.shape(None) != [], "")
    for label, keep in (("every gate scenario", lambda sc: sc["kind"] != "gate"),
                        ("every negotiation scenario", lambda sc: sc["kind"] != "negotiation"),
                        ("every non-interactive scenario", lambda sc: sc["interactive"]),
                        ("every JUST_GO negotiation", lambda sc: not (sc["kind"] == "negotiation" and sc["just_go"])),
                        ("every manual negotiation", lambda sc: not (sc["kind"] == "negotiation" and not sc["just_go"]))):
        thin = [sc for sc in copy.deepcopy(grants) if keep(sc)]
        check(f"shape: a fixture without {label} is caught (scenario floor)", g.shape(thin) != [] and thin != [], "")
    bad = copy.deepcopy(grants)
    bad[0]["steps"].append({"op": "bogus"})
    check("shape: an unknown op is caught", g.shape(bad) != [], "")
    bad = copy.deepcopy(grants)
    bad[0]["steps"][0]["needed"] = "db_access"
    check("shape: a mistyped step is caught", g.shape(bad) != [], "")
    wired = copy.deepcopy(fixture())
    del wired["grants"]
    check("shape: the QA fixture shape check requires the grants list", qa.shape(wired) != [], "")


def negotiation_controls() -> None:
    for sc in fixture()["grants"]:
        fn = g.negotiation_problems if sc["kind"] == "negotiation" else g.gate_problems
        check(f"transcript: {sc['name']} is clean", fn(sc) == [], str(fn(sc)))
    none, jg, hand, ni = "negotiation-no-needed", "negotiation-just-go-still", "negotiation-manual", "negotiation-non-interactive-host"
    check("negotiation: a question when no grant is needed is caught",
          broken(none, lambda sc: sc["steps"].insert(1, {"op": "question", "gate": "qa_negotiation"})), "")
    def unasked(sc: dict) -> None:
        drop(sc, "question")
        drop(sc, "answer")
        step(sc, "record")["grants"].update(package_install="ask")

    check("negotiation: a needed grant that is never asked is caught", broken(jg, unasked), "")
    check("negotiation: JUST_GO recording the proposed grant as granted without asking is caught",
          broken(jg, lambda sc: (drop(sc, "question"), drop(sc, "answer"))), "")
    check("negotiation: a second question is caught",
          broken(hand, lambda sc: sc["steps"].insert(2, {"op": "question", "gate": "qa_negotiation"})), "")
    check("negotiation: a granted grant that no answer granted is caught",
          broken(hand, lambda sc: step(sc, "record")["grants"].update(service_start="granted")), "")
    check("negotiation: a grant nothing needed recorded as granted is caught",
          broken(jg, lambda sc: step(sc, "record")["grants"].update(mcp_servers="granted")), "")
    check("negotiation: an unneeded grant recorded denied instead of ask is caught",
          broken(hand, lambda sc: step(sc, "record")["grants"].update(mcp_servers="denied")), "")
    check("negotiation: a record missing a grant is caught", broken(none, lambda sc: step(sc, "record")["grants"].pop("db_access")), "")
    check("negotiation: an unknown grant state is caught", broken(none, lambda sc: step(sc, "record")["grants"].update(db_access="maybe")), "")
    check("negotiation: a grant recorded denied although nothing was answered is caught",
          broken(ni, lambda sc: step(sc, "record")["grants"].update(service_start="denied")), "")
    check("negotiation: a question on a non-interactive host is caught",
          broken(ni, lambda sc: (drop(sc, "decline"), sc["steps"].insert(1, {"op": "question", "gate": "qa_negotiation"}))), "")
    check("negotiation: a non-interactive host that records no decline is caught", broken(ni, lambda sc: drop(sc, "decline")), "")
    check("negotiation: a decline with an unknown detail is caught", broken(ni, lambda sc: step(sc, "decline").update(detail="shrug")), "")
    check("negotiation: a decline reason other than non_interactive is caught", broken(ni, lambda sc: step(sc, "decline").update(reason="user_declined")), "")
    check("negotiation: the run policy recorded without a question is caught", broken(none, lambda sc: step(sc, "record").update(approval="run")), "")
    check("negotiation: no negotiation_recorded event is caught", broken(none, lambda sc: drop(sc, "event")), "")
    check("negotiation: two negotiation_recorded events are caught",
          broken(none, lambda sc: sc["steps"].append({"op": "event", "name": "negotiation_recorded"})), "")
    check("negotiation: an event before the record is caught",
          broken(none, lambda sc: sc["steps"].insert(0, {"op": "event", "name": "negotiation_recorded"})), "")
    check("negotiation: an expected value the transcript does not derive is caught", broken(hand, lambda sc: sc["expected"].update(questions=2), True), "")
    check("negotiation: an expected decline the transcript does not derive is caught",
          broken(ni, lambda sc: sc["expected"].update(declined=None), True), "")
    check("negotiation: a transcript that never records is caught", broken(none, lambda sc: drop(sc, "record")), "")


def gate_controls() -> None:
    ok, once, cap, build = "preflight-passes", "preflight-blocked-once", "preflight-third", "build-grant-gate"
    check("gate: phase_cursor not set before the dispatch is caught", broken(ok, lambda sc: drop(sc, "cursor")), "")
    check("gate: a cursor set to another phase is caught", broken(ok, lambda sc: step(sc, "cursor").update(value="qa")), "")
    check("gate: a preflight return stored in the harness builder slot is caught",
          broken(ok, lambda sc: step(sc, "persist").update(key="results.qa_harness_builder")), "")
    check("gate: a build return stored in the preflight slot is caught",
          broken(build, lambda sc: step(sc, "persist", 0).update(key="results.qa_preflight")), "")
    check("gate: two questions for one BLOCKED return are caught",
          broken(once, lambda sc: sc["steps"].insert(7, {"op": "question", "gate": "qa_preflight_human_prerequisites",
                                                         "covers": ["currency", "grants", "prerequisites"]})), "")
    check("gate: a question that omits the currency gate is caught",
          broken(once, lambda sc: step(sc, "question").update(covers=["grants", "prerequisites"])), "")
    check("gate: a question that omits the folded grants is caught",
          broken(once, lambda sc: step(sc, "question").update(covers=["currency", "prerequisites"])), "")
    check("gate: a question under the wrong gate is caught",
          broken(once, lambda sc: step(sc, "question").update(gate="qa_grant_needed")), "")
    check("gate: a missing pending_gate is caught", broken(once, lambda sc: drop(sc, "gate")), "")
    check("gate: a missing preflight_blocked event is caught", broken(once, lambda sc: sc["steps"].remove(
        next(s for s in sc["steps"] if s.get("name") == "preflight_blocked"))), "")
    check("gate: a missing grant_requested event is caught", broken(once, lambda sc: sc["steps"].remove(
        next(s for s in sc["steps"] if s.get("name") == "grant_requested"))), "")
    check("gate: a grants-only return under the preflight gate is caught",
          broken(build, lambda sc: (step(sc, "gate").update(pending_gate="qa_preflight_human_prerequisites"),
                                    step(sc, "question").update(gate="qa_preflight_human_prerequisites"))), "")
    check("gate: a re-dispatch before the answer is caught", broken(once, lambda sc: drop(sc, "answer")), "")
    check("gate: a question for a PASS return is caught",
          broken(ok, lambda sc: sc["steps"].insert(3, {"op": "question", "gate": "qa_grant_needed", "covers": ["grants"]})), "")
    check("gate: a BLOCKED return with no list is caught", broken(once, lambda sc: step(sc, "return", 0).update(prereqs=0, currency=0, grants=0)), "")
    check("gate: unblocking on a BLOCKED return is caught",
          broken(ok, lambda sc: step(sc, "return").update(status="BLOCKED", prereqs=1)), "")
    blocked_build = [{"op": "dispatch", "phase": "qa-build"},
                     {"op": "return", "phase": "qa-build", "status": "BLOCKED", "prereqs": 0, "currency": 0, "grants": 1},
                     {"op": "persist", "key": "results.qa_harness_builder"}, {"op": "event", "name": "grant_requested"},
                     {"op": "gate", "pending_gate": "qa_grant_needed"},
                     {"op": "question", "gate": "qa_grant_needed", "covers": ["grants"]}, {"op": "answer"}]
    check("cap: a fourth qa-build dispatch is caught (2 re-dispatches per phase)",
          broken(build, lambda sc: sc["steps"].__setitem__(slice(0, 7), blocked_build * 3)), "")
    check("cap: the preflight cap stop on a qa-build return is caught",
          broken(build, lambda sc: sc["steps"].__setitem__(slice(None), blocked_build * 2 + blocked_build[:3] + [
              {"op": "stop", "gate": "qa_preflight_blocked_cap"}])), "")
    check("cap: a third qa-build dispatch is allowed",
          not broken(build, lambda sc: sc["steps"].__setitem__(slice(0, 7), blocked_build * 2)), "")
    check("cap: a third BLOCKED return that raises a question instead of the stop is caught",
          broken(cap, lambda sc: (sc["steps"].pop(), sc["steps"].extend([{"op": "gate", "pending_gate": "qa_preflight_human_prerequisites"},
                                                                         {"op": "question", "gate": "qa_preflight_human_prerequisites",
                                                                          "covers": ["prerequisites"]}]))), "")
    check("cap: a question followed by the stop on the third BLOCKED return is caught",
          broken(cap, lambda sc: sc["steps"].__setitem__(slice(-1, -1), [
              {"op": "event", "name": "preflight_blocked"}, {"op": "gate", "pending_gate": "qa_preflight_human_prerequisites"},
              {"op": "question", "gate": "qa_preflight_human_prerequisites", "covers": ["prerequisites"]}])), "")
    check("cap: a third BLOCKED return with no stop is caught", broken(cap, lambda sc: drop(sc, "stop")), "")
    check("cap: the stop under another name is caught", broken(cap, lambda sc: step(sc, "stop").update(gate="qa_grant_needed")), "")
    check("cap: a stop on the second BLOCKED return is caught",
          broken(once, lambda sc: (sc["steps"].__setitem__(slice(8, None), [{"op": "stop", "gate": "qa_preflight_blocked_cap"}]))), "")
    check("gate: an expected stop the transcript does not derive is caught", broken(cap, lambda sc: sc["expected"].update(stop=None), True), "")
    check("gate: an expected question count the transcript does not derive is caught", broken(once, lambda sc: sc["expected"].update(questions=0), True), "")
    rep = "build-repeated"
    check("repeat: a question after a repeated-grant request is caught",
          broken(rep, lambda sc: sc["steps"].insert(3, {"op": "question", "gate": "qa_grant_needed", "covers": ["grants"]})), "")
    check("repeat: a re-dispatch after a repeated-grant request is caught",
          broken(rep, lambda sc: sc["steps"].insert(3, {"op": "dispatch", "phase": "qa-build"})), "")
    check("repeat: a wrong pending_gate is caught", broken(rep, lambda sc: step(sc, "failure").update(pending_gate="qa_grant_needed")), "")
    check("repeat: a missing failure_stop_gate event is caught", broken(rep, lambda sc: step(sc, "failure").update(event="grant_requested")), "")
    check("repeat: a repeated request that never reaches the failure gate is caught", broken(rep, lambda sc: drop(sc, "failure")), "")
    check("repeat: a failure gate for a first-time grant request is caught",
          broken(build, lambda sc: sc["steps"].insert(3, {"op": "failure", "event": "failure_stop_gate", "pending_gate": "qa_harness_builder_failed"})), "")
    check("gate: a transcript that neither unblocks nor stops is caught", broken(ok, lambda sc: sc["steps"].pop()), "")
    check("gate: steps after the transcript ended are caught", broken(ok, lambda sc: sc["steps"].append({"op": "answer"})), "")


def pin_controls() -> None:
    texts = {g.PREFLIGHT: "\n".join(g.DOC_PINS) + "\n"}
    check("pins: a synthetic law with every pin is clean", g.pin_problems(texts.__getitem__) == [], str(g.pin_problems(texts.__getitem__)))
    for pin in g.DOC_PINS:
        mutated = {g.PREFLIGHT: texts[g.PREFLIGHT].replace(pin, "", 1)}
        check(f"pin: dropping {pin!r} is caught", any(repr(pin)[1:-1] in p for p in g.pin_problems(mutated.__getitem__)), "")
    stub = {g.PREFLIGHT: "### qa-preflight-and-grants (pending)\n\nNot yet used in this release.\n"}
    check("pin: a stub file is caught", any("stub" in p for p in g.pin_problems(stub.__getitem__)), "")
    big = {g.PREFLIGHT: texts[g.PREFLIGHT] + "x" * g.FILE_CAP}
    check("pin: an oversize file is caught", any("over" in p for p in g.pin_problems(big.__getitem__)), "")


def cap_controls() -> None:
    law = (PLUGIN_ROOT / g.PREFLIGHT).read_text(encoding="utf-8")
    check("cap: the preflight cap is read from its own sentence in the law", g.dispatch_cap(law) == 2, str(g.dispatch_cap(law)))
    check("cap: a law with no cap sentence yields no cap", g.dispatch_cap("no cap here") is None, "")
    nine = law.replace("**Cap: 2 re-dispatches, then the `human_action` stop", "**Cap: 9 re-dispatches, then the `human_action` stop", 1)
    check("cap: a second conflicting preflight Cap sentence yields no cap",
          g.dispatch_cap(law + "\n**Cap: 9 re-dispatches, then the `human_action` stop\n") is None, "")
    check("cap: a Cap 0 preflight sentence yields no cap", g.dispatch_cap(law.replace("**Cap: 2 re-dispatches, then", "**Cap: 0 re-dispatches, then", 1)) is None, "")
    check("cap: two grant-gate cap sentences are a problem", g.cap_problems(lambda rel: law + "\n**Cap: 9 re-dispatches per phase, x\n") != [], "")
    check("cap: the control edit changed the law", nine != law, "")
    check("cap: the preflight cap extracted from a Cap 9 law is 9", g.dispatch_cap(nine) == 9, str(g.dispatch_cap(nine)))
    results = g.check_grants(fixture(), lambda rel: nine)
    check("cap: changing the law to Cap 9 re-dispatches fails the replay", any(problems for name, problems in results if "gate" in name), "")
    clean = g.check_grants(fixture(), lambda rel: law)
    check("cap: the live law replays clean", all(not problems for name, problems in clean if "gate" in name), str(clean))
    gate_sc = scenario("preflight-third")
    check("cap: the cap-stop transcript fails against a cap of 9", g.gate_problems(gate_sc, cap=9) != [], "")
    grant_gate = law.replace("**Cap: 2 re-dispatches per phase,", "**Cap: 9 re-dispatches per phase,", 1)
    check("cap: the grant-gate cap sentence must agree with the preflight cap",
          g.cap_problems(lambda rel: grant_gate) != [] and g.cap_problems(lambda rel: law) == [], str(g.cap_problems(lambda rel: grant_gate)))


def live_checks() -> None:
    sys.stdout.flush()
    live = g.pin_problems(g.read_root(PLUGIN_ROOT))
    check("live: every grants and preflight pin holds and the file is not a stub", live == [], "; ".join(live[:4]) + (" ..." if len(live) > 4 else ""))
    proc = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_route_replay_check.py"), "--fixture", str(FIXTURE)],
                          capture_output=True, text=True)
    check("live: craftflow_route_replay_check.py exits 0 on the QA planning fixture", proc.returncode == 0,
          proc.stdout.strip().splitlines()[-1] if proc.stdout else proc.stderr)


def main() -> int:
    for fn in (shape_controls, negotiation_controls, gate_controls, pin_controls, cap_controls, live_checks):
        print(f"\n[{fn.__name__}]")
        fn()
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
