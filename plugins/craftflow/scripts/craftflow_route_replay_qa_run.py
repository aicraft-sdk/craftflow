#!/usr/bin/env python3
"""H11 replay checks for the QA execute and bug-handoff law (used by craftflow_route_replay_check.py).

One fixture, `qa-happy-path.json`: scenarios whose `steps` are the router's observable ops for a whole QA workflow (the phase
dispatches in order, the execute task and its report seed, the executor return, topology write, memory, the DEBUG offer and the
automatic QA re-run). The checks read the LIVE stage files `qa-execute.md` and `qa-bug-handoff.md` for their pinned sentences:
  graph          the standard and the probe phase order, each dispatch with `phase_cursor` set to the same token first; the test-plan
                 approval precedes preflight (automatic only under JUST_GO).
  execute        the report template is copied right before the execute task (never at plan time); the task is blocked on every review
                 and hunt task (standard) or on the build (probe); an invalid contract or a PASS with no report on disk is the
                 `qa_executor_failed` gate (retry | end); a valid FAIL or BLOCKED return is a result, never a failure gate.
  handoff        candidates are `defect` only and are persisted before the memory task, only from a valid return, merged by
                 (phase, scenario, repro_command) across the preflight and executor returns (a re-dispatch repeating a key adds nothing);
                 topology is written (or skipped) before memory; a defect gives exactly one offer, asked even under JUST_GO; a
                 missing-input failure gives none; a decline (user or non-interactive) is never re-offered; an accepted offer mints a
                 DEBUG child with the bug context, once: the parent log must not already carry `handoff_started` for the target.
  re-run         a verified fix (`memory_finalized` and a passing proof) starts the QA re-run automatically with one announce line,
                 `--source-qa-wf`, the inherited `Denied reads:` and phase `re-qa-execute`; the child reads `qa-bug-handoff.md`
                 and then `qa-execute.md`; an unverified fix starts none; the mint is skipped when the parent log already carries
                 `handoff_started` for target QA with that source.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

EXECUTE = "skills/craftflow-router/references/qa-execute.md"
HANDOFF = "skills/craftflow-router/references/qa-bug-handoff.md"
ROUTE_QA = "skills/_shared/route-qa.md"
WORKFLOW = "skills/craftflow-router/references/qa-workflow.md"
PROTOCOL = "skills/_shared/router-protocol.md"
DEBUG_WF = "skills/craftflow-router/references/debug-workflow.md"
REFS = "skills/craftflow-router/references/"
STAGE_FILES = ("qa-research.md", "qa-preflight-and-grants.md", "qa-plan.md", "qa-plan-review.md", "qa-build-and-review.md",
               "qa-execute.md", "qa-bug-handoff.md")
ROUTE_HEADINGS = ("### QA preparation", "### QA scope", "### QA isolation", "### QA rules", "### QA failure vocabulary",
                  "### QA gates and JUST_GO", "### QA phases")
WORKFLOW_HEADINGS = ("### QA start", "### QA task graph", "### QA probe graph", "### QA task-tool fallback")
QA_PHASES = ("qa", "qa-research", "qa-plan", "qa-plan-review", "qa-re-plan", "qa-plan-review-2", "qa-preflight", "qa-build",
             "re-qa-build", "qa-review", "qa-hunt", "qa-execute", "re-qa-execute")
NONINTERACTIVE = ("A non-interactive host", "check your tool list first", "sources question records no ticket", "repo-set confirmation takes the measured set",
                  "where the tests live is not asked", "still asks every one", "topology confirmation takes the proposal derived from the repo")
HALT_RULE = "On a non-interactive host the halting gates end the run"
HALTING_GATES = ("qa_preflight_human_prerequisites", "qa_source_contradiction", "qa_rebuild_cap", "qa_preflight_blocked_cap", "qa_executor_failed",
                 "qa_grant_needed", "qa_test_plan_approval", "qa-human-checkpoint", "qa-grant-cap-*")
EARLY_RULE = "a halting gate is the end"
EFFORT_RULE = "`qa_scope` sets the effort"  # a headless run stopped to ask: five dispatches for a three-file CLI
NO_ROUTE_QUESTION = "QA-versus-BUILD"  # also in `### QA preparation`: the announce is the routing decision, not a question to the user  # in `### QA preparation`, before the gates section: the first thing a headless run reads
RESEARCH_ASSUMES = ("ask nothing: state the assumption that no ticket is known", "ask nothing: state the assumption that nothing is quarantined",
                    "On a non-interactive host the confirmation takes the measured set and a `tie` takes the first candidate",
                    "is a test target, expected to fail as a defect")
PLAN_ASSUMES = ("On a non-interactive host the proposal is the confirmation",)  # qa-plan.md `### QA topology gate` step 4
DORMANT = ("(pending", "; pending", "Not yet available", "not yet available")
FILE_CAP = 18_500
STUB_MARKS = ("(pending)", "Not yet used")
GRAPHS = {
    "standard": ["qa-research", "qa-plan", "qa-plan-review", "qa-preflight", "qa-build", "qa-review", "qa-hunt", "qa-execute"],
    "probe": ["qa-research", "qa-plan", "qa-preflight", "qa-build", "qa-execute"],
}
BLOCKERS = {"standard": ["qa-review:spec", "qa-review:standards", "qa-hunt"], "probe": ["qa-build"]}
GATE = "qa_executor_failed"
RESULTS = ("PASS", "FAIL", "BLOCKED")
RERUN_READS = ["qa-bug-handoff.md", "qa-execute.md"]

DOC_PINS = (
    (EXECUTE, "### QA execute dispatch"), (EXECUTE, "### QA execute verdicts"), (EXECUTE, "### QA regression run"),
    (EXECUTE, "### QA memory and topology write"), (EXECUTE, "templates/qa-report.template.md"), (EXECUTE, "not at plan time"),
    (EXECUTE, "`phase:qa-execute`"), (EXECUTE, "`phase_cursor`"), (EXECUTE, "every review and hunt task"), (EXECUTE, "`results.qa_executor`"),
    (EXECUTE, "`failure_class_counts`"), (EXECUTE, "--agent qa-executor --project"), (EXECUTE, "--record --stdin"), (EXECUTE, "`qa_executor_failed`"),
    (EXECUTE, "A valid FAIL or BLOCKED return is a result"), (EXECUTE, "No QA PASS without `report.md` on disk"), (EXECUTE, "`re-qa-build`"),
    (EXECUTE, "`source_wf`"), (EXECUTE, "`Denied reads:`"), (EXECUTE, "--target QA --source-qa-wf"), (EXECUTE, "never overwrites"),
    (EXECUTE, "craftflow_qa_topology.py"), (EXECUTE, "--status executed"), (EXECUTE, "`topology_written`"), (EXECUTE, "`status: skipped`"),
    (EXECUTE, "before the Memory Update"), (EXECUTE, "`deferred_findings`"), (EXECUTE, "`proof_status`"),
    (HANDOFF, "### QA bug candidates"), (HANDOFF, "### QA DEBUG offer"), (HANDOFF, "### QA Bug Context scaffold"),
    (HANDOFF, "### QA anti-anchoring"), (HANDOFF, "### QA re-run"), (HANDOFF, "`qa.bug_candidates`"), (HANDOFF, "`bug_candidates_recorded`"),
    (HANDOFF, "Persist after validation"), (HANDOFF, "Merge key"), (HANDOFF, "replaces that phase's stored candidate set"), (HANDOFF, "`handoff_started`"), (EXECUTE, "`handoff_started`"),
    (EXECUTE, "status --porcelain"), (EXECUTE, "## Report (verbatim)"), (EXECUTE, "`LEAKED_RESOURCES`"), (EXECUTE, "`TEARDOWN_EVIDENCE`"), (EXECUTE, "human-bounded"),
    (EXECUTE, "--workflow-uuid"), (HANDOFF, "`defect`"), (HANDOFF, "asked once"), (HANDOFF, "still asked"),
    (HANDOFF, "--record-decline --reason non_interactive"), (HANDOFF, "never re-offered"), (HANDOFF, "`## QA Bug Context`"),
    (HANDOFF, "Pre-built repro loop (VERIFY BEFORE TRUSTING)"), (HANDOFF, "Boundary observations"), (HANDOFF, "Variants exercised"),
    (HANDOFF, "Evidence (verbatim)"), (HANDOFF, "QA's suspicion (HINT ONLY"), (HANDOFF, "`suspicion_basis`"), (HANDOFF, "--input-kind bug-context"),
    (HANDOFF, "`memory_finalized`"), (HANDOFF, "`proof_status`"), (HANDOFF, "--target QA --source-qa-wf"), (HANDOFF, "one announce line"),
    (HANDOFF, "`re-qa-execute`"), (HANDOFF, "`Denied reads:`"), (HANDOFF, "never overwrites"),
)
FENCED = ("debug-investigate",)  # never backticked in these two files: the token maps to a write agent

STR, NSTR, LIST, DICT, BOOL, INT = (str,), (str, type(None)), (list,), (dict,), (bool,), (int,)
SCENARIO_KEYS = {"name": STR, "variant": STR, "just_go": BOOL, "expected": DICT, "steps": LIST}
STEP_KEYS: Dict[str, Dict[str, Tuple[type, ...]]] = {
    "dispatch": {"phase": STR, "cursor": STR}, "approval": {"auto": BOOL}, "seed_report": {"before": STR},
    "create_task": {"phase": STR, "blocked_by": LIST},
    "return": {"phase": STR, "status": STR, "valid": BOOL, "report_on_disk": BOOL, "failures": LIST, "candidates": LIST},
    "failure_gate": {"gate": STR}, "retry": {}, "end": {}, "persist_candidates": {"count": INT}, "topology_write": {"status": STR},
    "preflight_return": {"valid": BOOL, "keys": LIST},
    "memory": {}, "memory_finalized": {}, "report": {"deferred": INT}, "offer": {"via": STR, "asked": BOOL},
    "answer": {"kind": STR}, "record": {"kind": STR, "reason": NSTR}, "handoff": {"target": STR, "input_kind": STR, "accepted": BOOL, "parent_started": BOOL},
    "debug_done": {"memory_finalized": BOOL, "fix_verified": BOOL},
    "rerun": {"target": STR, "source_qa_wf": BOOL, "auto": BOOL, "announce": INT, "denied_reads": BOOL, "phase": STR, "reads": LIST,
              "parent_started": BOOL},
}
EXPECTED_KEYS = ("phases", "candidates", "offers", "declined", "failure_gate", "rerun")


def pin_problems(read: Callable[[str], str]) -> List[str]:
    out: List[str] = []
    for rel in (EXECUTE, HANDOFF):
        text = read(rel)
        out += [f"{rel} lacks the pinned text {pin!r}" for file, pin in DOC_PINS if file == rel and pin not in text]
        if any(mark in text for mark in STUB_MARKS) or len(text.encode("utf-8")) > FILE_CAP:
            out.append(f"{rel} is still a stub or over {FILE_CAP} B ({len(text.encode('utf-8'))})")
        out += [f"{rel} backticks `{token}`, a token that maps to a write agent" for token in FENCED if f"`{token}`" in text]
    return out


def section(text: str, heading: str) -> str:
    start = text.find(heading + "\n")
    if start < 0:
        return ""
    end = text.find("\n### ", start + len(heading))
    return text[start:end if end > 0 else len(text)]


def halt_rule_text(route: str) -> str:
    """The halting-gate bullet of `### QA gates and JUST_GO` ('' when absent)."""
    return next((line for line in section(route, "### QA gates and JUST_GO").splitlines() if HALT_RULE in line), "")


def wiring_problems(read: Callable[[str], str]) -> List[str]:
    """The QA route is live: no dormant text, the route headings, the stage order, the dispatcher row and the two one-liners."""
    out: List[str] = []
    route, flow = read(ROUTE_QA), read(WORKFLOW)
    for rel, text in [(ROUTE_QA, route), (WORKFLOW, flow)] + [(REFS + n, read(REFS + n)) for n in STAGE_FILES]:
        out += [f"{rel} still carries dormant text {mark!r}" for mark in DORMANT if mark in text]
        if len(text.encode("utf-8")) > FILE_CAP:
            out.append(f"{rel} is over {FILE_CAP} B")
    out += [f"{ROUTE_QA} lacks the heading {h!r}" for h in ROUTE_HEADINGS if h + "\n" not in route]
    out += [f"{WORKFLOW} lacks the heading {h!r}" for h in WORKFLOW_HEADINGS if h + "\n" not in flow]
    out += [f"{ROUTE_QA} `### QA phases` lacks the phase token `{p}`" for p in QA_PHASES if f"`{p}`" not in section(route, "### QA phases")]
    out += [f"{ROUTE_QA} does not declare the failure class `{c}`" for c in ("missing-input", "wrong-guess", "defect")
            if f"`{c}`" not in section(route, "### QA failure vocabulary")]
    gates = section(route, "### QA gates and JUST_GO")
    out += [f"{ROUTE_QA} `### QA gates and JUST_GO` lacks the non-interactive rule text {t!r}" for t in NONINTERACTIVE if t not in gates]
    if EARLY_RULE not in section(route, "### QA preparation"):
        out.append(f"{ROUTE_QA} `### QA preparation` lacks the early rule {EARLY_RULE!r} (a halting gate on a non-interactive host ends the run, it is not a place to stop)")
    if EFFORT_RULE not in section(route, "### QA preparation"):
        out.append(f"{ROUTE_QA} `### QA preparation` lacks {EFFORT_RULE!r}: the size of the repo is no reason to stop or ask")
    if NO_ROUTE_QUESTION not in section(route, "### QA preparation"):
        out.append(f"{ROUTE_QA} `### QA preparation` does not forbid the {NO_ROUTE_QUESTION} question on a non-interactive host")
    rule = halt_rule_text(route)
    if not rule or any(g not in rule for g in HALTING_GATES):
        out.append(f"{ROUTE_QA} `### QA gates and JUST_GO` lacks the halting-gate rule ({HALT_RULE!r}) naming {list(HALTING_GATES)}")
    research = read(REFS + "qa-research.md")
    out += [f"{REFS}qa-research.md lacks the non-interactive disposition {t!r}" for t in RESEARCH_ASSUMES if t not in research]
    plan_text = read(REFS + "qa-plan.md")
    out += [f"{REFS}qa-plan.md lacks the non-interactive disposition {t!r}" for t in PLAN_ASSUMES if t not in plan_text]
    graph = section(flow, "### QA task graph")
    order =[n for n in STAGE_FILES if f"references/{n}" in graph]
    if order != list(STAGE_FILES):
        out.append(f"{WORKFLOW} `### QA task graph` names the stage files {order}, expected {list(STAGE_FILES)}")
    firsts = sorted((graph.find(f"references/{n}"), n) for n in STAGE_FILES if f"references/{n}" in graph)
    if [n for _, n in firsts] != list(STAGE_FILES):
        out.append(f"{WORKFLOW} names the stage files out of order: {[n for _, n in firsts]}")
    if "_shared/route-qa.md" not in section(flow, "### QA start"):
        out.append(f"{WORKFLOW} `### QA start` does not send the router to _shared/route-qa.md first")
    proto = read(PROTOCOL).splitlines()
    if not any("`qa-execute`" in l and "`re-qa-execute`" in l and l.rstrip().endswith("`craftflow:qa-executor` |") for l in proto):
        out.append(f"{PROTOCOL} has no dispatcher row mapping `qa-execute`, `re-qa-execute` to `craftflow:qa-executor`")
    if not any(l.startswith("- `## QA Bug Context`") and "qa-bug-handoff.md" in l and "DEBUG" in l for l in proto):
        out.append(f"{PROTOCOL} has no `## QA Bug Context` scaffold line for a DEBUG first dispatch")
    line = next((l for l in read(DEBUG_WF).splitlines() if "## QA Bug Context" in l), "")
    if not line or "qa-bug-handoff.md" not in line or "memory_finalized" not in line or len(line.encode("utf-8")) > 200:
        out.append(f"{DEBUG_WF} needs one line (<= 200 B) naming `## QA Bug Context`, qa-bug-handoff.md and memory_finalized: {line!r}")
    return out


def shape(fixture: Any) -> List[str]:
    if not isinstance(fixture, dict):
        return ["fixture must be an object"]
    problems: List[str] = []
    if fixture.get("workflow_type") != "QA":
        problems.append("workflow_type must be QA")
    expected = fixture.get("expected")
    if not isinstance(expected, dict) or not isinstance(expected.get("next_action"), str) or not expected["next_action"]:
        problems.append("expected.next_action must be a non-empty string (craftflow_machine.check_fixtures skips the fixture silently without it)")
    scenarios = fixture.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        return problems + ["fixture needs a non-empty `scenarios` list"]
    dicts = [sc for sc in scenarios if isinstance(sc, dict)]
    for variant in GRAPHS:
        if not any(sc.get("variant") == variant for sc in dicts):
            problems.append(f"scenarios need at least one `{variant}` variant scenario")
    if not any(sc.get("just_go") is True for sc in dicts) or not any(sc.get("just_go") is False for sc in dicts):
        problems.append("scenarios need one with just_go true and one with just_go false")
    for sc in scenarios:
        if not isinstance(sc, dict):
            problems.append(f"scenario {sc!r} is not an object")
            continue
        for key, types in SCENARIO_KEYS.items():
            if not isinstance(sc.get(key), types) or (isinstance(sc.get(key), (str, list)) and not sc[key]):
                problems.append(f"scenario {sc.get('name')!r}: `{key}` is missing or mistyped")
        if sc.get("variant") not in GRAPHS:
            problems.append(f"scenario {sc.get('name')!r}: variant must be one of {sorted(GRAPHS)}")
        for i, step in enumerate(sc.get("steps") or []):
            spec = STEP_KEYS.get(step.get("op")) if isinstance(step, dict) else None
            if spec is None:
                problems.append(f"scenario {sc.get('name')!r} step {i}: unknown op {step!r}")
                continue
            for key, types in spec.items():
                if key not in step or not isinstance(step[key], types) or (isinstance(step[key], bool) and int in types):
                    problems.append(f"scenario {sc.get('name')!r} step {i} ({step['op']}): `{key}` is missing or mistyped")
    return problems


class Run:
    """Walks one scenario's steps and collects problems; `derived` is what the transcript says happened."""

    def __init__(self, sc: Dict[str, Any]) -> None:
        self.sc, self.variant, self.out = sc, sc["variant"], []
        self.dispatched: List[str] = []
        self.approved = self.seeded = False
        self.awaiting: Optional[str] = None
        self.last: Optional[Dict[str, Any]] = None
        self.gate_open = self.retry_ok = False
        self.persisted = self.topology = self.memory = self.finalized = self.reported = False
        self.candidates = 0
        self.stored: Dict[str, set] = {}  # per returning phase: the merge keys (phase|scenario|repro_command) of its last VALID return
        self.version = self.persisted_version = 0  # a valid return bumps `version`; each is persisted once
        self.returns = 0
        self.offers = 0
        self.asked = False
        self.answer: Optional[str] = None
        self.recorded: Optional[str] = None
        self.handed = False
        self.debug_verified = False
        self.rerun = False
        self.failure_gate: Optional[str] = None
        self.ended = False

    @property
    def merged(self) -> set:
        return set().union(*self.stored.values())

    def bad(self, i: int, message: str) -> None:
        self.out.append(f"step {i}: {message}")

    def step(self, i: int, s: Dict[str, Any]) -> None:
        getattr(self, "op_" + s["op"].replace("-", "_"))(i, s)

    def op_dispatch(self, i: int, s: Dict[str, Any]) -> None:
        phase = s["phase"]
        if s["cursor"] != phase:
            self.bad(i, f"phase_cursor {s['cursor']!r} when {phase!r} is dispatched: set it to the same token first")
        if self.gate_open:
            self.bad(i, f"{phase} dispatched while the {GATE} stop is open")
        if phase == "qa-execute" and self.dispatched.count("qa-execute") and not self.retry_ok:
            self.bad(i, "a second qa-execute dispatch needs a retry after the failure stop")
        if phase == "qa-preflight" and not self.approved:
            self.bad(i, "qa-preflight dispatched before the test-plan approval")
        if phase == "qa-execute" and not self.seeded and not self.retry_ok:
            self.bad(i, "qa-execute dispatched without the report seeded from the template right before it")
        self.dispatched.append(phase)
        self.awaiting = phase if phase == "qa-execute" else None
        self.retry_ok = False

    def op_approval(self, i: int, s: Dict[str, Any]) -> None:
        if s["auto"] != bool(self.sc["just_go"]):
            self.bad(i, "the test-plan approval is automatic only under JUST_GO, and is then always automatic")
        self.approved = True

    def op_seed_report(self, i: int, s: Dict[str, Any]) -> None:
        if s["before"] != "qa-execute" or "qa-build" not in self.dispatched:
            self.bad(i, "the report template is copied right before qa-execute, after the build, never at plan time")
        self.seeded = True

    def op_create_task(self, i: int, s: Dict[str, Any]) -> None:
        if s["phase"] != "qa-execute":
            return
        if not self.seeded:
            self.bad(i, "the execute task is created after the report was seeded from the template")
        if s["blocked_by"] != BLOCKERS[self.variant]:
            self.bad(i, f"the execute task is blocked on every review and hunt task {BLOCKERS[self.variant]}, got {s['blocked_by']}")

    def op_return(self, i: int, s: Dict[str, Any]) -> None:
        if s["phase"] != self.awaiting:
            self.bad(i, f"a {s['phase']} return without its dispatch")
        self.awaiting, self.last = None, s
        if s["status"] not in RESULTS:
            self.bad(i, f"unknown status {s['status']!r}")
        if s["status"] == "PASS" and not s["report_on_disk"] and s["valid"]:
            self.bad(i, "a PASS with no report.md on disk is an invalid contract, never valid")
        if s["valid"] and any(c != "defect" for c in s["candidates"]):
            self.bad(i, "a valid contract carries defect candidates only: missing-input and wrong-guess are counted, never candidates")
        if s["valid"] and s["candidates"] and "defect" not in s["failures"]:
            self.bad(i, "a defect candidate needs a failing scenario of class defect")
        keys = s.get("keys", [f"{s['phase']}#{self.returns}#{n}" for n in range(len(s["candidates"]))])
        if not isinstance(keys, list) or len(keys) != len(s["candidates"]) or not all(isinstance(k, str) for k in keys):
            self.bad(i, "`keys` is one (phase|scenario|repro_command) merge key per candidate")
            keys = []
        self.returns += 1
        if s["valid"]:
            self.stored[s["phase"]] = set(keys)  # a valid return REPLACES its phase's set; an invalid one persists nothing
        self.gate_open = not s["valid"]
        self.version += s["valid"]

    def op_preflight_return(self, i: int, s: Dict[str, Any]) -> None:
        if "qa-preflight" not in self.dispatched:
            self.bad(i, "a qa-preflight return without its dispatch")
        if s["valid"]:
            self.stored["qa-preflight"] = set(s["keys"])
            self.version += 1

    def op_failure_gate(self, i: int, s: Dict[str, Any]) -> None:
        if self.last is None or self.last["valid"]:
            self.bad(i, "a valid FAIL or BLOCKED return is a result, not a failure stop: the gate follows an invalid or missing contract only")
        if s["gate"] != GATE:
            self.bad(i, f"the failure stop is {GATE!r}, got {s['gate']!r}")
        self.failure_gate = s["gate"]

    def op_retry(self, i: int, _s: Dict[str, Any]) -> None:
        if not self.gate_open or self.failure_gate is None:
            self.bad(i, "a retry answers a recorded, open failure stop")
        self.gate_open, self.retry_ok = False, True

    def op_end(self, i: int, _s: Dict[str, Any]) -> None:
        if not self.gate_open or self.failure_gate is None:
            self.bad(i, "end answers a recorded, open failure stop")
        self.gate_open, self.ended = False, True

    def op_persist_candidates(self, i: int, s: Dict[str, Any]) -> None:
        want = len(self.merged) if self.last and self.last["valid"] else None
        if want is None or s["count"] != want or self.memory:
            self.bad(i, f"the merged candidates ({want}, one per (phase, scenario, repro_command)) are persisted after a valid return and before the memory task")
        if self.persisted_version == self.version:
            self.bad(i, "a return is persisted once: the second persist of the same return is a duplicate write")
        self.persisted, self.candidates, self.persisted_version = True, s["count"], self.version

    def op_topology_write(self, i: int, s: Dict[str, Any]) -> None:
        if self.memory or s["status"] not in ("executed", "skipped"):
            self.bad(i, "the topology write (executed, or skipped for a run with no topology) comes before the memory task")
        self.topology = True

    def op_memory(self, i: int, _s: Dict[str, Any]) -> None:
        if self.gate_open or self.last is None or not self.last["valid"]:
            self.bad(i, "no memory task while a failure stop is open or before a valid return")
        if not self.topology:
            self.bad(i, "the topology write precedes the memory task")
        if self.merged and not self.persisted:
            self.bad(i, "bug candidates are persisted before the memory task")
        self.memory = True

    def op_memory_finalized(self, i: int, _s: Dict[str, Any]) -> None:
        if not self.memory:
            self.bad(i, "memory_finalized without a memory task")
        self.finalized = True

    def op_report(self, i: int, _s: Dict[str, Any]) -> None:
        if not self.finalized:
            self.bad(i, "the report is surfaced after the workflow is finalized")
        self.reported = True

    def op_offer(self, i: int, s: Dict[str, Any]) -> None:
        if not self.finalized:
            self.bad(i, "the DEBUG offer comes after memory_finalized")
        if not self.candidates:
            self.bad(i, "an offer needs a persisted defect candidate: a missing-input failure never offers DEBUG")
        if self.offers or self.answer == "decline" or self.recorded:
            self.bad(i, "a DEBUG offer is asked once and never re-offered after a decline")
        if s["via"] != "route-advisory" or not s["asked"]:
            self.bad(i, "the offer is asked through route-advisory, and still asked under JUST_GO")
        self.offers, self.asked = self.offers + 1, True

    def op_answer(self, i: int, s: Dict[str, Any]) -> None:
        if not self.asked or s["kind"] not in ("accept", "decline", "non_interactive"):
            self.bad(i, "an answer follows the asked offer: accept, decline or non_interactive")
        self.answer = s["kind"]

    def op_record(self, i: int, s: Dict[str, Any]) -> None:
        want = {"accept": ("accept", None), "decline": ("decline", "user_declined"), "non_interactive": ("decline", "non_interactive")}.get(self.answer or "")
        if want is None or (s["kind"], s["reason"]) != want:
            self.bad(i, f"the answer {self.answer!r} is recorded as {want}, got {(s['kind'], s['reason'])}")
        self.recorded = s["kind"]

    def op_handoff(self, i: int, s: Dict[str, Any]) -> None:
        if self.recorded != "accept" or not s["accepted"] or s["target"] != "DEBUG" or s["input_kind"] != "bug-context":
            self.bad(i, "a DEBUG child is minted only after a recorded accept, with the bug context as its input")
        if s["parent_started"] or self.handed:
            self.bad(i, "the mint is idempotent: the parent log already carries handoff_started for this target")
        self.handed = True

    def op_debug_done(self, i: int, s: Dict[str, Any]) -> None:
        if not self.handed:
            self.bad(i, "the DEBUG workflow finishes after it was minted")
        self.debug_verified = s["memory_finalized"] and s["fix_verified"]

    def op_rerun(self, i: int, s: Dict[str, Any]) -> None:
        if not self.debug_verified:
            self.bad(i, "the QA re-run starts only after the DEBUG child's memory_finalized with a verified fix")
        if not (s["auto"] and s["announce"] == 1 and s["target"] == "QA" and s["source_qa_wf"] and s["phase"] == "re-qa-execute"):
            self.bad(i, "the re-run is automatic: one announce line, --target QA with --source-qa-wf, phase re-qa-execute")
        if not s["denied_reads"]:
            self.bad(i, "the re-run inherits the source workflow's Denied reads: entries")
        if s["reads"] != RERUN_READS:
            self.bad(i, f"the re-run child reads {RERUN_READS} in that order, got {s['reads']}")
        if s["parent_started"]:
            self.bad(i, "the re-run mint is idempotent: the parent log already carries handoff_started for target QA with this source")
        if self.rerun:
            self.bad(i, "one re-run per verified fix")
        self.rerun = True

    def finish(self) -> List[str]:
        if self.awaiting:
            self.out.append(f"the transcript ends with {self.awaiting} dispatched and not returned")
        if self.gate_open:
            self.out.append("the transcript ends with the failure stop still open")
        if not self.ended and not self.memory:
            self.out.append("the transcript never reaches the memory task")
        if self.memory and not self.finalized:
            self.out.append("the memory task never reaches memory_finalized")
        first = [p for n, p in enumerate(self.dispatched) if p not in self.dispatched[:n]]
        if first != GRAPHS[self.variant] and not self.ended:
            self.out.append(f"the {self.variant} graph runs {GRAPHS[self.variant]}, the transcript dispatched {first}")
        if self.last and self.last["valid"] and self.candidates and not self.offers:
            self.out.append("a defect candidate was persisted and never offered")
        if self.debug_verified and not self.rerun:
            self.out.append("a verified DEBUG fix starts the QA re-run automatically")
        return self.out

    def derived(self) -> Dict[str, Any]:
        first = [p for n, p in enumerate(self.dispatched) if p not in self.dispatched[:n]]
        return {"phases": first, "candidates": self.candidates, "offers": self.offers, "declined": self.recorded == "decline",
                "failure_gate": self.failure_gate, "rerun": self.rerun}


