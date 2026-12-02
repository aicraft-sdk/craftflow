#!/usr/bin/env python3
"""H9 replay checks for the QA grants negotiation, the grant gate and the preflight law (called from craftflow_route_replay_qa.py).

They extend `qa-planning-replay.json` with a `grants` list of scenarios of two kinds, each a transcript of the router's observable ops:
  negotiation  measure what the run needs, ask at most ONE question, record `qa.negotiation` (all seven grants) and log `negotiation_recorded`.
               No needed grant: no question, every grant `ask`. A needed grant is asked even under JUST_GO (FR-007, OD-10: never automatic).
               A non-interactive host cannot answer: no question, the grants stay `ask`, `declined: non_interactive` is recorded.
  gate         the preflight and grant gates: `phase_cursor` is set before the dispatch, the return lands in its own results slot, ONE batched
               question per BLOCKED return that covers every non-empty list, a fresh re-dispatch after the answer, and after two re-dispatches the
               third BLOCKED return raises the human-action stop instead of a question or a fourth dispatch.
The checks read the live stage file `qa-preflight-and-grants.md` for its pinned sentences.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

PREFLIGHT = "skills/craftflow-router/references/qa-preflight-and-grants.md"
FILE_CAP = 18_500
GRANTS = ("mcp_servers", "settings_changes", "db_access", "package_install", "service_start", "external_network", "writes_outside_allowlist")
STATES = ("granted", "denied", "ask")
DETAILS = ("tool_unavailable", "tool_error", "no_answer")
SLOTS = {"qa-preflight": "results.qa_preflight", "qa-build": "results.qa_harness_builder"}
CAP_STOP = "qa_preflight_blocked_cap"
FAILURE_GATE = "qa_harness_builder_failed"  # the requesting agent's `{agent}_failed` (route-advisory failure law)

DOC_PINS = (
    "### QA grants negotiation", "### QA Grants block", "### QA grant gate", "### QA preflight\n", "### QA preflight batched ask",
    "### QA setup record", "mcp_servers, settings_changes, db_access, package_install, service_start, external_network, writes_outside_allowlist",
    "granted|denied|ask", "`qa.negotiation`", "`negotiation_recorded`", "never automatic", "`declined: non_interactive`",
    "`qa_grant_needed`", "`qa.negotiation.pending_grant`", "`grant_requested`", "`grant_recorded`", "exactly one", "`phase_cursor`",
    "`phase:qa-preflight`", "`results.qa_preflight`", "never `results.qa_harness_builder`", "`qa_preflight_human_prerequisites`",
    "`preflight_blocked`", "`qa_preflight_blocked_cap`", "2 re-dispatches", "templates/qa-setup.template.md",
    ".craftflow/qa/env/{env_key}/setup.md", "Do NOT ask the user anything", "Plan within these grants", "NEEDS_CLARIFICATION",
)

STR, NSTR, LIST, DICT, BOOL, INT = (str,), (str, type(None)), (list,), (dict,), (bool,), (int,)
STEP_KEYS: Dict[str, Dict[str, Tuple[type, ...]]] = {
    "measure": {"needed": LIST}, "question": {"gate": STR}, "answer": {}, "decline": {"reason": STR, "detail": STR},
    "record": {"grants": DICT, "approval": STR}, "event": {"name": STR}, "cursor": {"value": STR}, "dispatch": {"phase": STR},
    "return": {"phase": STR, "status": STR, "prereqs": INT, "currency": INT, "grants": INT}, "persist": {"key": STR},
    "gate": {"pending_gate": STR}, "stop": {"gate": STR}, "unblock": {"task": STR}, "failure": {"event": STR, "pending_gate": STR},
}
SCENARIO_KEYS = {"name": STR, "kind": STR, "just_go": BOOL, "interactive": BOOL, "expected": DICT, "steps": LIST}


PREFLIGHT_CAP_RE = re.compile(r"\*\*Cap: (\d+) re-dispatches, then the `human_action` stop")
GATE_CAP_RE = re.compile(r"\*\*Cap: (\d+) re-dispatches per phase,")


def dispatch_cap(text: str) -> Optional[int]:
    """The preflight re-dispatch cap, read from the law's own `**Cap: N re-dispatches, then the `human_action` stop` sentence."""
    found = PREFLIGHT_CAP_RE.findall(text)
    return int(found[0]) if len(found) == 1 and int(found[0]) >= 1 else None  # exactly one sentence, a cap of at least 1


