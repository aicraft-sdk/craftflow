#!/usr/bin/env python3
"""H7 TRIAGE replay, part 2: the fixture shape check, the coverage witnesses and the transcript oracle
(`sequence_problems`). Split out of craftflow_route_replay_triage.py by the file-size ratchet; behaviour unchanged.
The public surface is craftflow_route_replay_triage.py's."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import craftflow_route_replay_handoff as hand
from craftflow_route_replay_triage_spec import (
    AFTER_TERMINAL, ANSWERS, BRIEF_KINDS, DESIGN_RE, EXPECTED_KEYS, FAILED, HarnessError, SCENARIO_KEYS, SLUG_PATTERN, SLUG_RE,
    STATES, STEP_KEYS, contract_fields, contract_outcome, rejected_enhancement)


def shape(fixture: Any) -> List[str]:
    if not isinstance(fixture, dict) or not isinstance(fixture.get("scenarios"), list) or not fixture["scenarios"]:
        return ["fixture needs a non-empty `scenarios` list"]
    problems: List[str] = []
    for sc in fixture["scenarios"]:
        if not isinstance(sc, dict) or not isinstance(sc.get("name"), str) or not sc["name"]:
            problems.append(f"scenario {sc!r} lacks a `name`")
            continue
        label = f"scenario {sc['name']}"
        missing = [k for k in SCENARIO_KEYS if k not in sc]
        if missing or not sc.get("steps"):
            problems.append(f"{label} lacks {missing or ['non-empty steps']}")
            continue
        problems += hand.typed_problems(label, sc, SCENARIO_KEYS)
        if isinstance(sc["expected"], dict):
            problems += [f"{label} expected lacks `{k}`" for k in EXPECTED_KEYS if k not in sc["expected"]]
            problems += hand.typed_problems(f"{label} expected", sc["expected"], EXPECTED_KEYS)
            if sc["expected"].get("path") not in ("handoff", "completed_no_handoff", "failed"):
                problems.append(f"{label} expected.path must be handoff, completed_no_handoff or failed")
            if sc["expected"].get("state") not in STATES:
                problems.append(f"{label} expected.state must be one of {', '.join(STATES)}")
        for i, step in enumerate(sc["steps"]):
            if not isinstance(step, dict) or step.get("op") not in STEP_KEYS:
                problems.append(f"{label} step {i} has no known `op` ({step!r}; expected one of {', '.join(STEP_KEYS)})")
                continue
            missing = [k for k in STEP_KEYS[step["op"]] if k not in step]
            problems += [f"{label} step {i} ({step['op']}) lacks `{k}`" for k in missing]
            problems += hand.typed_problems(f"{label} step {i} ({step['op']})", step, STEP_KEYS[step["op"]])
            if step["op"] == "agent" and step.get("brief") not in BRIEF_KINDS:
                problems.append(f"{label} step {i} (agent) `brief` must be one of {', '.join(BRIEF_KINDS)}, got {step.get('brief')!r}")
    if problems:
        return problems
    try:
        return [f"the fixture lacks {label}" for label, ok in coverage_wants() if not any(ok(sc) for sc in fixture["scenarios"])]
    except HarnessError as exc:
        return [f"harness error while checking the coverage wants: {exc}"]


def _ops(sc: Dict[str, Any], op: str) -> List[Dict[str, Any]]:
    return [s for s in sc["steps"] if s["op"] == op]


def _pair(sc: Dict[str, Any], first: Callable[[Dict[str, Any]], bool], second: Callable[[Dict[str, Any]], bool]) -> bool:
    return any(first(a) and second(b) for a, b in zip(sc["steps"], sc["steps"][1:]))


def _ans_at(sc: Dict[str, Any], gate: str, kind: str, outcome: str) -> bool:
    """An answer of this kind/outcome given while `gate` is the open gate (the last `gate` step, not yet cleared by a final answer)."""
    current: Optional[str] = None
    for s in sc["steps"]:
        if s["op"] == "gate":
            current = s["pending_gate"]
        elif s["op"] == "answer":
            if current == gate and s["kind"] == kind and s["outcome"] == outcome:
                return True
            if s["outcome"] not in ("re_ask", "grill_answer"):
                current = None
    return False


def _fields(agent: Dict[str, Any]) -> List[str]:
    return contract_fields(agent)


def coverage_wants() -> List[Tuple[str, Callable[[Dict[str, Any]], bool]]]:
    """One witness predicate per rule-enforcing path of the exit criteria: deleting every witness is a shape failure. Each is scoped
    to its gate (`_ans_at`, `failed_gate`) and, where the law says JUST_GO still pauses, to `just_go`."""
    def agents(sc: Dict[str, Any]) -> List[Dict[str, Any]]:
        return _ops(sc, "agent")

    def stop(sc: Dict[str, Any], gate: str) -> bool:
        return _pair(sc, lambda a: a["op"] == "gate" and a["pending_gate"] == gate, lambda b: b["op"] == "question" and b["gate"] == gate)

    def failed_gate(sc: Dict[str, Any], pred: Callable[[Dict[str, Any]], bool]) -> bool:
        return _pair(sc, lambda a: a["op"] == "agent" and pred(a), lambda b: b["op"] == "gate" and b["pending_gate"] == FAILED)

    def passes_to(sc: Dict[str, Any], reqs: List[str], **kw: Any) -> bool:
        return any(s["requirements"] == reqs and all(s[k] == v for k, v in kw.items()) for s in _ops(sc, "pass_dispatched"))

    return [
        ("a NEEDS_INFO pause under JUST_GO resumed by a second pass on the same workflow",
         lambda sc: sc["just_go"] and stop(sc, "needs_info") and _ans_at(sc, "needs_info", "info", "second_pass")
         and passes_to(sc, ["reporter_info"], same_workflow=True)),
        ("a NEEDS_INFO ended by stop or end (terminal needs-info)",
         lambda sc: _ans_at(sc, "needs_info", "end", "ended") and any(s["state"] == "needs-info" for s in _ops(sc, "status"))),
        ("a NEEDS_GRILLING grill, a saved design and a second pass with the design path",
         lambda sc: bool(_ops(sc, "grill")) and bool(_ops(sc, "design_saved")) and passes_to(sc, ["design_path"])),
        ("a second NEEDS_GRILLING stopping at triage_grill_cap under JUST_GO and one final pass with the domain answer",
         lambda sc: sc["just_go"] and stop(sc, "triage_grill_cap") and _ans_at(sc, "triage_grill_cap", "domain_answer", "final_pass")
         and passes_to(sc, ["domain_answer"])),
        ("a triage_grill_cap ended by the user (terminal ready-for-human)",
         lambda sc: _ans_at(sc, "triage_grill_cap", "end", "ended") and any(s["state"] == "ready-for-human" for s in _ops(sc, "status"))),
        ("a grill that ends with no design (terminal ready-for-human)", lambda sc: bool(_ops(sc, "grill_ended_without_design"))),
        ("a NEEDS_GRILLING answer to the final pass treated as an agent failure",
         lambda sc: failed_gate(sc, lambda s: s["needs_grilling"] and s["pass"] == 3 and s["outcome"] == FAILED)),
        ("a retried final pass answering NEEDS_GRILLING again still an agent failure",
         lambda sc: _pair(sc, lambda a: a["op"] == "pass_dispatched" and a["retry"] and a["pass"] == 3,
                          lambda b: b["op"] == "agent" and b["needs_grilling"] and b["outcome"] == FAILED)),
        ("a NEEDS_GRILLING after the final pass and a needs_info resume treated as an agent failure",
         lambda sc: _pair(sc, lambda a: a["op"] == "pass_dispatched" and a["requirements"] == ["reporter_info"] and a["pass"] >= 4,
                          lambda b: b["op"] == "agent" and b["needs_grilling"] and b["outcome"] == FAILED)),
        ("a WONTFIX confirmed under JUST_GO with the router writing .out-of-scope",
         lambda sc: sc["just_go"] and _ans_at(sc, "wontfix_confirm", "yes", "confirmed") and bool(_ops(sc, "out_of_scope_written"))),
        ("a WONTFIX confirmed whose slug file already exists: the router keeps it and never overwrites",
         lambda sc: sc["just_go"] and _ans_at(sc, "wontfix_confirm", "yes", "confirmed") and bool(_ops(sc, "out_of_scope_kept"))
         and not _ops(sc, "out_of_scope_written")),
        ("a WONTFIX declined with no record",
         lambda sc: _ans_at(sc, "wontfix_confirm", "no", "declined") and not _ops(sc, "out_of_scope_written")
         and not _ops(sc, "out_of_scope_kept")),
        ("a wontfix_confirm reply that is neither yes nor no re-asked with the identical question",
         lambda sc: _pair(sc, lambda a: a["op"] == "answer" and a["outcome"] == "re_ask" and a["kind"] == "other",
                          lambda b: b["op"] == "question" and b["gate"] == "wontfix_confirm")),
        ("an already-implemented WONTFIX confirmed with no record",
         lambda sc: _ans_at(sc, "wontfix_confirm", "yes", "confirmed") and not _ops(sc, "out_of_scope_written")
         and not _ops(sc, "out_of_scope_kept") and any(str(s["reason"]).startswith("already-implemented:") for s in agents(sc))),
        ("a bug WONTFIX confirmed with no record",
         lambda sc: _ans_at(sc, "wontfix_confirm", "yes", "confirmed") and not _ops(sc, "out_of_scope_written")
         and not _ops(sc, "out_of_scope_kept") and any(s["status"] == "WONTFIX" and s["category"] == "bug" for s in agents(sc))),
        ("a ready-for-agent asked once and declined as non_interactive under JUST_GO",
         lambda sc: sc["just_go"] and any(s["available"] is False for s in _ops(sc, "offer"))
         and any(s["reason"] == "non_interactive" for s in _ops(sc, "handoff_declined"))),
        ("an accepted BUILD handoff of an enhancement brief", lambda sc: any(s["target"] == "BUILD" for s in _ops(sc, "handoff"))),
        ("an accepted DEBUG handoff of a bug brief", lambda sc: any(s["target"] == "DEBUG" for s in _ops(sc, "handoff"))),
        ("a ready-for-agent declined by the user", lambda sc: any(s["reason"] == "user_declined" for s in _ops(sc, "handoff_declined"))),
        ("a ready-for-human brief with no offer",
         lambda sc: any(s["state"] == "ready-for-human" and s["brief"] == "valid" and not s["needs_grilling"] for s in agents(sc))
         and not _ops(sc, "offer")),
        ("an agent failure whose skip is re-asked and whose retry re-dispatches the same pass",
         lambda sc: _ans_at(sc, FAILED, "skip", "re_ask") and _ans_at(sc, FAILED, "retry", "retried")
         and any(s["retry"] for s in _ops(sc, "pass_dispatched"))),
        ("an agent failure ended by the user (terminal failed)",
         lambda sc: _ans_at(sc, FAILED, "end", "ended") and any(s["value"] == "failed" for s in _ops(sc, "status"))),
        ("a NEEDS_INFO contract with no questions rejected by the validator on NEEDS_INFO_QUESTIONS and stopped at triage_agent_failed",
         lambda sc: failed_gate(sc, lambda s: s["status"] == "NEEDS_INFO" and s["questions"] == 0 and s["outcome"] == FAILED
                                and _fields(s) == ["NEEDS_INFO_QUESTIONS"])),
        ("a BRIEF_PATH outside .craftflow/triage rejected by the validator on BRIEF_PATH and stopped at triage_agent_failed",
         lambda sc: failed_gate(sc, lambda s: s["brief"] == "outside" and s["outcome"] == FAILED and _fields(s) == ["BRIEF_PATH"])),
        ("a ready-for-agent contract whose brief file is missing rejected by the validator on BRIEF_PATH and stopped at triage_agent_failed",
         lambda sc: failed_gate(sc, lambda s: s["brief"] == "valid" and not s["brief_exists"] and s["outcome"] == FAILED
                                and _fields(s) == ["BRIEF_PATH"])),
    ]


def sequence_problems(sc: Dict[str, Any], root: Optional[Path] = None) -> List[str]:
    steps, exp, name = sc["steps"], sc["expected"], sc["name"]  # `just_go` is read by the coverage wants, not by an arm
    out: List[str] = []
    if steps[0]["op"] != "announce" or not steps[0]["text"].startswith("-> TRIAGE workflow (signals: "):
        out.append("the first step must announce `-> TRIAGE workflow (signals: ...)`")
    second = steps[1] if len(steps) > 1 else {}
    if second.get("op") != "mint" or (second.get("workflow_type"), second.get("phase")) != ("TRIAGE", "triage"):
        out.append("the second step must mint TRIAGE with phase triage")
    # phase state
    pending: Optional[str] = None          # the open gate
    asked = False                          # prior-event state: its question (or the grill) was asked since the gate was set
    asked_step: Optional[Dict[str, Any]] = None
    reask = False
    grilling = grilled = False
    need_gate: Optional[str] = None        # the gate the previous agent result obliges the router to set
    need_status = False                    # a TRIAGED result is terminal: the status step follows
    need_ask = False                       # a gate was just set: its question (or grill) follows
    need_dispatch: Optional[Tuple[int, List[str], bool]] = None
    need_agent: Optional[int] = None
    need_decline = False                   # a non-interactive offer must be followed by the recorded decline
    last: Optional[Dict[str, Any]] = None  # last valid agent result
    passes = grill_rounds = mints = records = kept = handoffs = offers = 0
    failed_pass = 0
    no_more_grilling = confirmed = terminal = memory = memory_task = False  # no_more_grilling: the cap's final pass was dispatched
    resolved: Optional[str] = None
    want_value = "completed"
    offer: Optional[Dict[str, Any]] = None
    offer_yes = offer_no = accepted = declined = False
    for i, s in enumerate(steps):
        op = s["op"]
        if reask:
            if asked_step is None or op != "question" or (s["gate"], s["text"]) != (asked_step["gate"], asked_step["text"]):
                out.append(f"step {i}: a re-ask is followed by the identical question (gate kept), got {op}")
            reask = False
        if need_dispatch is not None and op != "pass_dispatched":
            out.append(f"step {i}: the router must dispatch the next phase:triage pass on the same workflow here (pass_dispatched), got {op}")
            need_dispatch = None
        if need_agent is not None and op != "agent":
            out.append(f"step {i}: the dispatched pass {need_agent} must run its agent next, got {op}")
            need_agent = None
        if need_gate is not None and op != "gate":
            out.append(f"step {i}: the agent result obliges the router to pause at {need_gate} (JUST_GO included), got {op}")
            need_gate = None
        if need_status and op != "status":
            out.append(f"step {i}: a TRIAGED result is terminal: the status step follows, got {op}")
            need_status = False
        if need_ask and op not in ("question", "grill"):
            out.append(f"step {i}: a gate is followed by its question (or the grill for needs_grilling), got {op}")
            need_ask = False
        if need_decline and op != "handoff_declined":
            out.append(f"step {i}: an offer the host cannot ask is followed by the recorded non_interactive decline, got {op}")
            need_decline = False
        if terminal and op in AFTER_TERMINAL:
            out.append(f"step {i}: {op} after the terminal status")
        if op == "mint":
            mints += 1
            if mints > 1 or i != 1:
                out.append(f"step {i}: a second mint: every pass runs on the same workflow, never a new artifact")
        elif op == "agent":
            if pending is not None or grilling:
                out.append(f"step {i}: pass {s['pass']} ran while {pending or 'the grill'} is pending: a pause is never auto-resumed "
                           "(JUST_GO included)")
            dispatched = need_agent is not None
            want_pass = need_agent if dispatched else passes + 1
            if s["pass"] != want_pass:
                out.append(f"step {i}: the agent ran pass {s['pass']}, the next pass is {want_pass}")
            if s["pass"] > 1 and not dispatched:
                out.append(f"step {i}: pass {s['pass']} ran with no pass_dispatched on the same workflow")
            need_agent = None
            try:
                real = contract_outcome(s, root)
            except HarnessError as exc:
                out.append(f"step {i}: harness error: {exc}")
                real = s["outcome"]  # no verdict to compare: do not cascade
            grills_again = no_more_grilling and s["needs_grilling"]
            want = FAILED if real != "ok" or grills_again else "ok"
            if want != s["outcome"]:
                out.append(f"step {i}: the real validator gives {real!r}"
                           f"{' and the final pass may not grill again (nor any pass after it)' if grills_again else ''}, "
                           f"the fixture says {s['outcome']!r}")
            passes = max(passes, s["pass"])
            if want == "ok":
                last = s
                if s["status"] == "NEEDS_INFO":
                    need_gate = "needs_info"
                elif s["status"] == "WONTFIX":
                    need_gate = "wontfix_confirm"
                elif s["needs_grilling"]:
                    grill_rounds += 1
                    need_gate = "needs_grilling" if grill_rounds == 1 else "triage_grill_cap"
                else:
                    need_status, resolved, want_value = True, s["state"], "completed"
            else:
                last, failed_pass, need_gate = None, s["pass"], FAILED
        elif op == "gate":
            if pending is not None:
                out.append(f"step {i}: gate {s['pending_gate']} set while {pending} is still pending (a pause is answered before the next gate)")
            if need_gate is None:
                out.append(f"step {i}: gate {s['pending_gate']} with no agent result asking for it")
            elif s["pending_gate"] != need_gate:
                out.append(f"step {i}: the agent result obliges {need_gate}, the router set {s['pending_gate']}")
            need_gate = None
            pending, asked, need_ask, asked_step = s["pending_gate"], False, True, None
        elif op == "question":
            need_ask = False
            if pending is None or s["gate"] != pending:
                out.append(f"step {i}: a question for {s['gate']} while {pending!r} is pending")
            elif pending == "needs_grilling":
                out.append(f"step {i}: needs_grilling is asked by the grill, not a question step")
            asked, asked_step = True, s
        elif op == "grill":
            need_ask = False
            if pending != "needs_grilling" or s["pending_gate"] != "needs_grilling":
                out.append(f"step {i}: the grill runs with the gate needs_grilling kept (pending {pending!r}, step says {s['pending_gate']})")
            grilling = grilled = asked = True
        elif op == "answer":
            if offer is not None and pending is None:
                if offer_yes or offer_no:
                    out.append(f"step {i}: the offer is answered once: a second answer after one was recorded")
                elif s["kind"] == "yes" and s["outcome"] == "accepted":
                    offer_yes = True
                elif s["kind"] == "no" and s["outcome"] == "declined":
                    offer_no = True
                else:
                    out.append(f"step {i}: the offer is answered yes (accepted) or no (declined), got {s['kind']!r}/{s['outcome']!r}")
            elif pending is None:
                out.append(f"step {i}: an answer with no gate pending and no offer open")
            elif pending == "needs_grilling":
                if not grilling:
                    out.append(f"step {i}: an answer at needs_grilling before the grill ran")
                elif (s["kind"], s["outcome"]) != ("grill_answer", "grill_answer"):
                    out.append(f"step {i}: a reply while the grill runs is a grill answer, not {s['kind']!r}/{s['outcome']!r}")
            elif not asked:
                out.append(f"step {i}: an answer to {pending} with no question asked since the gate was set")
            else:
                table = ANSWERS.get(pending, {})
                want_outcome = table.get(s["kind"])
                if want_outcome is None:
                    out.append(f"step {i}: answer kind {s['kind']!r} has no row at {pending} ({sorted(table)})")
                elif s["outcome"] != want_outcome:
                    out.append(f"step {i}: answer kind {s['kind']!r} at {pending} has outcome {want_outcome!r} under the law, "
                               f"the fixture says {s['outcome']!r}")
                elif want_outcome == "re_ask":
                    reask = True
                else:
                    gate_was, pending = pending, None
                    if gate_was == "needs_info":
                        if want_outcome == "second_pass":
                            need_dispatch = (passes + 1, ["reporter_info"], False)
                        else:
                            resolved, want_value = "needs-info", "ended"
                    elif gate_was == "wontfix_confirm":
                        confirmed = want_outcome == "confirmed"
                        resolved, want_value = ("wontfix" if confirmed else "ready-for-human"), "completed"
                    elif gate_was == "triage_grill_cap":
                        if want_outcome == "final_pass":
                            need_dispatch, no_more_grilling = (passes + 1, ["domain_answer"], False), True
                        else:
                            resolved, want_value = "ready-for-human", "ended"
                    elif gate_was == FAILED:
                        if want_outcome == "retried":
                            need_dispatch = (failed_pass, [], True)
                        else:
                            resolved, want_value = "N/A", "failed"
        elif op == "design_saved":
            if pending != "needs_grilling" or not grilling or not grilled:
                out.append(f"step {i}: the design was saved with no grill running at needs_grilling")
            if not DESIGN_RE.match(s["path"]) or s["captured_in"] != "results.triage.design_file":
                out.append(f"step {i}: the design must be docs/plans/YYYY-MM-DD-<slug>-design.md captured in results.triage.design_file")
            grilling, pending, need_dispatch = False, None, (passes + 1, ["design_path"], False)
        elif op == "grill_ended_without_design":
            if not grilling:
                out.append(f"step {i}: grill_ended_without_design with no grill running")
            grilling, pending, resolved, want_value = False, None, "ready-for-human", "ended"
        elif op == "pass_dispatched":
            if need_dispatch is None:
                out.append(f"step {i}: a pass dispatched with no resume, grill or retry asking for it")
            else:
                want_pass, want_req, want_retry = need_dispatch
                if (s["pass"], s["requirements"], s["retry"]) != (want_pass, want_req, want_retry):
                    out.append(f"step {i}: the dispatch must be pass {want_pass} with {want_req} (retry {want_retry}), "
                               f"got pass {s['pass']} with {s['requirements']} (retry {s['retry']})")
                need_agent = want_pass
            if not s["same_workflow"]:
                out.append(f"step {i}: the pass is dispatched on a new workflow: it must be the same workflow, never a new artifact")
            need_dispatch = None
        elif op in ("out_of_scope_written", "out_of_scope_kept"):
            if op == "out_of_scope_written":
                records += 1
                if s["writer"] != "router":
                    out.append(f"step {i}: .out-of-scope/ is written by the router, not the {s['writer']}")
                if s["exists"]:
                    out.append(f"step {i}: an existing .out-of-scope/ file is never overwritten")
            else:
                kept += 1
            if not confirmed or terminal:
                out.append(f"step {i}: the .out-of-scope/ record is written only after \"yes\" at wontfix_confirm and before the terminal status")
            if not rejected_enhancement(last):
                out.append(f"step {i}: a record is written only for a rejected enhancement "
                           "(not a bug, already-implemented:, duplicate: or prior-rejection:)")
            if not SLUG_RE.fullmatch(s["slug"]):
                out.append(f"step {i}: the slug {s['slug']!r} does not match {SLUG_PATTERN}")
            if records + kept > 1:
                out.append(f"step {i}: more than one .out-of-scope/ record")
        elif op == "status":
            if pending or grilling:
                out.append(f"step {i}: a terminal status while {pending or 'the grill'} is pending")
            if resolved is None:
                out.append(f"step {i}: a terminal status with no resolved state (the law gives none yet)")
            elif s["state"] != resolved or s["value"] != want_value:
                out.append(f"step {i}: the terminal status is {want_value}/{resolved} under the law, got {s['value']}/{s['state']}")
            if confirmed and rejected_enhancement(last) and not (records or kept):
                out.append(f"step {i}: a confirmed rejected enhancement ends with no .out-of-scope/ record")
            terminal, need_status = True, False
        elif op in ("memory_task_created", "memory_finalized"):
            if not terminal:
                out.append(f"step {i}: {op} before a terminal status")
            if pending or grilling:
                out.append(f"step {i}: {op} while {pending or 'the grill'} is pending")
            if op == "memory_finalized" and not memory_task:
                out.append(f"step {i}: memory_finalized without memory_task_created")
            if (op == "memory_task_created" and memory_task) or (op == "memory_finalized" and memory):
                out.append(f"step {i}: {op} twice: the Memory Update runs once, at the terminal state")
            memory_task = memory_task or op == "memory_task_created"
            memory = memory or op == "memory_finalized"
        elif op == "offer":
            want_target = "BUILD" if last and last["category"] == "enhancement" else "DEBUG"
            if not memory or resolved != "ready-for-agent":
                out.append(f"step {i}: an offer needs memory_finalized and a ready-for-agent state, not {resolved!r} (ready-for-human, "
                           "needs-info, wontfix and failure end with no offer)")
            if offers:
                out.append(f"step {i}: the handoff is asked once, never again")
            if s["target"] != want_target:
                out.append(f"step {i}: a {last['category'] if last else '?'} is offered {want_target}, not {s['target']}")
            offers, offer = offers + 1, s
            need_decline = not s["available"]
        elif op == "handoff_accepted":
            if not offer_yes:
                out.append(f"step {i}: a handoff accepted with no user yes after the offer (JUST_GO never auto-accepts)")
            if accepted or declined:
                out.append(f"step {i}: a handoff accept or decline is recorded once per offer, never twice or both")
            if offer is not None and s["target"] != offer["target"]:
                out.append(f"step {i}: the handoff accepts {s['target']} but the offer was {offer['target']}")
            accepted = True
        elif op == "handoff_declined":
            need_decline = False
            if accepted or declined:
                out.append(f"step {i}: a handoff accept or decline is recorded once per offer, never twice or both")
            if offer is None:
                out.append(f"step {i}: a decline with no offer made")
            elif s["reason"] == "non_interactive":
                if offer["available"] or s["detail"] not in ("tool_unavailable", "tool_error", "no_answer"):
                    out.append(f"step {i}: non_interactive is recorded only when the host cannot ask, with detail tool_unavailable|tool_error|no_answer")
            elif s["reason"] == "user_declined":
                if not offer_no:
                    out.append(f"step {i}: user_declined needs the user's no after the offer")
            else:
                out.append(f"step {i}: decline reason {s['reason']!r} is not non_interactive or user_declined")
            declined = True
        elif op == "handoff":
            handoffs += 1
            if declined:
                out.append(f"step {i}: a declined handoff is never minted or re-offered")
            want_target = "BUILD" if last and last["category"] == "enhancement" else "DEBUG"
            if not (memory and accepted and s["target"] == want_target and s["input_kind"] == "brief"):
                out.append(f"step {i}: the handoff is {want_target}, after memory_finalized and a recorded accept, with the brief as input: {s}")
    if reask:
        out.append("the scenario ends on a re-ask with no repeated question")
    for label, left in (("a pass dispatch", need_dispatch), ("the dispatched agent", need_agent), ("a gate", need_gate)):
        if left is not None:
            out.append(f"the scenario ends before {label}")
    if need_ask or need_status or need_decline:
        out.append("the scenario ends with a gate unasked, a TRIAGED result with no status or an offer with no decline")
    if pending:
        out.append(f"the scenario ends with {pending} still pending")
    if not terminal:
        out.append("the transcript ends before a terminal status")
    elif not memory:
        out.append("the scenario ends with a terminal status and no memory_finalized: the Memory Update runs at every terminal state")
    if resolved == "ready-for-agent" and not offers:
        out.append("a ready-for-agent result ended with no ask-once offer")
    if offer is not None and not (accepted or declined):
        out.append("the offer was never answered by a recorded accept or decline")
    path = "handoff" if handoffs else "failed" if want_value == "failed" else "completed_no_handoff"
    if path != exp["path"]:
        out.append(f"the transcript ends on path {path!r}, the fixture expects {exp['path']!r}")
    if resolved != exp["state"]:
        out.append(f"the transcript ends in state {resolved!r}, the fixture expects {exp['state']!r}")
    if bool(handoffs) != exp["child_minted"]:
        out.append(f"child minted={bool(handoffs)}, the fixture expects {exp['child_minted']!r}")
    if passes != exp["passes"]:
        out.append(f"{passes} agent passes, the fixture expects {exp['passes']}")
    if bool(records) != exp["record_written"]:
        out.append(f"out-of-scope record written={bool(records)}, the fixture expects {exp['record_written']!r}")
    if handoffs > 1:
        out.append("more than one handoff")
    return [f"{name}: {p}" for p in out + hand.pp4_problems(steps)]