def sequence_problems(sc: Dict[str, Any]) -> List[str]:
    run = Run(sc)
    for i, s in enumerate(sc["steps"]):
        run.step(i, s)
    out = run.finish()
    for key in EXPECTED_KEYS:
        if sc["expected"].get(key, "<absent>") != run.derived()[key]:
            out.append(f"fixture expectation: {key} {sc['expected'].get(key, '<absent>')!r}, the transcript derives {run.derived()[key]!r}")
    return [f"{sc['name']}: {p}" for p in out]


def check_run(fixture: Any, root: Path) -> List[Tuple[str, List[str]]]:
    seq = [p for sc in fixture["scenarios"] for p in sequence_problems(sc)]
    return [("QA happy-path transcripts (graph order, execute, verdicts, bug handoff, re-run)", seq),
            ("QA execute and bug-handoff doc pins", pin_problems(lambda rel: (root / rel).read_text(encoding="utf-8"))),
            ("QA route wiring (live law, stage order, dispatcher row, scaffold line, DEBUG line)",
             wiring_problems(lambda rel: (root / rel).read_text(encoding="utf-8")))]


# fixture name -> (shape, run(fixture, root)); same registry shape as craftflow_route_replay_qa_build.CHECKS
CHECKS: Dict[str, Tuple[Callable[[Any], List[str]], Callable[[Any, Path], List[Tuple[str, List[str]]]]]] = {
    "qa-happy-path.json": (shape, check_run),
}