def cap_problems(read: Callable[[str], str]) -> List[str]:
    text = read(PREFLIGHT)
    cap, gate = dispatch_cap(text), GATE_CAP_RE.findall(text)
    if cap is None or len(gate) != 1:
        return [f"{PREFLIGHT} needs exactly one preflight and one grant-gate `**Cap: N re-dispatches` sentence, with N >= 1"]
    return [] if int(gate[0]) == cap else [f"the grant-gate cap {gate[0]} differs from the preflight cap {cap}"]


def pin_problems(read: Callable[[str], str]) -> List[str]:
    text = read(PREFLIGHT)
    out = [f"{PREFLIGHT} lacks the pinned text {pin!r}" for pin in DOC_PINS if pin not in text]
    if "(pending)" in text or "Not yet used" in text or len(text.encode("utf-8")) > FILE_CAP:
        out.append(f"{PREFLIGHT} is still a stub or over {FILE_CAP} B ({len(text.encode('utf-8'))})")
    return out


def shape(grants: Any) -> List[str]:
    if not isinstance(grants, list) or not grants:
        return ["fixture needs a non-empty `grants` list"]
    problems: List[str] = []
    dicts = [sc for sc in grants if isinstance(sc, dict)]
    for kind in ("negotiation", "gate"):
        if not any(sc.get("kind") == kind for sc in dicts):
            problems.append(f"grants need at least one `{kind}` scenario")
    for mode in (True, False):
        if not any(sc.get("kind") == "negotiation" and sc.get("just_go") is mode and sc.get("interactive") is True for sc in dicts):
            problems.append(f"grants need an interactive negotiation with just_go {str(mode).lower()}")
    if not any(sc.get("kind") == "negotiation" and sc.get("interactive") is False for sc in dicts):
        problems.append("grants need a non-interactive negotiation")
    for sc in grants:
        if not isinstance(sc, dict):
            problems.append(f"grants scenario {sc!r} is not an object")
            continue
        for key, types in SCENARIO_KEYS.items():
            if not isinstance(sc.get(key), types) or (isinstance(sc.get(key), (str, list)) and not sc[key]):
                problems.append(f"grants scenario {sc.get('name')!r}: `{key}` is missing or mistyped")
        for i, step in enumerate(sc.get("steps") or []):
            spec = STEP_KEYS.get(step.get("op")) if isinstance(step, dict) else None
            if spec is None:
                problems.append(f"grants scenario {sc.get('name')!r} step {i}: unknown op {step!r}")
                continue
            for key, types in spec.items():
                if key not in step or not isinstance(step[key], types):
                    problems.append(f"grants scenario {sc.get('name')!r} step {i} ({step['op']}): `{key}` is missing or mistyped")
    return problems


