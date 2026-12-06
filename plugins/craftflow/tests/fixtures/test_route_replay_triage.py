#!/usr/bin/env python3
"""H7: the TRIAGE replay checks go RED on a hollow or reverted law (controls for craftflow_route_replay_triage.py).

Run: python3 tests/fixtures/test_route_replay_triage.py   (non-zero exit on any FAIL)
Every transcript rule of the replay oracle has a named failure message and a control that asserts that message; the oracle models
phase state (grilling, the open gate) and prior-event state (a question asked, an offer made) in every arm, so each arm has a control.
Then one in-memory mutation per doc pin, per Cursor gate row and per registry rule, and mutated copies of the plugin tree: each
mutation must turn the named replay check RED while an untouched copy passes.
"""
from __future__ import annotations

import copy
import shutil
import sys
from typing import Any, Callable

from triage_replay_testlib import (
    PLUGIN_ROOT, ALREADY, BUGWF, CAP, CAP_END, DEBUGGER, DECLINED, FAIL_END, FAIL_RETRY, FINAL_FAIL, FINAL_RETRY, GRILL, INFO, KEPT, NODESIGN,
    POSTCAP, READY, READY_HUMAN, REJ, ROUTE, STOP, WONT, _raises, agent_after, agent_step, check, fixture, idx, named, report,
    scenario, step, tmp_root, tri, tri_seq)


