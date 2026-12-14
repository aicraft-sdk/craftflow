#!/usr/bin/env python3
"""H7 TRIAGE replay, part 1: the pinned law (doc, fragment and Cursor pins, gate rows), the fixture schema and the agent
contract helpers that run the REAL validator. Split out of craftflow_route_replay_triage.py by the file-size ratchet;
behaviour unchanged. The public surface is craftflow_route_replay_triage.py's."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from craftflow_contract_validate_triage import mask_inert

ROUTE = "skills/_shared/route-triage.md"
GRAPH = "skills/craftflow-router/references/triage-workflow.md"
KERNEL = "skills/craftflow-router/references/workflow-kernel.md"  # router sections 5-12 (lean step 5 slice 2)
PROTOCOL = "skills/_shared/router-protocol.md"
START = "skills/craftflow-router/references/workflow-start.md"
CURSOR_ROUTES = "skills/cursor-router/references/routes.md"
CURSOR_SKILL = "skills/cursor-router/SKILL.md"
AGENT = "agents/triage-agent.md"
FILE_CAP = 18_500
DESIGN_RE = re.compile(r"^docs/plans/\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*-design\.md$")
SLUG_PATTERN = "^[a-z0-9][a-z0-9-]*$"  # pinned verbatim in route-triage.md `### TRIAGE out-of-scope record`; applied with fullmatch
SLUG_RE = re.compile(SLUG_PATTERN)
BRIEF_KINDS = ("valid", "outside", "none")
# after the terminal status only the Memory Update, the handoff offer and its answers may follow
AFTER_TERMINAL = ("announce", "mint", "agent", "gate", "question", "grill", "grill_ended_without_design", "design_saved", "pass_dispatched",
                  "out_of_scope_written", "out_of_scope_kept", "status")
FAILED = "triage_agent_failed"
NO_RECORD_PREFIXES = ("already-implemented:", "duplicate:", "prior-rejection:")
STATES = ("needs-info", "ready-for-agent", "ready-for-human", "wontfix", "N/A")

# (file, pinned text): each must appear verbatim in the live file; each is proven by a mutated-copy control in the test.
DOC_PINS = (
    (ROUTE, "### TRIAGE preparation"),
    (ROUTE, "### TRIAGE states"),
    (ROUTE, "### TRIAGE brief"),
    (ROUTE, "### TRIAGE pauses"),
    (ROUTE, "### TRIAGE grill"),
    (ROUTE, "### TRIAGE out-of-scope record"),
    (ROUTE, "### TRIAGE contract validation"),
    (ROUTE, "### TRIAGE terminal and handoff"),
    (ROUTE, "### TRIAGE phases"),
    (ROUTE, "The only TRIAGE phase tokens are `triage` and `memory-finalize`."),
    (ROUTE, "Dispatch the agent with effort `medium`: append the `medium` steering directive as the last line of `## Task Context` and "
            "record it in `telemetry.effort`."),
    (ROUTE, "It never edits product code, never posts to an issue tracker (the agent only drafts a comment for the user) and never "
            "writes `.out-of-scope/` itself."),
    (ROUTE, "Run every `scripts/` helper named here from the loaded plugin (the router skill's Base directory + `/../../scripts`), never "
            "from the installed copy, which may be older."),
    (ROUTE, "The agent decides by its autonomous-transform table: a wontfix is a STOP (the agent never closes an issue itself), a bug "
            "it cannot reproduce is `NEEDS_INFO`, and domain ambiguity is `NEEDS_GRILLING`."),
    (ROUTE, "Every pause sets `pending_gate`, asks one question and ends the turn. None is automatic, JUST_GO included: under JUST_GO "
            "the route still pauses at `needs_info`, `wontfix_confirm` and `triage_grill_cap`, and runs the grill as PLAN brainstorming runs it."),
    (ROUTE, "Each question must have been asked before its reply counts as an answer."),
    (ROUTE, "`needs_info`: ask the agent's `NEEDS_INFO_QUESTIONS` in one message."),
    (ROUTE, "`wontfix_confirm`: show `WONTFIX_REASON` and the draft comment and ask for \"yes\" or \"no\"."),
    (ROUTE, "Any reply other than \"end\" or \"stop\" is the reporter's information: append it to the triage input in `## Requirements`, "
            "clear `pending_gate` and dispatch a second `phase:triage` task on the same workflow, never a new artifact or mint."),
    (ROUTE, "\"end\" or \"stop\" is terminal with state `needs-info` (terminal memory, no handoff)."),
    (ROUTE, "\"yes\" confirms: write the `.out-of-scope/` record (below), then terminal with state `wontfix`."),
    (ROUTE, "\"no\" is terminal with state `ready-for-human`, no record. Any other reply is re-asked verbatim with `pending_gate` kept."),
    (ROUTE, "While the grill runs every reply is a grill answer and the gate stays `needs_grilling`; it clears only when the design file "
            "`docs/plans/YYYY-MM-DD-<slug>-design.md` is saved and captured in `results.triage.design_file`."),
    (ROUTE, "Then run the second `phase:triage` pass on the same workflow with the design path and the line \"No more grilling\" in "
            "`## Requirements`."),
    (ROUTE, "A grill that ends with no design file is terminal with state `ready-for-human`."),
    (ROUTE, "A second `NEEDS_GRILLING` (from that second pass) is a human-action stop: set `pending_gate` to `triage_grill_cap`, run no "
            "third grill and ask the user for the domain answer."),
    (ROUTE, "Any reply other than \"end\" runs one final `phase:triage` pass with the reply and \"No more grilling\" in `## Requirements`; "
            "\"end\" is terminal with state `ready-for-human`."),
    (ROUTE, "A `NEEDS_GRILLING` from the final pass, or from any pass after it (a retry or a resumed `needs_info`), is a "
            "`triage_agent_failed` stop."),
    (ROUTE, "Only the router writes `.out-of-scope/{slug}.md`, only after \"yes\" at `wontfix_confirm`, and only for a rejected "
            "enhancement: `CATEGORY` enhancement and a `WONTFIX_REASON` that does not start `already-implemented:`, `duplicate:` or "
            "`prior-rejection:`."),
    (ROUTE, "The slug is the lower-case, hyphenated concept and matches `^[a-z0-9][a-z0-9-]*$`; the router writes only "
            "`.out-of-scope/{slug}.md`, never another path, and the file holds the concept, the reason and the issue reference."),
    (ROUTE, "A `WONTFIX_REASON` is free text or starts exactly `already-implemented:`, `duplicate:` or `prior-rejection:` followed by text; "
            "the validator rejects any other spelling of those prefixes, because the router reads the prefix."),
    (ROUTE, "An existing file is never overwritten. A declined, ended or failed WONTFIX writes nothing."),
    (ROUTE, "Those three, and every bug, end with no record; an already-implemented issue is answered by pointing at the code in the "
            "reason."),
    (ROUTE, "Extract the agent's `verdict:`/`rationale:` block and validate it with `scripts/craftflow_contract_validate_pilot.py --agent "
            "triage-agent --workflow-uuid {workflow_uuid} --project {PROJECT_ROOT}`, which also checks the cross-field rules: STATUS and "
            "STATE pair up, `NEEDS_INFO` has at least one question, `ready-for-agent` has `BRIEF_PATH` equal to "
            "`.craftflow/triage/{workflow_uuid}/brief.md` exactly with the file on disk (a non-empty regular file, not a symlink, with an "
            "`Acceptance criteria` heading), and `BRIEF_PATH` outside that folder is invalid."),
    (ROUTE, "A contract that is missing, rejected by the validator or answers the final pass with `NEEDS_GRILLING` is an agent failure: "
            "set `pending_gate` to `triage_agent_failed` and follow the failure law of `_shared/route-advisory.md`."),
    (ROUTE, "Run the Memory Update at that point and not before."),
    (ROUTE, "When the parent has logged `memory_finalized` and the state is `ready-for-agent`, ask once, by `_shared/route-advisory.md`: "
            "BUILD for an enhancement or DEBUG for a bug, with the brief as input (`--input {brief_path} --input-kind brief --source-route TRIAGE`)."),
    (ROUTE, "JUST_GO never accepts it, and a host that cannot ask records `handoff_declined` with `non_interactive`."),
    (ROUTE, "ready-for-human, needs-info, wontfix and failure end with no offer. A declined handoff is never re-offered."),
    (GRAPH, "--workflow-type TRIAGE --phase triage"),
    (GRAPH, "kind:agent\\norigin:router\\nphase:triage\\nplan:N/A"),
    (GRAPH, "Every later pass (after `needs_info`, after the grill, the final pass after `triage_grill_cap`, a retry) is another task of "
            "this template on the same workflow with `reason:Second pass` and the new input in `## Requirements`; never mint again."),
    (GRAPH, "--agent triage-agent --workflow-uuid {workflow_uuid} --project {PROJECT_ROOT}"),
    (GRAPH, "Act on the valid state as `_shared/route-triage.md` says: show the brief path and the draft comment for a `TRIAGED` result; "
            "pause at `needs_info`, `wontfix_confirm` or `triage_grill_cap` and end the turn (never automatic, JUST_GO included: under "
            "JUST_GO the route still pauses); run the grill for the first `NEEDS_GRILLING`, then the second pass with \"No more "
            "grilling\" in `## Requirements`."),
    (GRAPH, "A grill that ends with no design file is terminal with state `ready-for-human`, and a `NEEDS_GRILLING` from the final pass "
            "or any pass after it is `triage_agent_failed`, not a third grill."),
    (GRAPH, "On \"yes\" at `wontfix_confirm` write the `.out-of-scope/` record yourself, only for a rejected enhancement (a "
            "`WONTFIX_REASON` that does not start `already-implemented:`, `duplicate:` or `prior-rejection:`) and never over an existing "
            "file, under a slug matching `^[a-z0-9][a-z0-9-]*$`; \"no\" writes nothing and ends in state `ready-for-human`; any other "
            "reply is re-asked verbatim."),
    (GRAPH, "The agent never writes `.out-of-scope/`."),
    (GRAPH, "Create the Memory Update task only at a terminal state (completed, `needs-info` ended, declined, `ready-for-human`, or "
            "`workflow_failed`), never while a gate or failure stop is pending."),
    (GRAPH, "A memory target file that does not exist yet is created first from the `craftflow:session-memory` template, and is never a "
            "reason to stop before `memory_finalized`:"),
    (GRAPH, "Completion is router-owned under task-tool fallback: when `capabilities.task_tools_available` is false follow "
             "`references/task-tool-fallback.md`, and mark the agent task completed from its validated Router Contract."),
    (GRAPH, "--target {BUILD|DEBUG} --input {brief_path} --input-kind brief --source-route TRIAGE --accepted-answer {accepted_event_id}"),
    (GRAPH, "A host that cannot ask records `handoff_declined` with `non_interactive` and mints nothing."),
    (KERNEL, "### TRIAGE pointer"),
    (KERNEL, "An issue-triage request: first print `-> TRIAGE workflow (signals: ...)`, then `Read()` `skills/_shared/route-triage.md` and "
             "`references/triage-workflow.md`."),
    (PROTOCOL, "| `triage` | `craftflow:triage-agent` |"),
)

# Command or template fragments (a flag, a task-template line) pinned verbatim: they have no sentence start, so the anchor rule skips
# exactly these. Every other pin starts at a sentence start (line start, list or table marker, or after a sentence end).
FRAGMENT_PINS = frozenset({
    "--workflow-type TRIAGE --phase triage",
    "kind:agent\\norigin:router\\nphase:triage\\nplan:N/A",
    "--agent triage-agent --workflow-uuid {workflow_uuid} --project {PROJECT_ROOT}",
    "--target {BUILD|DEBUG} --input {brief_path} --input-kind brief --source-route TRIAGE --accepted-answer {accepted_event_id}",
})
# Expected number of occurrences of a pin in its file (default 1; a pin that must repeat is listed here with its count).
PIN_COUNTS: Dict[Tuple[str, str], int] = {}
_SENTENCE_START_RE = re.compile(r"(?:\A|\n)(?:(?:[-*>]|\d+\.|\|) )?\Z|[.!?][\"')`*]*\s+\Z")
# End anchor: a pin that ends in a sentence terminator is followed by whitespace or the end; any other pin (a heading, a table row)
# is followed by the end of its line, a table pipe, or the terminator of the sentence it ends.
_PIN_ENDS_SENTENCE_RE = re.compile(r"[.!?][\"')`*]*\Z")
_AFTER_SENTENCE_RE = re.compile(r"\s|\Z")
_AFTER_NONSENTENCE_RE = re.compile(r"[ \t]*(?:\n|\r|\Z|\|)|[.!?][\"')`*]*(?:\s|\Z)")

# `### Cursor route gate answers` rows for the TRIAGE pause gates: gate -> ((reply cell, texts its action cell must carry), ...).
# The shared law (route-triage.md `### TRIAGE pauses` and `### TRIAGE grill`), the Claude graph and this table change together; the
# pointer suite (test_cursor_routing_pointer.py (g)) imports this table, so there is one copy of it.
GATE_ROWS: Dict[str, Tuple[Tuple[str, Tuple[str, ...]], ...]] = {
    "needs_info": (
        ('"end" or "stop"', ("`needs-info`", "no handoff", "Memory Update", "clear `pending_gate`")),
        ("any other reply (the reporter's information)", ("`## Requirements`", "same workflow", "never a new artifact",
                                                          "second `phase:triage`", "clear `pending_gate`")),
    ),
    "needs_grilling": (
        ("any reply (the grill is running)", ("grill answer", "stays `needs_grilling`", "second `phase:triage` pass", "same workflow")),
    ),
    "wontfix_confirm": (
        ('"yes"', (".out-of-scope/{slug}.md", "rejected enhancement only", "`wontfix`", "no handoff", "clear `pending_gate`")),
        ('"no"', ("`ready-for-human`", "no `.out-of-scope/` record", "no handoff", "clear `pending_gate`")),
        ("anything else", ("re-ask", "verbatim", "keep `pending_gate`")),
    ),
    "triage_grill_cap": (
        ('"end"', ("`ready-for-human`", "no handoff", "Memory Update", "clear `pending_gate`")),
        ("any other reply (the user's domain answer)", ("final `phase:triage` pass", "No more grilling", "no third grill", "clear `pending_gate`")),
    ),
}
CURSOR_PINS = ("generalPurpose", "plain text", "`needs_info`", "`needs_grilling`", "`wontfix_confirm`", "`triage_grill_cap`",
               "`triage_agent_failed`", "`cursor-wf.json`", "--host cursor", "route-triage.md", "route-advisory.md", "JUST_GO still pauses",
               "No more grilling", "`results.triage.design_file`", "`already-implemented:`", "`duplicate:`", "`prior-rejection:`",
               "never over an existing file", "`ready-for-human`", "--source-route TRIAGE", "never posts to an issue tracker",
               "same workflow", "never a new workflow", "a grill that ends with no design file is terminal with state `ready-for-human`",
               "a `NEEDS_GRILLING` from the final pass or any pass after it", "under a slug matching `^[a-z0-9][a-z0-9-]*$`",
               "JUST_GO never accepts it")

STR, NSTR, LIST, DICT, BOOL, INT = (str,), (str, type(None)), (list,), (dict,), (bool,), (int,)
STEP_KEYS: Dict[str, Dict[str, Tuple[type, ...]]] = {
    "announce": {"text": STR}, "mint": {"workflow_type": STR, "phase": STR},
    "agent": {"pass": INT, "status": STR, "category": STR, "state": STR, "verification": STR, "needs_grilling": BOOL, "brief": STR,
              "brief_exists": BOOL, "questions": INT, "reason": NSTR, "outcome": STR},
    "gate": {"pending_gate": STR}, "question": {"gate": STR, "text": STR}, "answer": {"text": STR, "kind": STR, "outcome": STR},
    "grill": {"pending_gate": STR}, "grill_ended_without_design": {}, "design_saved": {"path": STR, "captured_in": STR},
    "pass_dispatched": {"pass": INT, "same_workflow": BOOL, "requirements": LIST, "retry": BOOL},
    "out_of_scope_written": {"slug": STR, "writer": STR, "exists": BOOL}, "out_of_scope_kept": {"slug": STR}, "status": {"value": STR, "state": STR},
    "memory_task_created": {}, "memory_finalized": {}, "offer": {"target": STR, "available": BOOL},
    "handoff_accepted": {"target": STR}, "handoff_declined": {"reason": STR, "detail": NSTR}, "handoff": {"target": STR, "input_kind": STR},
}
SCENARIO_KEYS = {"name": STR, "request": STR, "just_go": BOOL, "expected": DICT, "steps": LIST}
EXPECTED_KEYS = {"path": STR, "state": STR, "child_minted": BOOL, "passes": INT, "record_written": BOOL}
# gate -> {answer kind: outcome}; a kind outside the row of its gate is a named failure, never silently re-asked or accepted
ANSWERS: Dict[str, Dict[str, str]] = {
    "needs_info": {"info": "second_pass", "end": "ended"},
    "wontfix_confirm": {"yes": "confirmed", "no": "declined", "other": "re_ask"},
    "triage_grill_cap": {"domain_answer": "final_pass", "end": "ended"},
    FAILED: {"retry": "retried", "end": "ended", "skip": "re_ask"},
}
SINGLE_ASKED = tuple(ANSWERS)  # gates asked by a `question` step; needs_grilling is asked by the `grill` step


def rd(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def pin_problems(read: Callable[[str], str]) -> List[str]:
    """Every pinned sentence must appear in the live text of its file (`read(rel)` returns the text) exactly the expected number of
    times, outside any code fence or HTML comment (a pin only inside one does not count; a listed fragment may sit in a fence but
    not in a comment), and (unless a listed fragment) start AND end at a sentence boundary: a rewritten lead-in, a sentence that
    continues past the pin, or a duplicated sentence is a named problem."""
    out: List[str] = []
    for rel, pin in DOC_PINS:
        raw = read(rel)
        text = mask_inert(raw, fences=pin not in FRAGMENT_PINS)
        found = text.count(pin)
        if not found:
            if raw.count(pin):
                out.append(f"{rel} has the pinned text {pin!r} only inside a code fence or HTML comment, which does not count")
            else:
                out.append(f"{rel} lacks the pinned text {pin!r}")
            continue
        expected = PIN_COUNTS.get((rel, pin), 1)
        if found != expected:
            out.append(f"{rel} has the pinned text {pin!r} {found} times, expected {expected}")
        if pin in FRAGMENT_PINS:
            continue
        ends_sentence = _PIN_ENDS_SENTENCE_RE.search(pin) is not None
        for match in re.finditer(re.escape(pin), text):
            if not _SENTENCE_START_RE.search(text[:match.start()]):
                out.append(f"{rel} pinned text {pin!r} is not at a sentence start (lead-in {text[max(0, match.start() - 24):match.start()]!r})")
                break
            tail = text[match.end():]
            if not (_AFTER_SENTENCE_RE if ends_sentence else _AFTER_NONSENTENCE_RE).match(tail):
                out.append(f"{rel} pinned text {pin!r} does not end at a sentence boundary (continues {tail[:24]!r})")
                break
    return out


def contract_text(step: Dict[str, Any], uuid: str) -> str:
    """The Router Contract a triage `agent` step stands for (every field the schema needs; blocking and next_action follow the law)."""
    grilling = step["needs_grilling"]
    action = "grill" if grilling else "pause" if step["status"] in ("NEEDS_INFO", "WONTFIX") else "present"
    if step["brief"] not in BRIEF_KINDS:
        raise HarnessError(f"unknown brief kind {step['brief']!r} (expected one of {', '.join(BRIEF_KINDS)})")
    brief = {"valid": f'"{hand_brief(uuid)}"', "outside": '"docs/brief.md"'}.get(step["brief"], "null")
    reason = "null" if step["reason"] is None else json.dumps(step["reason"])
    questions = "[" + ", ".join(f'"q{i}"' for i in range(1, step["questions"] + 1)) + "]"
    return "\n".join([
        "verdict:", f"  STATUS: {step['status']}", f"  CATEGORY: {step['category']}", f"  STATE: {step['state']}",
        f"  VERIFICATION_RESULT: {step['verification']}", f"  NEEDS_GRILLING: {'true' if grilling else 'false'}",
        f"  BLOCKING: {'false' if action == 'present' else 'true'}", f"  NEXT_ACTION: {action}", "rationale:", '  SUMMARY: "triaged"',
        '  ISSUE_REF: "ISSUE-12.md"', '  REDUNDANCY_CHECK: "none"', '  PRIOR_REJECTION_CHECK: "none"', f"  BRIEF_PATH: {brief}",
        f"  NEEDS_INFO_QUESTIONS: {questions}", f"  WONTFIX_REASON: {reason}", "  DRAFT_COMMENT: null", "  MEMORY_NOTES:",
        "    learnings: []", "    patterns: []", "    verification: []", "    deferred: []"]) + "\n"


def hand_brief(uuid: str) -> str:
    return f".craftflow/triage/{uuid}/brief.md"


class HarnessError(RuntimeError):
    """The validator could not be run, or its result could not be read: a harness failure, never a contract verdict."""


_RESULTS: Dict[Tuple[Any, ...], Tuple[bool, List[str]]] = {}
GOOD_BRIEF = "# brief\n## Acceptance criteria\n- [ ] x\n"


def contract_result(step: Dict[str, Any], root: Optional[Path] = None) -> Tuple[bool, List[str]]:
    """The `### TRIAGE contract validation` rule applied to an agent step: (valid, sorted violation fields). The rule is not modelled
    here: the step is rendered as a contract and run through the REAL `craftflow_contract_validate_pilot.py` of `root` (default this
    plugin) with `--agent triage-agent --workflow-uuid --project`, whose temp project holds the brief iff `brief_exists`. The result is
    the validator's own JSON on stdout; a run that cannot be made, prints no JSON, or whose exit code disagrees with its `valid` is a
    HarnessError, never `triage_agent_failed`."""
    base = Path(root) if root else Path(__file__).resolve().parent.parent
    key = (str(base), json.dumps({k: v for k, v in step.items() if k not in ("op", "pass", "outcome")}, sort_keys=True))
    if key not in _RESULTS:
        uuid = "wf-replay"
        text = contract_text(step, uuid)
        with tempfile.TemporaryDirectory() as project:
            if step["brief_exists"]:
                brief = Path(project) / hand_brief(uuid)
                brief.parent.mkdir(parents=True)
                brief.write_text(GOOD_BRIEF, encoding="utf-8")
            try:
                proc = subprocess.run([sys.executable, str(base / "scripts" / "craftflow_contract_validate_pilot.py"), "--agent",
                                       "triage-agent", "--workflow-uuid", uuid, "--project", project, "--stdin"],
                                      input=text, capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as exc:
                raise HarnessError(f"could not run the validator: {exc}") from exc
        try:
            body = json.loads(proc.stdout)
        except ValueError:
            raise HarnessError(f"the validator printed no JSON (exit {proc.returncode}): stdout {proc.stdout[:80]!r} "
                               f"stderr {proc.stderr[-160:]!r}") from None
        if not isinstance(body, dict) or not isinstance(body.get("valid"), bool) or not isinstance(body.get("violations"), list):
            raise HarnessError(f"the validator JSON lacks valid/violations: {proc.stdout[:120]!r}")
        if (proc.returncode == 0) != body["valid"]:
            raise HarnessError(f"the validator exit {proc.returncode} disagrees with valid={body['valid']}")
        _RESULTS[key] = (body["valid"], sorted({str(v.get("field")) for v in body["violations"] if isinstance(v, dict)}))
    return _RESULTS[key]


def contract_outcome(step: Dict[str, Any], root: Optional[Path] = None) -> str:
    """'ok' or the failure gate value for an agent step (see `contract_result`)."""
    return "ok" if contract_result(step, root)[0] else FAILED


def contract_fields(step: Dict[str, Any], root: Optional[Path] = None) -> List[str]:
    """The `field` names of the validator's violations for an agent step ([] when valid)."""
    return contract_result(step, root)[1]


def rejected_enhancement(agent: Optional[Dict[str, Any]]) -> bool:
    """The out-of-scope rule: a WONTFIX enhancement whose reason is a rejection, not already-implemented, duplicate or prior-rejection."""
    return bool(agent) and agent["status"] == "WONTFIX" and agent["category"] == "enhancement" \
        and not str(agent["reason"] or "").startswith(NO_RECORD_PREFIXES)
