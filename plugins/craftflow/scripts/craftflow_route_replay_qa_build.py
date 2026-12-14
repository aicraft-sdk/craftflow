#!/usr/bin/env python3
"""H9 replay checks for the QA harness build and review law (used by craftflow_route_replay_check.py).

One fixture, `qa-build-review-replay.json`: scenarios whose `steps` are the router's observable ops from the unblocked `qa-build`
task to the unblocked `qa-execute` task (BASE recorded, build dispatched, the mutation-floor and review rounds, the stop, the
deferred minors, the probe escalation). The checks read the LIVE stage file `qa-build-and-review.md` for its pinned sentences:
  BASE           `results.git_base_sha` is recorded right before every `qa-build` and `re-qa-build` dispatch; `qa-build` is blocked on preflight.
  rounds         a `re-qa-build` is `kind:remfix` with `origin:qa-harness-builder` (never the router, never the finding agent) and
                 `scope:N/A`, the true finding source travels in `reason:`, `remediation_history` is appended, the input changes every round,
                 at most 2 rounds, then the `qa_rebuild_cap` stop instead of a third.
  review         one message holds the `spec` and `standards` reviews (each isolated) and the hunt, with `## Review Base` and `Denied reads:`;
                 a blocking finding halts before execute and becomes a round; a rebuild re-enters a FRESH pair, never the shared re-review loop;
                 Minors go to `deferred_findings` and are surfaced with the report.
  escalation     SCOPE_INCREASES (either mode) or harness BLOCKED_ITEMS other than `denied grant:` escalate probe to standard; a preflight
                 BLOCKED never does; TESTABILITY_BLOCKERS and SCOPE_INCREASES lead to a BUILD offer through the handoff law.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from craftflow_dispatch_table import dispatcher_rows, duplicate_cells

BUILD = "skills/craftflow-router/references/qa-build-and-review.md"
PROTOCOL = "skills/_shared/router-protocol.md"
KERNEL = "skills/craftflow-router/references/workflow-kernel.md"  # router sections 5-12 (lean step 5 slice 2)
FILE_CAP = 18_500
CARVE_OUT = ("A completed QA `re-qa-build` never enters this loop: it re-enters a fresh `qa-review`/`qa-hunt` pair "
             "per `references/qa-build-and-review.md`.")
CARVE_OUT_CAP = 300
DISPATCH_ROWS = {
    "`qa-preflight`, `qa-build`, `re-qa-build`": "`craftflow:qa-harness-builder`",
    "`qa-review`": "`craftflow:code-reviewer`",
    "`qa-hunt`": "`craftflow:silent-failure-hunter`",
    "`kind:remfix` + `origin:qa-harness-builder`": "`craftflow:qa-harness-builder`",
}
SCAFFOLD_LINES = (
    "- `## Grants` (one `name: granted|denied|ask` line per `qa.negotiation.grants` entry plus the act-or-gate sentence) for every QA agent dispatch.",
    "- `Denied reads:` (joined from `intent.constraints`, else `None`) for every QA agent dispatch.",
)
ORIGIN = "qa-harness-builder"
AXES = {"code-reviewer": ("spec", "standards"), "silent-failure-hunter": ("hunt",)}
STOP = "qa_rebuild_cap"
SHARED_LOOP = ("re-review", "re-hunt", "re-verify")

DOC_PINS = (
    "### QA BASE", "### QA harness build", "### QA mutation floor rounds", "### QA harness review", "### QA review consequences",
    "### QA probe escalation", "`results.git_base_sha`", "`phase_base_recorded`", "`phase:qa-build`", "`phase:re-qa-build`",
    "`origin:qa-harness-builder`", "`scope:N/A`", "`reason:`", "`remediation_history`", "`qa_rebuild_cap`", "cap 2", "changed input",
    "`TESTABILITY_BLOCKERS`", "`SCOPE_INCREASES`", "`REVIEW_AXIS: spec`", "`REVIEW_AXIS: standards`", "`phase:qa-review`", "`phase:qa-hunt`",
    "in one message", "`## Review Base`", "`Denied reads:`", ".craftflow/qa/{workflow_uuid}/test-plan.md", "scenario id",
    "halts advancement to `qa-execute`", "`deferred_findings`", "fresh `qa-review`", "never the shared re-review loop",
    "`denied grant:`", "a preflight `BLOCKED_ITEMS` never escalates", "through the handoff law",
)

STR, NSTR, LIST, DICT, BOOL, INT = (str,), (str, type(None)), (list,), (dict,), (bool,), (int,)
SCENARIO_KEYS = {"name": STR, "variant": STR, "just_go": BOOL, "expected": DICT, "steps": LIST}
RETURN = {"phase": STR, "status": STR, "floor": STR, "testability": INT, "scope_increases": INT, "blocked_items": LIST}
STEP_KEYS: Dict[str, Dict[str, Tuple[type, ...]]] = {
    "base": {"sha": STR}, "create_task": {"phase": STR, "blocked_by": LIST}, "dispatch": {"phase": STR}, "return": RETURN,
    "review_pair": {"axes": LIST, "hunt": BOOL, "messages": INT, "review_base": BOOL, "denied_reads": BOOL},
    "finding": {"source": STR, "axis": STR, "blocking": BOOL}, "defer": {"count": INT},
    "remfix": {"origin": STR, "scope": STR, "reason_source": STR, "history": BOOL, "changed_input": BOOL},
    "stop": {"gate": STR}, "offer": {"target": STR, "via": STR}, "escalate": {"to": STR}, "report": {"deferred": INT},
    "unblock": {"task": STR}, "re-review": {}, "re-hunt": {}, "re-verify": {},
}


ROUND_CAP_RE = re.compile(r"\*\*Cap (\d+) rounds,")


def round_cap(text: str) -> Optional[int]:
    """The re-qa-build round cap, read from the law's own `**Cap N rounds,` sentence (never a constant of this script)."""
    found = ROUND_CAP_RE.findall(text)
    return int(found[0]) if len(found) == 1 and int(found[0]) >= 1 else None  # exactly one sentence, a cap of at least 1