def negotiation_problems(sc: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    jg, interactive, exp = sc["just_go"], sc["interactive"], sc["expected"]
    needed: List[str] = []
    asked = answered = declined = False
    answer: Dict[str, Any] = {}
    record: Optional[Dict[str, Any]] = None
    events = 0
    for i, s in enumerate(sc["steps"]):
        op = s["op"]
        if op == "measure":
            needed = list(s["needed"])
            if any(n not in GRANTS for n in needed):
                out.append(f"step {i}: measured an unknown grant in {needed}")
        elif op == "question":
            if asked:
                out.append(f"step {i}: a second negotiation question")
            if not needed:
                out.append(f"step {i}: a question although the measurement shows no needed grant")
            if not interactive:
                out.append(f"step {i}: a question on a non-interactive host")
            asked = True
        elif op == "answer":
            answered = asked
            answer = dict(s.get("grants") or {})
            if not asked:
                out.append(f"step {i}: an answer without a question")
        elif op == "decline":
            declined = True
            if interactive or s["reason"] != "non_interactive" or s["detail"] not in DETAILS or asked:
                out.append(f"step {i}: a decline needs a non-interactive host, reason non_interactive and a detail of {DETAILS}")
        elif op == "record":
            record = s
            if sorted(s["grants"]) != sorted(GRANTS) or any(v not in STATES for v in s["grants"].values()):
                out.append(f"step {i}: the record must carry all seven grants as granted|denied|ask")
        elif op == "event" and s["name"] == "negotiation_recorded":
            events += 1
            if record is None:
                out.append(f"step {i}: negotiation_recorded before qa.negotiation was persisted")
        elif op not in ("event", "measure"):
            out.append(f"step {i}: op {op!r} is not part of a negotiation")
    questions = int(asked)
    if events != 1:
        out.append(f"negotiation_recorded logged {events} times, expected once")
    if needed and interactive and not asked:
        out.append("a needed grant was not asked" + (" (JUST_GO never takes a proposed grant)" if jg else ""))
    if needed and not interactive and not declined:
        out.append("a non-interactive host with a needed grant must record the decline")
    if record is not None:
        for name, state in record["grants"].items():
            if state == "granted" and not (answered and answer.get(name) == "granted"):
                out.append(f"{name} recorded granted without the user's answer (grants are never automatic)")
            if name not in needed and state != "ask":
                out.append(f"{name} was not needed and must be recorded `ask`, not {state}")
            if not (asked and answered) and state != "ask":
                out.append(f"{name} recorded {state} although nothing was answered: every grant stays `ask`")
        if not asked and record["approval"] != "wait":
            out.append("without a question the approval policy stays `wait`")
        derived = {"questions": questions, "grants": record["grants"], "approval": record["approval"],
                   "declined": "non_interactive" if declined else None}
        for key, value in derived.items():
            if exp.get(key, "<absent>") != value:
                out.append(f"fixture expectation: {key} {exp.get(key, '<absent>')!r}, the transcript derives {value!r}")
    else:
        out.append("the transcript never records qa.negotiation")
    return [f"{sc['name']}: {p}" for p in out]


def gate_problems(sc: Dict[str, Any], cap: int = 2) -> List[str]:
    out: List[str] = []
    jg, exp = sc["just_go"], sc["expected"]
    cursor: Optional[str] = None
    dispatches = {"qa-preflight": 0, "qa-build": 0}
    questions = 0
    stop: Optional[str] = None
    open_return: Optional[Dict[str, Any]] = None
    need_covers: Optional[List[str]] = None
    asked_for_return = persisted = answered = False
    phase = ""
    events: List[str] = []
    gate_seen: Optional[str] = None
    ended = False
    for i, s in enumerate(sc["steps"]):
        op = s["op"]
        if ended:
            out.append(f"step {i}: {op} after the transcript ended")
            continue
        if op == "cursor":
            cursor = s["value"]
        elif op == "dispatch":
            phase = s["phase"]
            if phase not in dispatches:
                out.append(f"step {i}: unknown phase {phase!r}")
                continue
            if open_return is not None and open_return.get("repeat"):
                out.append(f"step {i}: a repeated-grant request is a failure of the agent: no re-dispatch")
            elif open_return is not None and not (asked_for_return and answered):
                out.append(f"step {i}: re-dispatch before the batched question was answered")
            if phase == "qa-preflight" and cursor != "qa-preflight":
                out.append(f"step {i}: qa-preflight dispatched with phase_cursor {cursor!r}, it must be set to qa-preflight first")
            dispatches[phase] += 1
            if dispatches[phase] > cap + 1:
                out.append(f"step {i}: a fourth {phase} dispatch (the cap is {cap} re-dispatches)")
            open_return, asked_for_return, persisted, answered, events, gate_seen = None, False, False, False, [], None
        elif op == "return":
            open_return = s
            asked_for_return = persisted = False
            events, gate_seen = [], None
            if s.get("repeat") and not (s["status"] == "BLOCKED" and s["grants"]):
                out.append(f"step {i}: `repeat` marks a BLOCKED return that requests a grant")
            need_covers = [name for name, n in (("prerequisites", s["prereqs"]), ("currency", s["currency"]), ("grants", s["grants"])) if n]
            if s["phase"] != phase:
                out.append(f"step {i}: a {s['phase']} return without its dispatch")
            if s["status"] == "PASS" and need_covers:
                out.append(f"step {i}: a PASS return carries gate lists {need_covers}")
            if s["status"] == "BLOCKED" and not need_covers:
                out.append(f"step {i}: a BLOCKED return with no prerequisite, currency or grant entry is not a gate")
        elif op == "persist":
            persisted = True
            want = SLOTS.get(phase)
            if s["key"] != want:
                out.append(f"step {i}: the {phase} return is stored at {s['key']!r}, it belongs at {want!r}")
        elif op == "event":
            events.append(s["name"])
        elif op == "gate":
            gate_seen = s["pending_gate"]
        elif op == "question":
            questions += 1
            if open_return is not None and open_return.get("repeat"):
                out.append(f"step {i}: a repeated-grant request raises no question")
                continue
            if open_return is None or open_return["status"] != "BLOCKED":
                out.append(f"step {i}: a question without a BLOCKED return")
                continue
            if asked_for_return:
                out.append(f"step {i}: a second question for one BLOCKED return")
            asked_for_return = True
            covers = sorted(s.get("covers") or [])
            if covers != sorted(need_covers or []):
                out.append(f"step {i}: the question covers {covers}, the return carries {sorted(need_covers or [])}")
            preflight_gate = phase == "qa-preflight" and bool(set(need_covers or []) & {"prerequisites", "currency"})
            want_gate = "qa_preflight_human_prerequisites" if preflight_gate else "qa_grant_needed"
            if s["gate"] != want_gate or gate_seen != want_gate:
                out.append(f"step {i}: the question runs under {s['gate']!r} (pending_gate {gate_seen!r}), expected {want_gate!r}")
            want_events = (["preflight_blocked"] if preflight_gate else []) + (["grant_requested"] if "grants" in (need_covers or []) else [])
            if sorted(events) != sorted(want_events):
                out.append(f"step {i}: events {events}, expected {want_events}")
        elif op == "answer":
            answered = asked_for_return
            if not asked_for_return:
                out.append(f"step {i}: an answer without a question")
        elif op == "stop":
            stop = s["gate"]
            if phase != "qa-preflight" or stop != CAP_STOP or dispatches[phase] != cap + 1 or open_return is None or open_return["status"] != "BLOCKED":
                out.append(f"step {i}: the cap stop {stop!r} belongs to the third BLOCKED qa-preflight return only")
            if asked_for_return:
                out.append(f"step {i}: the cap stop must replace the question, not follow it")
            ended = True
        elif op == "failure":
            if open_return is None or not open_return.get("repeat"):
                out.append(f"step {i}: the failure gate follows a repeated-grant request only")
            if s["event"] != "failure_stop_gate" or s["pending_gate"] != FAILURE_GATE:
                out.append(f"step {i}: the failure records failure_stop_gate with pending_gate {FAILURE_GATE!r}, got {s['event']!r} / {s['pending_gate']!r}")
            stop = s["pending_gate"]
            ended = True
        elif op == "unblock":
            if open_return is None or open_return["status"] != "PASS" or not persisted:
                out.append(f"step {i}: unblock without a stored PASS return")
            ended = True
        else:
            out.append(f"step {i}: op {op!r} is not part of a gate transcript")
        if op == "return" and open_return is not None and open_return["status"] == "BLOCKED" and dispatches.get(phase, 0) == cap + 1 \
                and phase == "qa-preflight" and not any(x["op"] == "stop" for x in sc["steps"][i + 1:]):
            out.append(f"step {i}: the third BLOCKED qa-preflight return must raise the {CAP_STOP} stop")
    if not ended:
        out.append("the transcript neither unblocks the next phase nor stops")
    derived = {"questions": questions, "stop": stop, "dispatches": dispatches.get("qa-preflight", 0) + dispatches.get("qa-build", 0)}
    for key, value in derived.items():
        if exp.get(key, "<absent>") != value:
            out.append(f"fixture expectation: {key} {exp.get(key, '<absent>')!r}, the transcript derives {value!r}")
    if jg and questions == 0 and any(s["op"] == "return" and s["status"] == "BLOCKED" for s in sc["steps"]) and stop is None:
        out.append("a BLOCKED return under JUST_GO still raises its question")
    return [f"{sc['name']}: {p}" for p in out]


def check_grants(fixture: Dict[str, Any], read: Callable[[str], str]) -> List[Tuple[str, List[str]]]:
    scenarios = fixture.get("grants") or []
    neg = [p for sc in scenarios if sc.get("kind") == "negotiation" for p in negotiation_problems(sc)]
    cap = dispatch_cap(read(PREFLIGHT))
    gate = cap_problems(read) + ([p for sc in scenarios if sc.get("kind") == "gate" for p in gate_problems(sc, cap)] if cap is not None else [])
    return [
        ("grants negotiation transcripts (never automatic, one question, non-interactive decline)", neg),
        ("preflight and grant gate transcripts (cursor, slot, one batched question, cap of 2)", gate),
        ("grants and preflight doc pins", pin_problems(read)),
    ]


def read_root(root: Path) -> Callable[[str], str]:
    return lambda rel: (root / rel).read_text(encoding="utf-8")