def literal_controls() -> None:
    out = tri.contract_outcome

    def a(**kw: Any) -> dict:
        return {"op": "agent", "pass": 1, "status": "TRIAGED", "category": "enhancement", "state": "ready-for-agent", "verification": "confirmed",
                "needs_grilling": False, "brief": "valid", "brief_exists": True, "questions": 0, "reason": None, "outcome": "ok", **kw}

    check("rule: a ready-for-agent enhancement with its brief on disk is ok", out(a()) == "ok", out(a()))
    check("rule: a missing brief file is an agent failure", out(a(brief_exists=False)) == tri.FAILED, "")
    check("rule: a BRIEF_PATH outside .craftflow/triage is an agent failure", out(a(brief="outside")) == tri.FAILED, "")
    check("rule: ready-for-agent with no BRIEF_PATH is an agent failure", out(a(brief="none", brief_exists=False)) == tri.FAILED, "")
    check("rule: a NEEDS_INFO with no questions is an agent failure",
          out(a(status="NEEDS_INFO", state="needs-info", verification="insufficient-detail", brief="none", brief_exists=False)) == tri.FAILED, "")
    check("rule: a NEEDS_INFO with a question is ok",
          out(a(status="NEEDS_INFO", state="needs-info", verification="insufficient-detail", brief="none", brief_exists=False, questions=1)) == "ok", "")
    check("rule: a ready-for-agent bug that did not reproduce is an agent failure", out(a(category="bug", verification="failed")) == tri.FAILED, "")
    check("rule: a WONTFIX with no reason is an agent failure",
          out(a(status="WONTFIX", state="wontfix", brief="none", brief_exists=False)) == tri.FAILED, "")
    check("rule: a grilling result with a question and no brief is ok",
          out(a(state="ready-for-human", needs_grilling=True, brief="none", brief_exists=False, questions=1)) == "ok", "")
    check("rule: a grilling result with no question is an agent failure",
          out(a(state="ready-for-human", needs_grilling=True, brief="none", brief_exists=False)) == tri.FAILED, "")
    check("rule: an unknown status is an agent failure", out(a(status="DONE")) == tri.FAILED, "")
    def rej(**kw: Any) -> bool:
        return tri.rejected_enhancement(a(status="WONTFIX", **kw))

    check("record rule: a rejected enhancement is recorded", rej(reason="out of scope: no floats"), "")
    check("record rule: an already-implemented enhancement is not", not rej(reason="already-implemented: calc/core.py"), "")
    check("record rule: a duplicate is not", not rej(reason="duplicate: #9"), "")
    check("record rule: a prior-rejection match is not", not rej(reason="prior-rejection: .out-of-scope/floats.md"), "")
    check("record rule: a bug is not", not rej(category="bug", reason="out of scope"), "")
    check("record rule: a TRIAGED result is not", not tri.rejected_enhancement(a()), "")

    base = "needs-info-pauses"
    named(base, lambda sc: step(sc, "announce").update(text="-> BUILD workflow (signals: x)"), "the first step must announce", "transcript: a wrong announce is caught")
    named(base, lambda sc: step(sc, "mint").update(phase="build"), "the second step must mint TRIAGE with phase triage", "transcript: a wrong mint phase is caught")
    named(base, lambda sc: sc["steps"].insert(idx(sc, "pass_dispatched"), {"op": "mint", "workflow_type": "TRIAGE", "phase": "triage"}),
          "a second mint", "transcript: a second mint for the second pass is caught")
    named(base, lambda sc: step(sc, "pass_dispatched").update(same_workflow=False), "on a new workflow", "transcript: a second pass on a new workflow is caught")

    # JUST_GO still pauses: the pause is required in every mode (the base scenario is JUST_GO)
    check("JUST_GO: the NEEDS_INFO scenario is a JUST_GO scenario", scenario(base)["just_go"] is True, "")
    named(base, lambda sc: sc["steps"].remove(step(sc, "gate")), "obliges the router to pause at needs_info", "JUST_GO: a NEEDS_INFO that does not pause is caught")
    named(WONT, lambda sc: sc["steps"].remove(step(sc, "gate")), "obliges the router to pause at wontfix_confirm",
          "JUST_GO: a WONTFIX that does not pause for confirmation is caught")
    named(GRILL, lambda sc: sc["steps"].remove(step(sc, "gate")), "obliges the router to pause at needs_grilling", "a NEEDS_GRILLING that skips its gate is caught")
    named(base, lambda sc: step(sc, "gate").update(pending_gate="wontfix_confirm"), "obliges needs_info, the router set wontfix_confirm",
          "transcript: the wrong gate for a NEEDS_INFO is caught")
    named(READY, lambda sc: sc["steps"].insert(idx(sc, "status"), {"op": "gate", "pending_gate": "needs_info"}), "a TRIAGED result is terminal",
          "transcript: a gate after a TRIAGED result is caught")
    named(READY, lambda sc: sc["steps"].insert(idx(sc, "agent") + 1, {"op": "gate", "pending_gate": "needs_info"}), "a TRIAGED result is terminal",
          "transcript: a TRIAGED result not followed by its status is caught")
    named(READY, lambda sc: sc["steps"].insert(2, {"op": "gate", "pending_gate": "needs_info"}), "with no agent result asking for it",
          "transcript: a gate with no agent result is caught")

    # prior-event state: an answer needs its question (or grill) in EVERY arm
    for label, prefix, gate in (("needs_info", base, "needs_info"), ("wontfix_confirm", WONT, "wontfix_confirm"),
                                ("triage_grill_cap", CAP, "triage_grill_cap"), ("triage_agent_failed", FAIL_END, "triage_agent_failed")):
        def drop_question(sc: dict, gate: str = gate) -> None:
            sc["steps"].remove(next(s for s in sc["steps"] if s["op"] == "question" and s["gate"] == gate))
        named(prefix, drop_question, "is followed by its question", f"answer: a {label} gate with no question step is caught (gate not followed by a question)")

    def answer_without_ask(prefix: str, gate: str, label: str) -> None:
        def mutate(sc: dict) -> None:
            q = next(s for s in sc["steps"] if s["op"] == "question" and s["gate"] == gate)
            sc["steps"][sc["steps"].index(q)] = {"op": "memory_task_created"}  # not a question: the gate's ask never happened
        sc = scenario(prefix)
        mutate(sc)
        got = tri.sequence_problems(sc)
        check(f"answer: a {label} answer with no question asked is a named failure",
              any("with no question asked since the gate was set" in p or "is followed by its question" in p for p in got), str(got))

    for label, prefix, gate in (("needs_info", base, "needs_info"), ("wontfix_confirm", WONT, "wontfix_confirm"),
                                ("triage_grill_cap", CAP, "triage_grill_cap"), ("triage_agent_failed", FAIL_END, "triage_agent_failed")):
        answer_without_ask(prefix, gate, label)
    # the asked flag itself: a question for a different gate does not count as the asked question of this gate
    named(base, lambda sc: step(sc, "question").update(gate="wontfix_confirm"), "a question for wontfix_confirm while 'needs_info' is pending",
          "question: a question for another gate is caught")
    named(GRILL, lambda sc: sc["steps"].insert(idx(sc, "grill"), {"op": "question", "gate": "needs_grilling", "text": "x"}),
          "needs_grilling is asked by the grill", "question: a question step at needs_grilling is caught")
    named(GRILL, lambda sc: sc["steps"].remove(step(sc, "grill")), "is followed by its question (or the grill", "grill: a needs_grilling gate with no grill step is caught")
    named(GRILL, lambda sc: step(sc, "grill").update(pending_gate="candidate_choice"), "the grill runs with the gate needs_grilling kept",
          "grill: a grill that leaves the gate is caught")

    # grill arm: every reply is a grill answer (phase state), in normal and JUST_GO mode
    for label, kind, outcome in (("end", "end", "ended"), ("a yes", "yes", "confirmed"), ("an info reply", "info", "second_pass"),
                                 ("a domain answer", "domain_answer", "final_pass")):
        named(GRILL, lambda sc, k=kind, o=outcome: sc["steps"].insert(idx(sc, "design_saved"), {"op": "answer", "text": "x", "kind": k, "outcome": o}),
              "a reply while the grill runs is a grill answer", f"grill: {label} while the grill runs is a named failure (grill answer)")
    named(GRILL, lambda sc: sc["steps"].insert(idx(sc, "grill"), {"op": "answer", "text": "x", "kind": "grill_answer", "outcome": "grill_answer"}),
          "before the grill ran", "grill: an answer at needs_grilling before the grill is caught")
    named(GRILL, lambda sc: sc["steps"].remove(step(sc, "grill")), "design was saved with no grill", "grill: a design saved with no grill step is caught")
    named(GRILL, lambda sc: step(sc, "design_saved").update(path="design.md"), "must be docs/plans/YYYY-MM-DD-<slug>-design.md", "grill: a design outside docs/plans is caught")
    named(GRILL, lambda sc: step(sc, "design_saved").update(captured_in="design_file"), "captured in results.triage.design_file",
          "grill: a design captured elsewhere is caught")
    named(GRILL, lambda sc: sc["steps"].insert(idx(sc, "design_saved"), {"op": "status", "value": "completed", "state": "ready-for-agent"}),
          "a terminal status while", "grill: a terminal status while the grill runs is caught")
    named(GRILL, lambda sc: sc["steps"].insert(idx(sc, "design_saved"), {"op": "memory_task_created"}), "before a terminal status",
          "grill: memory while the grill runs is caught")
    named(GRILL, lambda sc: sc["steps"].remove(step(sc, "pass_dispatched")), "must dispatch the next phase:triage pass", "grill: no second pass after the design is caught")
    named(GRILL, lambda sc: step(sc, "pass_dispatched").update(requirements=["reporter_info"]), "the dispatch must be pass 2 with ['design_path']",
          "grill: a second pass without the design path is caught")
    named(GRILL, lambda sc: step(sc, "pass_dispatched").update(**{"pass": 3}), "the dispatch must be pass 2", "grill: a wrong pass number is caught")
    named(GRILL, lambda sc: step(sc, "agent", 1).update(**{"pass": 3}), "the agent ran pass 3, the next pass is 2", "transcript: an agent pass that is not the dispatched one is caught")
    named(GRILL, lambda sc: sc["steps"].remove(step(sc, "agent", 1)), "must run its agent next", "transcript: a dispatched pass whose agent never runs is caught")
    named(NODESIGN, lambda sc: sc["steps"].remove(step(sc, "grill_ended_without_design")), "a terminal status while needs_grilling is pending",
          "grill: a terminal status with the grill still running is caught")
    named(NODESIGN, lambda sc: sc["steps"].insert(idx(sc, "grill"), {"op": "grill_ended_without_design"}), "with no grill running",
          "grill: grill_ended_without_design before the grill is caught")
    named(NODESIGN, lambda sc: step(sc, "status").update(state="needs-info"), "the terminal status is ended/ready-for-human",
          "grill: a no-design grill that is not ready-for-human is caught")

    # needs_info arm: any reply other than end/stop is information, never re-asked or declined
    named(base, lambda sc: step(sc, "answer").update(outcome="re_ask"), "has outcome 'second_pass' under the law",
          "needs_info: a reporter reply re-asked instead of resumed is caught")
    named(base, lambda sc: step(sc, "answer").update(kind="other", outcome="re_ask"), "has no row at needs_info", "needs_info: an 'other' kind has no row (every reply is information)")
    named(base, lambda sc: sc["steps"].remove(step(sc, "pass_dispatched")), "must dispatch the next phase:triage pass", "needs_info: no second pass after the information is caught")
    named(base, lambda sc: step(sc, "pass_dispatched").update(requirements=["design_path"]), "the dispatch must be pass 2 with ['reporter_info']",
          "needs_info: a second pass without the reporter information is caught")
    named(STOP, lambda sc: step(sc, "answer").update(outcome="second_pass"), "has outcome 'ended' under the law", "needs_info: end recorded as a second pass is caught")
    named(STOP, lambda sc: step(sc, "status").update(state="ready-for-human"), "the terminal status is ended/needs-info",
          "needs_info: a stop that ends in another state is caught")
    named(STOP, lambda sc: step(sc, "status").update(value="completed"), "the terminal status is ended/needs-info", "needs_info: a stop recorded as completed is caught")

    # cap arm
    named(CAP, lambda sc: sc["steps"].remove(step(sc, "gate", 1)), "obliges the router to pause at triage_grill_cap", "cap: a second NEEDS_GRILLING with no cap gate is caught")
    named(CAP, lambda sc: step(sc, "gate", 1).update(pending_gate="needs_grilling"), "obliges triage_grill_cap, the router set needs_grilling",
          "cap: a third grill instead of the cap is caught")
    named(CAP, lambda sc: step(sc, "answer", 1).update(outcome="ended"), "has outcome 'final_pass' under the law", "cap: a domain answer recorded as an end is caught")
    named(CAP, lambda sc: step(sc, "pass_dispatched", 1).update(requirements=["design_path"]), "the dispatch must be pass 3 with ['domain_answer']",
          "cap: a final pass without the domain answer is caught")
    named(CAP, lambda sc: step(sc, "status").update(state="ready-for-agent"), "the terminal status is completed/ready-for-human",
          "cap: a final-pass state other than the agent's is caught")
    named(CAP_END, lambda sc: step(sc, "answer", 1).update(outcome="final_pass"), "has outcome 'ended' under the law", "cap: end recorded as a final pass is caught")
    named(CAP_END, lambda sc: step(sc, "status").update(state="needs-info"), "the terminal status is ended/ready-for-human", "cap: an ended cap that is not ready-for-human is caught")
    named(FINAL_FAIL, lambda sc: step(sc, "agent", 2).update(outcome="ok"), "the final pass may not grill again",
          "cap: a NEEDS_GRILLING answer to the final pass accepted as ok is caught (no third grill)")
    named(FINAL_FAIL, lambda sc: sc["steps"].remove(step(sc, "gate", 2)), "obliges the router to pause at triage_agent_failed",
          "cap: a final-pass NEEDS_GRILLING with no failure stop is caught")

    # wontfix arm
    named(WONT, lambda sc: step(sc, "answer").update(outcome="declined"), "has outcome 'confirmed' under the law", "wontfix: yes recorded as declined is caught")
    named(WONT, lambda sc: sc["steps"].remove(step(sc, "out_of_scope_written")), "ends with no .out-of-scope/ record",
          "wontfix: a confirmed rejected enhancement with no router-written record is caught")
    named(WONT, lambda sc: step(sc, "out_of_scope_written").update(writer="triage-agent"), "is written by the router, not the triage-agent",
          "wontfix: an agent-written .out-of-scope/ record is caught (DEC-3)")
    for bad_slug in ("Calc Modulo", "-leading", "a/b", "../x", "UPPER", "a_b", "ok\n", ""):
        named(WONT, lambda sc, b=bad_slug: step(sc, "out_of_scope_written").update(slug=b), f"does not match {tri.SLUG_PATTERN}",
              f"wontfix: the slug {bad_slug!r} fails the law's slug regex")
    check("wontfix: the replay's slug regex is the law's, pinned verbatim in route-triage.md",
          tri.SLUG_PATTERN == "^[a-z0-9][a-z0-9-]*$" and f"matches `{tri.SLUG_PATTERN}`" in (PLUGIN_ROOT / ROUTE).read_text(encoding="utf-8"), "")
    named(WONT, lambda sc: sc["steps"].insert(idx(sc, "out_of_scope_written"), copy.deepcopy(step(sc, "out_of_scope_written"))),
          "more than one .out-of-scope/ record", "wontfix: two records are caught")
    named(WONT, lambda sc: (sc["steps"].remove(step(sc, "out_of_scope_written")),
                            sc["steps"].insert(idx(sc, "memory_task_created"), {"op": "out_of_scope_written", "slug": "late", "writer": "router", "exists": False})),
          "before the terminal status", "wontfix: a record written after the terminal status is caught")
    named(REJ, lambda sc: sc["steps"].insert(idx(sc, "status"), {"op": "out_of_scope_written", "slug": "x", "writer": "router", "exists": False}),
          "only after \"yes\" at wontfix_confirm", "wontfix: a record written after \"no\" is caught")
    named(REJ, lambda sc: step(sc, "answer").update(outcome="confirmed"), "has outcome 'declined' under the law", "wontfix: no recorded as confirmed is caught")
    named(REJ, lambda sc: step(sc, "status").update(state="wontfix"), "the terminal status is completed/ready-for-human", "wontfix: a declined wontfix ending as wontfix is caught")
    named(ALREADY, lambda sc: sc["steps"].insert(idx(sc, "status"), {"op": "out_of_scope_written", "slug": "x", "writer": "router", "exists": False}),
          "only for a rejected enhancement", "wontfix: a record for an already-implemented issue is caught")
    named(BUGWF, lambda sc: sc["steps"].insert(idx(sc, "status"), {"op": "out_of_scope_written", "slug": "x", "writer": "router", "exists": False}),
          "only for a rejected enhancement", "wontfix: a record for a bug is caught")
    named(ALREADY, lambda sc: sc["steps"].pop(idx(sc, "question", 1)), "a re-ask is followed by the identical question", "wontfix: a re-ask not followed by the question is caught")
    named(ALREADY, lambda sc: step(sc, "question", 1).update(text="Close it, yes or no?"), "a re-ask is followed by the identical question",
          "wontfix: a re-ask followed by a reworded question is caught")
    named(ALREADY, lambda sc: step(sc, "answer", 0).update(outcome="declined"), "has outcome 're_ask' under the law", "wontfix: gibberish recorded as a decline is caught")
    named(ALREADY, lambda sc: step(sc, "answer", 0).update(kind="skip", outcome="re_ask"), "has no row at wontfix_confirm", "wontfix: skip is not an answer here")
    sc = scenario(ALREADY)
    sc["steps"] = sc["steps"][:idx(sc, "answer", 0) + 1]
    check("wontfix: a re-ask that ends the scenario names the end-on-re-ask rule",
          any("ends on a re-ask with no repeated question" in p for p in tri.sequence_problems(sc)), str(tri.sequence_problems(sc)))

    # failure arm
    named(FAIL_END, lambda sc: step(sc, "agent").update(outcome="ok"), "the real validator gives 'triage_agent_failed'", "failure: a contract the validator rejects accepted as ok is caught")
    named("a-needs-info-contract-with-no-questions", lambda sc: step(sc, "agent").update(outcome="ok"), "the real validator gives 'triage_agent_failed'",
          "failure: a NEEDS_INFO with no questions accepted as ok is caught")
    named(FAIL_RETRY, lambda sc: step(sc, "agent", 0).update(brief="valid", brief_exists=True, outcome="triage_agent_failed"), "the real validator gives 'ok'",
          "failure: a valid contract recorded as a failure is caught")
    named(FAIL_RETRY, lambda sc: step(sc, "answer", 0).update(outcome="ended"), "has outcome 're_ask' under the law", "failure: skip recorded as accepted is caught")
    named(FAIL_RETRY, lambda sc: step(sc, "answer", 0).update(kind="other", outcome="re_ask"), "has no row at triage_agent_failed", "failure: a made-up answer kind has no row")
    named(FAIL_RETRY, lambda sc: sc["steps"].pop(idx(sc, "question", 1)), "a re-ask is followed by the identical question", "failure: a skip re-ask not followed by the question is caught")
    named(FAIL_RETRY, lambda sc: step(sc, "pass_dispatched").update(retry=False), "the dispatch must be pass 1 with [] (retry True)", "failure: a retry that is not a retry dispatch is caught")
    named(FAIL_RETRY, lambda sc: step(sc, "pass_dispatched").update(**{"pass": 2}), "the dispatch must be pass 1", "failure: a retry on another pass number is caught")
    named(FAIL_END, lambda sc: step(sc, "status").update(value="completed"), "the terminal status is failed/N/A", "failure: an ended failure recorded as completed is caught")
    named(FAIL_END, lambda sc: sc["steps"].insert(idx(sc, "memory_task_created"), {"op": "offer", "target": "BUILD", "available": True}),
          "an offer needs memory_finalized and a ready-for-agent state", "failure: an offer after a failure is caught")

    # terminal and memory (PP-4)
    named(READY_HUMAN, lambda sc: sc["steps"].insert(idx(sc, "agent") + 1, {"op": "memory_task_created"}), "before a terminal status", "terminal: memory before the terminal status is caught")
    named(STOP, lambda sc: sc["steps"].insert(idx(sc, "gate") + 1, {"op": "memory_task_created"}), "before a terminal status", "terminal: memory while NEEDS_INFO is pending is caught")
    named(READY_HUMAN, lambda sc: step(sc, "status").update(state="ready-for-agent"), "the terminal status is completed/ready-for-human", "terminal: a status state that is not the agent's is caught")
    named(READY_HUMAN, lambda sc: sc["steps"].pop(idx(sc, "status")), "a TRIAGED result is terminal", "terminal: a TRIAGED result with no status is caught")
    sc = scenario(STOP)
    sc["steps"] = sc["steps"][:idx(sc, "question") + 1]
    check("terminal: a transcript that ends with a gate pending names it", any("still pending" in p for p in tri.sequence_problems(sc)), str(tri.sequence_problems(sc)))
    sc = scenario(READY_HUMAN)
    sc["steps"] = sc["steps"][:2]
    check("terminal: a transcript that ends before the agent names it", any("transcript ends before a terminal status" in p for p in tri.sequence_problems(sc)), str(tri.sequence_problems(sc)))

    # handoff arm (prior-event state: the offer, the answer, the recorded accept)
    named(READY, lambda sc: sc["steps"].remove(step(sc, "offer")), "ended with no ask-once offer", "handoff: a ready-for-agent that never asks is caught")
    named(READY, lambda sc: sc["steps"].remove(step(sc, "handoff_declined")), "an offer with no decline", "handoff: a non-interactive offer with no recorded decline ends the scenario (caught)")
    named(READY, lambda sc: sc["steps"].insert(idx(sc, "handoff_declined"), {"op": "memory_task_created"}), "followed by the recorded non_interactive decline",
          "handoff: a non-interactive offer followed by another step instead of the recorded decline is caught")
    named(READY, lambda sc: step(sc, "offer").update(available=True), "non_interactive is recorded only when the host cannot ask", "handoff: non_interactive recorded though the host could ask is caught")
    named(READY, lambda sc: step(sc, "handoff_declined").update(detail="env_heuristic"), "detail tool_unavailable|tool_error|no_answer", "handoff: a non_interactive decline with another detail is caught")
    named(READY, lambda sc: step(sc, "offer").update(target="DEBUG"), "is offered BUILD, not DEBUG", "handoff: an enhancement offered DEBUG is caught")
    named(DEBUGGER, lambda sc: step(sc, "offer").update(target="BUILD"), "is offered DEBUG, not BUILD", "handoff: a bug offered BUILD is caught")
    named(READY, lambda sc: sc["steps"].insert(idx(sc, "handoff_declined") + 1, {"op": "offer", "target": "BUILD", "available": False}),
          "the handoff is asked once", "handoff: a second offer after a decline is caught (never re-offered)")
    named(READY, lambda sc: sc["steps"].insert(idx(sc, "status"), {"op": "offer", "target": "BUILD", "available": False}),
          "an offer needs memory_finalized", "handoff: an offer before memory_finalized is caught")
    named(READY_HUMAN, lambda sc: sc["steps"].extend([{"op": "offer", "target": "BUILD", "available": False},
                                                      {"op": "handoff_declined", "reason": "non_interactive", "detail": "tool_unavailable"}]),
          "(ready-for-human, needs-info, wontfix and failure end with no offer)", "handoff: an offer for ready-for-human is caught")
    named(STOP, lambda sc: sc["steps"].append({"op": "offer", "target": "DEBUG", "available": False}), "ready-for-agent state", "handoff: an offer for needs-info is caught")
    named(DEBUGGER, lambda sc: sc["steps"].remove(step(sc, "handoff_accepted")), "the handoff is DEBUG, after memory_finalized and a recorded accept",
          "handoff: a mint with no recorded accept is caught")
    named(DEBUGGER, lambda sc: sc["steps"].remove(sc["steps"][idx(sc, "offer") + 1]),
          "auto-accepts", "handoff: a handoff accepted with no user yes is caught (JUST_GO never auto-accepts)")
    named(DEBUGGER, lambda sc: step(sc, "handoff").update(target="BUILD"), "the handoff is DEBUG", "handoff: the wrong target is caught")
    named(DEBUGGER, lambda sc: step(sc, "handoff").update(input_kind="design"), "the handoff is DEBUG", "handoff: a non-brief input is caught")
    named(DEBUGGER, lambda sc: sc["steps"].insert(idx(sc, "memory_task_created"), step(sc, "handoff")), "the handoff is DEBUG", "handoff: a handoff before memory_finalized is caught")
    named(DEBUGGER, lambda sc: sc["steps"].insert(len(sc["steps"]), copy.deepcopy(step(sc, "handoff"))), "more than one handoff", "handoff: two handoffs are caught")
    named(DECLINED, lambda sc: step(sc, "handoff_declined").update(reason="non_interactive", detail="tool_unavailable"),
          "non_interactive is recorded only when the host cannot ask", "handoff: a user decline recorded as non_interactive is caught")
    named(DECLINED, lambda sc: sc["steps"].remove(sc["steps"][idx(sc, "offer") + 1]), "user_declined needs the user's no", "handoff: user_declined with no user answer is caught")
    named(DECLINED, lambda sc: step(sc, "handoff_declined").update(reason="maybe"), "is not non_interactive or user_declined", "handoff: an unknown decline reason is caught")
    named(DECLINED, lambda sc: sc["steps"][idx(sc, "offer") + 1].update(kind="other", outcome="re_ask"), "the offer is answered yes (accepted) or no (declined)",
          "handoff: an offer answered with something else is caught")
    named(READY_HUMAN, lambda sc: sc["steps"].append({"op": "answer", "text": "yes", "kind": "yes", "outcome": "accepted"}),
          "an answer with no gate pending and no offer open", "answer: a stray answer with no gate and no offer is caught")
    named(DECLINED, lambda sc: sc["steps"].remove(step(sc, "handoff_declined")), "never answered by a recorded accept or decline", "handoff: an offer never resolved is caught")
    named(DECLINED, lambda sc: sc["steps"].insert(idx(sc, "offer"), {"op": "handoff_declined", "reason": "user_declined", "detail": None}),
          "a decline with no offer made", "handoff: a decline with no offer is caught")

    rem_fix_controls()

    # expectations
    named(READY_HUMAN, lambda sc: sc["expected"].update(path="failed"), "the fixture expects 'failed'", "expected: a wrong path is caught")
    named(READY_HUMAN, lambda sc: sc["expected"].update(state="wontfix"), "the fixture expects 'wontfix'", "expected: a wrong state is caught")
    named(READY_HUMAN, lambda sc: sc["expected"].update(child_minted=True), "the fixture expects True", "expected: a wrong child_minted is caught")
    named(READY_HUMAN, lambda sc: sc["expected"].update(passes=2), "the fixture expects 2", "expected: a wrong pass count is caught")
    named(READY_HUMAN, lambda sc: sc["expected"].update(record_written=True), "record written=False", "expected: a wrong record flag is caught")

    all_clean = [p for sc in fixture()["scenarios"] for p in tri.sequence_problems(sc)]
    check("the live fixture's every scenario is clean under the oracle", all_clean == [], str(all_clean)[:400])
    check("the oracle needs every scenario's announce first (the first step of each is an announce)",
          all(sc["steps"][0]["op"] == "announce" for sc in fixture()["scenarios"]), "")