def pin_problems(read: Callable[[str], str]) -> List[str]:
    text = read(BUILD)
    out = [f"{BUILD} lacks the pinned text {pin!r}" for pin in DOC_PINS if pin not in text]
    if "(pending)" in text or "Not yet used" in text or len(text.encode("utf-8")) > FILE_CAP:
        out.append(f"{BUILD} is still a stub or over {FILE_CAP} B ({len(text.encode('utf-8'))})")
    return out


def wiring_problems(read: Callable[[str], str]) -> List[str]:
    """The four dispatcher rows, the two optional-scaffold lines and the kernel section 11 carve-out (one sentence, no new heading)."""
    out: List[str] = []
    protocol = read(PROTOCOL)
    table = {}
    rows = dispatcher_rows(protocol)
    out += [f"the dispatcher lists {cell} twice" for cell in duplicate_cells(rows)]
    for cells in rows:
        if len(cells) == 2:
            table[cells[0]] = cells[1]
        else:
            out.append(f"a dispatcher row has {len(cells)} cells, expected 2: {' | '.join(cells)[:80]!r}")
    out += [f"dispatcher maps {cell} to {table.get(cell)!r}, expected {agent}" for cell, agent in DISPATCH_ROWS.items() if table.get(cell) != agent]
    lines = protocol.splitlines()
    out += [f"the optional scaffold list lacks {line!r}" for line in SCAFFOLD_LINES if line not in lines]
    if all(line in lines for line in SCAFFOLD_LINES) and lines.index(SCAFFOLD_LINES[0]) > lines.index(SCAFFOLD_LINES[1]):
        out.append("the `## Grants` scaffold line must precede the `Denied reads:` line")
    kernel = read(KERNEL)
    match = re.search(r"^## 11\. Re-Review Loop\n(.*?)(?=^## )", kernel, re.S | re.M)
    section = match.group(1) if match else ""
    if CARVE_OUT not in section:
        out.append("the kernel section 11 lacks the QA re-qa-build carve-out sentence")
    if "\n#" in "\n" + section:
        out.append("the kernel section 11 carries a new heading")
    if len(CARVE_OUT.encode("utf-8")) > CARVE_OUT_CAP:
        out.append(f"the carve-out sentence exceeds {CARVE_OUT_CAP} B")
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
    for variant in ("standard", "probe"):
        if not any(sc.get("variant") == variant for sc in dicts):
            problems.append(f"scenarios need at least one `{variant}` variant scenario")
    if not any(sc.get("just_go") is True for sc in dicts):
        problems.append("scenarios need at least one with just_go true")
    for sc in scenarios:
        if not isinstance(sc, dict):
            problems.append(f"scenario {sc!r} is not an object")
            continue
        for key, types in SCENARIO_KEYS.items():
            if not isinstance(sc.get(key), types) or (isinstance(sc.get(key), (str, list)) and not sc[key]):
                problems.append(f"scenario {sc.get('name')!r}: `{key}` is missing or mistyped")
        for i, step in enumerate(sc.get("steps") or []):
            spec = STEP_KEYS.get(step.get("op")) if isinstance(step, dict) else None
            if spec is None:
                problems.append(f"scenario {sc.get('name')!r} step {i}: unknown op {step!r}")
                continue
            for key, types in spec.items():
                if key not in step or not isinstance(step[key], types) or (isinstance(step[key], bool) and int in types):
                    problems.append(f"scenario {sc.get('name')!r} step {i} ({step['op']}): `{key}` is missing or mistyped")
    return problems


def sequence_problems(sc: Dict[str, Any], cap: int = 2) -> List[str]:
    out: List[str] = []
    variant, exp = sc["variant"], sc["expected"]
    base_ready = False          # a `base` op since the last build dispatch
    created = False
    dispatched = 0              # qa-build + re-qa-build dispatches
    awaiting: Optional[str] = None   # phase dispatched and not yet returned
    rebuild_pending = False     # a remfix created a re-qa-build task not yet dispatched
    last: Optional[Dict[str, Any]] = None   # the last build/rebuild return
    pair_open = False           # a review pair after the last return, findings still being collected
    paired = False              # a pair ran after the last return
    open_block: Optional[str] = None   # source of an unclosed blocking finding
    deferred = rounds = pairs = offers = 0
    minors_pending = 0
    escalated = False
    stop: Optional[str] = None
    unblocked = False
    needs_offer = needs_escalation = False
    floor_gap = False
    for i, s in enumerate(sc["steps"]):
        op = s["op"]
        if unblocked and op != "report":
            out.append(f"step {i}: {op} after qa-execute was unblocked")
            continue
        if op in SHARED_LOOP:
            out.append(f"step {i}: {op} is the shared re-review loop; a completed re-qa-build re-enters a fresh qa-review/qa-hunt pair instead")
        elif op == "base":
            base_ready = True
        elif op == "create_task":
            if s["phase"] != "qa-build" or s["blocked_by"] != ["qa-preflight"] or created:
                out.append(f"step {i}: qa-build is created once, blocked on exactly ['qa-preflight'] (got {s['phase']} blocked on {s['blocked_by']})")
            created = True
        elif op == "dispatch":
            phase = s["phase"]
            if phase == "qa-preflight":  # context only: the preflight return decides escalation, never a BLOCKED_ITEMS entry
                awaiting = phase
                continue
            if phase not in ("qa-build", "re-qa-build"):
                out.append(f"step {i}: unknown build phase {phase!r}")
                continue
            if not base_ready:
                out.append(f"step {i}: {phase} dispatched without results.git_base_sha recorded right before it")
            if phase == "qa-build" and (not created or dispatched):
                out.append(f"step {i}: qa-build must be created first and dispatched once")
            if phase == "re-qa-build" and not rebuild_pending:
                out.append(f"step {i}: re-qa-build dispatched without a remfix task")
            if awaiting:
                out.append(f"step {i}: {phase} dispatched while {awaiting} has not returned")
            base_ready, rebuild_pending, awaiting = False, False, phase
            dispatched += 1
            paired = pair_open = False
        elif op == "return":
            if s["phase"] != awaiting:
                out.append(f"step {i}: a {s['phase']} return without its dispatch")
            awaiting = None
            last = s
            needs_offer = bool(s["testability"] or s["scope_increases"])
            harness = s["phase"] in ("qa-build", "re-qa-build")
            other = [b for b in s["blocked_items"] if not str(b).startswith("denied grant:")]
            needs_escalation = variant == "probe" and bool(s["scope_increases"] or (harness and other))
            floor_gap = harness and s["floor"] == "unmet"
        elif op == "offer":
            offers += 1
            if not needs_offer or s["target"] != "BUILD" or s["via"] != "handoff":
                out.append(f"step {i}: a BUILD offer follows a return with TESTABILITY_BLOCKERS or SCOPE_INCREASES, through the handoff law")
            needs_offer = False
        elif op == "escalate":
            if not needs_escalation or s["to"] != "standard":
                out.append(f"step {i}: escalation to standard needs a probe run with SCOPE_INCREASES or a harness BLOCKED_ITEMS entry other than `denied grant:`")
            escalated, needs_escalation = True, False
        elif op == "review_pair":
            if last is None or last["phase"] not in ("qa-build", "re-qa-build") or last["status"] != "PASS" or last["floor"] != "met":
                out.append(f"step {i}: the review pair needs a returned build or rebuild with the mutation floor met")
            if sorted(s["axes"]) != ["spec", "standards"] or not s["hunt"]:
                out.append(f"step {i}: the pair is one spec review, one standards review (OD-1) and the hunt, got {s['axes']} hunt={s['hunt']}")
            if s["messages"] != 1:
                out.append(f"step {i}: review, review and hunt are dispatched in one message, not {s['messages']}")
            if not (s["review_base"] and s["denied_reads"]):
                out.append(f"step {i}: every review dispatch carries `## Review Base` and `Denied reads:`")
            if paired:
                out.append(f"step {i}: a second review pair without a rebuild in between")
            pairs += 1
            pair_open = paired = True
        elif op == "finding":
            if not pair_open or s["axis"] not in AXES.get(s["source"], ()):
                out.append(f"step {i}: a {s['source']} finding on axis {s['axis']!r} outside an open pair or its axes")
            if s["blocking"]:
                open_block = s["source"]
            else:
                minors_pending += 1
        elif op == "defer":
            if s["count"] != minors_pending:
                out.append(f"step {i}: defers {s['count']} Minor(s), the pair raised {minors_pending}")
            deferred += s["count"]
            minors_pending = 0
        elif op == "remfix":
            trigger = open_block if open_block else ("mutation_floor" if floor_gap else None)
            if rounds >= cap:
                out.append(f"step {i}: a third re-qa-build (cap 2): the router stops at {STOP} instead")
            if trigger is None or s["reason_source"] != trigger:
                out.append(f"step {i}: a remfix needs an unmet floor or a blocking finding, and names its true source in reason (trigger {trigger!r}, reason {s['reason_source']!r})")
            if s["origin"] != ORIGIN:
                out.append(f"step {i}: origin {s['origin']!r}: it is `origin:{ORIGIN}`, never the router or the finding agent")
            if s["scope"] != "N/A":
                out.append(f"step {i}: scope {s['scope']!r}: it is `scope:N/A`, the finding travels in `reason:`")
            if not s["history"]:
                out.append(f"step {i}: remediation_history is appended on creation")
            if not s["changed_input"]:
                out.append(f"step {i}: every round carries changed input")
            rounds += 1
            rebuild_pending, open_block, floor_gap, pair_open = True, None, False, False
        elif op == "stop":
            stop = s["gate"]
            trigger = open_block or floor_gap
            if s["gate"] != STOP or rounds != cap or not trigger:
                out.append(f"step {i}: the cap stop {s['gate']!r} follows {cap} rounds and a still-failing floor or review (rounds={rounds})")
            unblocked = True
        elif op == "unblock":
            if s["task"] != "qa-execute":
                out.append(f"step {i}: unexpected unblock of {s['task']!r}")
            if open_block or floor_gap or not paired or minors_pending:
                out.append(f"step {i}: qa-execute unblocked with an open blocking finding, an unmet floor, no review pair or undeferred Minors")
            if needs_offer or needs_escalation:
                out.append(f"step {i}: a required BUILD offer or probe escalation is missing")
            unblocked = True
        elif op == "report":
            if not unblocked or s["deferred"] != deferred:
                out.append(f"step {i}: the report surfaces every deferred Minor ({deferred}), after execute is unblocked")
    if not unblocked:
        out.append("the transcript neither unblocks qa-execute nor stops at the cap")
    if deferred and not any(s["op"] == "report" for s in sc["steps"]):
        out.append("deferred Minors are surfaced with the report")
    derived = {"rounds": rounds, "pairs": pairs, "stop": stop, "deferred": deferred, "escalated": escalated, "offers": offers}
    for key, value in derived.items():
        if exp.get(key, "<absent>") != value:
            out.append(f"fixture expectation: {key} {exp.get(key, '<absent>')!r}, the transcript derives {value!r}")
    return [f"{sc['name']}: {p}" for p in out]


def check_build(fixture: Any, root: Path) -> List[Tuple[str, List[str]]]:
    cap = round_cap((root / BUILD).read_text(encoding="utf-8"))
    seq = [p for sc in fixture["scenarios"] for p in sequence_problems(sc, cap)] if cap is not None else [f"{BUILD} has no `**Cap N rounds,` sentence"]
    return [("QA harness build and review transcripts (BASE, rounds, two axes, cap, deferred, escalation)", seq),
            ("QA build and review doc pins", pin_problems(lambda rel: (root / rel).read_text(encoding="utf-8"))),
            ("dispatcher rows, optional scaffold lines and the kernel section 11 carve-out", wiring_problems(lambda rel: (root / rel).read_text(encoding="utf-8")))]


# fixture name -> (shape, run(fixture, root)); same registry shape as craftflow_route_replay_qa.CHECKS
CHECKS: Dict[str, Tuple[Callable[[Any], List[str]], Callable[[Any, Path], List[Tuple[str, List[str]]]]]] = {
    "qa-build-review-replay.json": (shape, check_build),
}