def rem_fix_controls() -> None:
    def clean(prefix: str) -> None:
        check(f"REM-FIX base scenario {prefix} is clean", tri.sequence_problems(scenario(prefix)) == [], str(tri.sequence_problems(scenario(prefix))))

    # H1: a pause is never auto-resumed (JUST_GO included), at every gate
    never = "a pause is never auto-resumed"
    for label, prefix, op in (("needs_info under JUST_GO", INFO, "question"), ("wontfix_confirm under JUST_GO", WONT, "question"),
                              ("needs_grilling", GRILL, "grill"), ("triage_grill_cap", CAP, "question"),
                              ("triage_agent_failed", FAIL_END, "question")):
        nth = -1 if prefix == CAP else 0
        named(prefix, lambda sc, o=op, n=nth: agent_after(sc, o, n), never, f"H1: an agent pass that runs at {label} with no answer is named ({never})")
    named(INFO, lambda sc: (sc["steps"].remove(step(sc, "answer")), sc["steps"].remove(step(sc, "pass_dispatched"))), never,
          "H1: the repro (needs_info, no answer, no pass_dispatched, pass 2 runs) is caught by name")
    named(INFO, lambda sc: sc["steps"].remove(step(sc, "pass_dispatched")), "ran with no pass_dispatched",
          "H1: a pass above 1 with no pass_dispatched is named")
    named(INFO, lambda sc: sc["steps"].insert(idx(sc, "question") + 1, {"op": "gate", "pending_gate": "needs_info"}),
          "set while needs_info is still pending", "H1: a gate set over a pending gate is named")
    named(WONT, lambda sc: sc["steps"].insert(idx(sc, "question") + 1, {"op": "gate", "pending_gate": "wontfix_confirm"}),
          "set while wontfix_confirm is still pending", "H1: a gate overwritten at wontfix_confirm is named")

    # H2: the retried final pass and every pass after it may not grill (LOW-2)
    clean(FINAL_RETRY)
    clean(POSTCAP)
    named(FINAL_RETRY, lambda sc: step(sc, "agent", 3).update(outcome="ok"), "the final pass may not grill again",
          "H2: a retried final pass answering NEEDS_GRILLING accepted as ok is named (no third grill)")
    named(FINAL_RETRY, lambda sc: step(sc, "agent", 2).update(outcome="ok"), "the final pass may not grill again",
          "H2: the failed final pass itself recorded ok is named")
    named(POSTCAP, lambda sc: step(sc, "agent", 3).update(outcome="ok"), "the final pass may not grill again",
          "LOW-2: a NEEDS_GRILLING after a post-cap needs_info resume accepted as ok is named")
    named(POSTCAP, lambda sc: sc["steps"].remove(step(sc, "gate", 3)), "obliges the router to pause at triage_agent_failed",
          "LOW-2: a post-cap NEEDS_GRILLING with no failure stop is named")

    # M1: an offer is answered once; a declined handoff is never re-offered, accepted or minted
    yes = {"op": "answer", "text": "yes", "kind": "yes", "outcome": "accepted"}
    once = "a handoff accept or decline is recorded once per offer"
    named(DECLINED, lambda sc: sc["steps"].append(dict(yes)), "the offer is answered once", "M1: a yes after the recorded decline is named")
    named(DECLINED, lambda sc: sc["steps"].extend([dict(yes), {"op": "handoff_accepted", "target": "BUILD"}]), once,
          "M1: handoff_accepted after a decline is named")
    named(DECLINED, lambda sc: sc["steps"].extend([dict(yes), {"op": "handoff_accepted", "target": "BUILD"},
                                                   {"op": "handoff", "target": "BUILD", "input_kind": "brief"}]),
          "a declined handoff is never minted", "M1: the repro (decline, yes, handoff_accepted, handoff) mints a declined handoff: named")
    named(DEBUGGER, lambda sc: sc["steps"].insert(idx(sc, "handoff_accepted") + 1, {"op": "handoff_accepted", "target": "DEBUG"}), once,
          "M1: a duplicate handoff_accepted is named")
    named(DEBUGGER, lambda sc: sc["steps"].insert(idx(sc, "handoff_accepted") + 1,
                                                  {"op": "handoff_declined", "reason": "user_declined", "detail": None}), once,
          "M1: accept plus decline for one offer is named")
    named(READY, lambda sc: sc["steps"].append(copy.deepcopy(step(sc, "handoff_declined"))), once, "M1: a duplicate handoff_declined is named")
    named(DECLINED, lambda sc: sc["steps"].insert(idx(sc, "handoff_declined") + 1, copy.deepcopy(step(sc, "answer"))),
          "the offer is answered once", "M1: a duplicate no answer is named")
    named(DEBUGGER, lambda sc: step(sc, "handoff_accepted").update(target="BUILD"), "accepts BUILD but the offer was DEBUG",
          "M1: an accept for another target than the offer is named")

    # M2: memory at every terminal state, task before finalize
    def drop_memory(sc: dict) -> None:
        sc["steps"].remove(step(sc, "memory_task_created"))
        sc["steps"].remove(step(sc, "memory_finalized"))

    named(READY_HUMAN, drop_memory, "no memory_finalized", "M2: a terminal status with no memory step is named")
    named(READY_HUMAN, lambda sc: sc["steps"].remove(step(sc, "memory_finalized")), "no memory_finalized", "M2: a terminal status with only a memory task is named")
    named(READY_HUMAN, lambda sc: sc["steps"].insert(idx(sc, "memory_finalized") + 1, {"op": "memory_finalized"}), "memory_finalized twice",
          "REM-FIX 2 LOW: a second memory_finalized is named (the Memory Update runs once)")
    named(READY_HUMAN, lambda sc: sc["steps"].insert(idx(sc, "memory_task_created") + 1, {"op": "memory_task_created"}), "memory_task_created twice",
          "REM-FIX 2 LOW: a second memory_task_created is named")
    named(READY_HUMAN, lambda sc: sc["steps"].remove(step(sc, "memory_task_created")), "memory_finalized without memory_task_created",
          "M2: memory_finalized without a created task is named")
    named(WONT, drop_memory, "no memory_finalized", "M2: a wontfix terminal with no memory is named")
    named(FAIL_END, drop_memory, "no memory_finalized", "M2: a failed terminal with no memory is named")

    # M3: the real validator's JSON, the expected field, and a named harness error
    base = {"op": "agent", "pass": 1, "status": "NEEDS_INFO", "category": "bug", "state": "needs-info", "verification": "insufficient-detail",
            "needs_grilling": False, "brief": "none", "brief_exists": False, "questions": 0, "reason": None, "outcome": "triage_agent_failed"}
    check("M3: a NEEDS_INFO with no questions is rejected on NEEDS_INFO_QUESTIONS", tri.contract_fields(base) == ["NEEDS_INFO_QUESTIONS"],
          str(tri.contract_fields(base)))
    outside = dict(base, status="TRIAGED", category="enhancement", state="ready-for-agent", verification="confirmed", brief="outside")
    check("M3: a BRIEF_PATH outside the folder is rejected on BRIEF_PATH", tri.contract_fields(outside) == ["BRIEF_PATH"], str(tri.contract_fields(outside)))
    missing = dict(outside, brief="valid", brief_exists=False)
    check("M3: a missing brief file is rejected on BRIEF_PATH", tri.contract_fields(missing) == ["BRIEF_PATH"], str(tri.contract_fields(missing)))
    valid = dict(missing, brief_exists=True)
    check("M3: a valid contract carries no violation field", tri.contract_fields(valid) == [] and tri.contract_outcome(valid) == "ok", "")

    exit_one = "import sys\nprint('{\"valid\": true, \"violations\": []}')\nsys.exit(1)\n"
    for label, body, text in (("a crashing validator", "raise RuntimeError('boom')\n", "printed no JSON"),
                              ("a validator that prints garbage and exits 0", "print('not json')\n", "printed no JSON"),
                              ("a validator whose JSON lacks valid", "print('{}')\n", "lacks valid"),
                              ("a validator whose exit disagrees with its JSON", exit_one, "disagrees")):
        root = tmp_root({"scripts/craftflow_contract_validate_pilot.py": body})
        try:
            raised = ""
            try:
                tri.contract_outcome(dict(base, questions=1), root)
            except tri.HarnessError as exc:
                raised = str(exc)
            check(f"M3: {label} is a named harness error, not triage_agent_failed", text in raised, f"raised={raised!r}")
            got = tri.sequence_problems(scenario(INFO), root)
            check(f"M3: {label} surfaces as a named harness error in the transcript", any("harness error" in p for p in got), str(got)[:300])
        finally:
            shutil.rmtree(root, ignore_errors=True)
    root = tmp_root({})
    try:
        raised = ""
        try:
            tri.contract_outcome(dict(base, questions=1), root)
        except tri.HarnessError as exc:
            raised = str(exc)
        check("M3: a missing validator script is a named harness error", "validator" in raised, raised)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    saved = tri_seq.contract_fields
    tri_seq.contract_fields = lambda step_, root_=None: ["<contract>"]
    try:
        got = tri.shape(fixture())
    finally:
        tri_seq.contract_fields = saved
    for want in ("NEEDS_INFO contract with no questions", "BRIEF_PATH outside .craftflow/triage", "brief file is missing"):
        check(f"M3: a validator rejecting on the wrong field fails the coverage want ({want})", any(want in p for p in got), str(got)[:300])

    # M6: a malformed WONTFIX prefix is the validator's rejection; the existing slug file is never overwritten
    for bad in ("Duplicate: x", " duplicate: x", "duplicate:", "Already-implemented: a.py"):
        named(WONT, lambda sc, r=bad: agent_step(sc).update(reason=r), "the real validator gives 'triage_agent_failed'",
              f"M6: a WONTFIX_REASON {bad!r} the validator rejects but the fixture says ok is named")
    clean(KEPT)
    named(KEPT, lambda sc: step(sc, "out_of_scope_kept").update(slug="Not A Slug"), f"does not match {tri.SLUG_PATTERN}",
          "M6: a kept record with a bad slug is named")
    named(KEPT, lambda sc: sc["steps"].remove(step(sc, "out_of_scope_kept")), "ends with no .out-of-scope/ record",
          "M6: a confirmed rejected enhancement with neither a write nor the kept-existing step is named")
    named(KEPT, lambda sc: sc["steps"].__setitem__(idx(sc, "out_of_scope_kept"),
                                                   {"op": "out_of_scope_written", "slug": "calc-modulo-operation", "writer": "router", "exists": True}),
          "an existing .out-of-scope/ file is never overwritten", "M6: a write over an existing slug file is named")
    named(KEPT, lambda sc: sc["steps"].insert(idx(sc, "out_of_scope_kept"), {"op": "out_of_scope_written", "slug": "calc-modulo-operation",
                                                                           "writer": "router", "exists": False}),
          "more than one .out-of-scope/ record", "M6: a write plus a kept for one slug is named")
    named(REJ, lambda sc: sc["steps"].insert(idx(sc, "status"), {"op": "out_of_scope_kept", "slug": "x"}), "only after \"yes\" at wontfix_confirm",
          "M6: a kept record after \"no\" is named")
    named(BUGWF, lambda sc: sc["steps"].insert(idx(sc, "status"), {"op": "out_of_scope_kept", "slug": "x"}), "only for a rejected enhancement",
          "M6: a kept record for a bug is named")

    # LOW: nothing but memory, the offer and its answers follows the terminal status; an unknown brief kind is a shape failure
    named(READY_HUMAN, lambda sc: sc["steps"].append(dict(agent_step(sc), **{"pass": 2})), "agent after the terminal status",
          "LOW: an agent pass after the terminal status is named")
    named(READY_HUMAN, lambda sc: sc["steps"].append(copy.deepcopy(step(sc, "status"))), "status after the terminal status",
          "LOW: a second terminal status is named")
    named(READY_HUMAN, lambda sc: sc["steps"].append({"op": "gate", "pending_gate": "needs_info"}), "gate after the terminal status",
          "LOW: a gate after the terminal status is named")
    fx = fixture()
    fx["scenarios"][0]["steps"][2]["brief"] = "typo"
    check("LOW: an unknown brief kind is a shape failure naming the kinds", any("`brief` must be one of" in p for p in tri.shape(fx)), str(tri.shape(fx))[:300])
    check("LOW: contract_text refuses an unknown brief kind instead of rendering null",
          _raises(lambda: tri.contract_text(dict(base, brief="typo"), "wf-x"), tri.HarnessError), "")

    # M7: each coverage want is scoped to its gate and, where the law says JUST_GO still pauses, to just_go
    wants = dict(tri.coverage_wants())

    def want(prefix: str) -> Callable[[dict], bool]:
        return next(ok for label, ok in wants.items() if label.startswith(prefix))

    cross = {"just_go": True, "steps": [
        {"op": "gate", "pending_gate": "triage_grill_cap"}, {"op": "gate", "pending_gate": "needs_info"},
        {"op": "answer", "text": "end", "kind": "end", "outcome": "ended"}, {"op": "status", "value": "ended", "state": "ready-for-human"}]}
    check("M7: an end answered at needs_info does not witness `triage_grill_cap ended` (the answer is scoped to its gate)",
          not want("a triage_grill_cap ended")(cross), "")
    cross["steps"][1]["pending_gate"] = "triage_agent_failed"
    cross["steps"][3] = {"op": "status", "value": "failed", "state": "N/A"}
    check("M7: an end answered at triage_agent_failed with another gate also seen witnesses `agent failure ended`, one answered at the cap does not",
          want("an agent failure ended")(cross) and not want("an agent failure ended")(dict(cross, steps=[cross["steps"][1], cross["steps"][0], *cross["steps"][2:]])), "")
    for label, prefix in (("the NEEDS_INFO pause", "a NEEDS_INFO pause under JUST_GO"), ("the cap final pass", "a second NEEDS_GRILLING stopping at triage_grill_cap"),
                          ("the confirmed WONTFIX record", "a WONTFIX confirmed under JUST_GO with the router writing")):
        sc_ = next(sc for sc in fixture()["scenarios"] if want(prefix)(sc))
        check(f"M7: {label} want is a witness only under just_go", want(prefix)(sc_) and not want(prefix)(dict(sc_, just_go=False)), prefix)
    fx = fixture()
    for sc_ in fx["scenarios"]:
        sc_["just_go"] = False
    got = tri.shape(fx)
    for need in ("a NEEDS_INFO pause under JUST_GO", "a second NEEDS_GRILLING stopping at triage_grill_cap", "a WONTFIX confirmed under JUST_GO"):
        check(f"M7: with no JUST_GO scenario the shape names the missing want ({need})", any(need in p for p in got), str(got)[:300])


def main() -> int:
    literal_controls()
    return report()


if __name__ == "__main__":
    sys.exit(main())
