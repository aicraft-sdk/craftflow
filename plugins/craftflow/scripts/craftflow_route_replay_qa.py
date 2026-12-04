#!/usr/bin/env python3
"""H8 replay checks for the QA planning law (used by craftflow_route_replay_check.py).

One fixture, `qa-planning-replay.json`: scenarios whose `steps` are the router's observable ops between `qa-plan` returning and
the preflight task being unblocked (plan returned, fresh reviews, pruning, the amendment sweep, the test-plan approval gate).
The checks read the LIVE stage files, read map, dispatcher table and scripts of the plugin root being checked:
  routing         the QA request routes to QA and the repair request to DEBUG under the routing law.
  registry        the QA research, plan and plan-review files are registered, no longer stubs, within the byte cap; `qa-plan.md`
                  is read in BOTH variants; the three dispatcher rows exist.
  doc pins        the law sentences the transcript relies on appear verbatim in the live stage files.
  Denied reads    the scaffold line is rendered from `intent.constraints` in the pinned grammar for every case of
                  `qa-denied-reads-cases.json` (the single owner of the grammar), never with a doubled prefix, `None` when empty.
  transcript      pass-1 PASS prunes both pass-2 tasks; FINDINGS keeps them, the amendment sweep gate (the REAL
                  `craftflow_qa_plan_gates.py sweep`) gates pass 2, at most 2 passes; the approval gate waits, JUST_GO approves
                  automatically and logs `test_plan_approved` with `auto: just_go`; the probe variant follows qa-plan directly.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import craftflow_route_replay_qa_grants as grants
import craftflow_routing_law as law

RESEARCH = "skills/craftflow-router/references/qa-research.md"
PLAN = "skills/craftflow-router/references/qa-plan.md"
REVIEW = "skills/craftflow-router/references/qa-plan-review.md"
READMAP = "config/router-readmap.json"
PROTOCOL = "skills/_shared/router-protocol.md"
CASES = "tests/fixtures/qa-denied-reads-cases.json"
FILE_CAP = 18_500
PREFIX = "Denied reads: "
SEPARATOR = " — "
PRUNED = ["qa-plan-review-2", "qa-re-plan"]
DISPATCH_ROWS = {
    "`qa-research`": "`craftflow:qa-researcher`",
    "`qa-plan`, `qa-re-plan`": "`craftflow:planner`",
    "`qa-plan-review`, `qa-plan-review-2`": "`craftflow:plan-gap-reviewer`",
}

# (file, pinned text): each must appear verbatim in the live file; each is proven by a mutated-copy control in the test.
DOC_PINS = (
    (RESEARCH, "### QA capability discovery"),
    (RESEARCH, "### QA repo set"),
    (RESEARCH, "### QA sources"),
    (RESEARCH, "### QA quarantine"),
    (RESEARCH, "### QA research fan-out"),
    (RESEARCH, "### QA consolidation"),
    (RESEARCH, "Denied reads: <path>[, <path>...] — <reason>"),
    (RESEARCH, "Denied reads: None"),
    (RESEARCH, "unproven by stub"),
    (RESEARCH, "qa_source_contradiction"),
    (RESEARCH, "scripts/craftflow_qa_topology.py"),
    (PLAN, "### QA topology gate"),
    (PLAN, "### QA plan dispatch"),
    (PLAN, "### QA test-plan approval"),
    (PLAN, "qa_test_plan_approval"),
    (PLAN, "`test_plan_approved`"),
    (PLAN, "auto: just_go"),
    (PLAN, "in the event's `details`"),
    (PLAN, "craftflow_qa_plan_gates.py"),
    (PLAN, "Print every `refused` entry"),
    (PLAN, "never the value"),
    (PLAN, "Print the `unhashed` list"),
    (PLAN, "Any other exit code blocks"),
    (PLAN, "exit 1 from `verify` means `unverified`"),
    (REVIEW, "### QA plan review DAG"),
    (REVIEW, "### QA amendment sweep gate"),
    (REVIEW, "at most 2"),
    (REVIEW, "prunes `qa-re-plan` and `qa-plan-review-2`"),
    (REVIEW, "craftflow_qa_plan_gates.py"),
    (REVIEW, "Any other exit code blocks"),
    (REVIEW, "sweep"),
)
# Tokens that must never be backticked outside a negated line (test_route_law_static.py enforces the same fence for QA files).
FENCED = ("kind:remfix", "debug-investigate", "build-implement")
NEGATION_RE = re.compile(r"\b(?:no|not|never|without|refuse[sd]?|refusing|cannot)\b", re.IGNORECASE)  # as test_route_law_static.py

STR, NSTR, LIST, DICT, BOOL, INT = (str,), (str, type(None)), (list,), (dict,), (bool,), (int,)
SCENARIO_KEYS = {"name": STR, "variant": STR, "just_go": BOOL, "expected": DICT, "steps": LIST}
STEP_KEYS: Dict[str, Dict[str, Tuple[type, ...]]] = {
    "plan_done": {"variant": STR}, "review": {"pass": INT, "verdict": STR}, "prune": {"tasks": LIST}, "replan": {},
    "sweep": {"report": STR, "outcome": STR}, "create_task": {"phase": STR}, "gate": {"pending_gate": NSTR},
    "question": {"gate": STR}, "answer": {"text": STR}, "event": {"name": STR}, "unblock": {"task": STR},
}
SWEEP_REPORTS = {
    "valid": "rationale:\n  AMENDED_FILES:\n    - feature-map.md r2\n    - test-plan.md r2\n    - env-plan.md r2\n"
             "  STALE_SWEEP:\n    - fact: \"f\"\n      hits: 0\n  RECONCILIATION_RERUN: \"12 = 12\"\n",
    "missing_env_plan": "rationale:\n  AMENDED_FILES:\n    - feature-map.md r2\n    - test-plan.md r2\n"
                        "  STALE_SWEEP:\n    - fact: \"f\"\n      hits: 0\n  RECONCILIATION_RERUN: \"12 = 12\"\n",
    "unjustified": "rationale:\n  AMENDED_FILES:\n    - feature-map.md r2\n    - test-plan.md r2\n    - env-plan.md r2\n"
                   "  STALE_SWEEP:\n    - fact: \"f\"\n      hits: 2\n  RECONCILIATION_RERUN: \"12 = 12\"\n",
}


def rd(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


# ----------------------------------------------------------------------------- the `Denied reads:` grammar
def parse_denied_reads(constraint: str) -> Optional[Dict[str, Any]]:
    """One `intent.constraints` string in the pinned grammar `Denied reads: <path>[, <path>...] — <reason>`; None when invalid.
    Paths are separated by `, `; the reason follows the first ` — ` and is empty when the separator is absent."""
    if not constraint.startswith(PREFIX):
        return None
    body = constraint[len(PREFIX):]
    paths_part, sep, reason = body.partition(SEPARATOR)
    paths = paths_part.split(", ")
    if any(not p.strip() or p.startswith("Denied reads:") or p != p.strip() for p in paths):
        return None
    return {"paths": paths, "reason": reason if sep else ""}


def render_denied_reads(constraints: List[str]) -> str:
    """The scaffold line filled from the artifact: the prefix once, each valid entry without its prefix joined by `; `, else `None`."""
    bodies = [c[len(PREFIX):] for c in constraints if parse_denied_reads(c) is not None]
    return PREFIX + ("; ".join(bodies) if bodies else "None")


def denied_reads_problems(cases: Any, fixture: Dict[str, Any]) -> List[str]:
    if not isinstance(cases, list) or not cases:
        return [f"{CASES} must be a non-empty list"]
    out: List[str] = []
    for i, case in enumerate(cases):
        if not isinstance(case, dict) or set(case) != {"constraint", "paths", "reason", "valid"}:
            out.append(f"case {i} is not {{constraint, paths, reason, valid}}")
            continue
        parsed = parse_denied_reads(case["constraint"])
        if (parsed is not None) != case["valid"]:
            out.append(f"case {i} {case['constraint']!r}: the grammar says valid={parsed is not None}, the case says {case['valid']}")
        elif parsed is not None and (parsed["paths"] != case["paths"] or parsed["reason"] != case["reason"]):
            out.append(f"case {i} {case['constraint']!r}: parsed {parsed!r}, the case says {case['paths']!r} / {case['reason']!r}")
        line = render_denied_reads([case["constraint"]])
        want = PREFIX + (case["constraint"][len(PREFIX):] if case["valid"] else "None")
        if line != want:
            out.append(f"case {i}: the scaffold renders {line!r}, expected {want!r}")
        if PREFIX + PREFIX in line:
            out.append(f"case {i}: the scaffold line carries a doubled prefix")
    constraints = fixture["intent"]["constraints"]
    got = render_denied_reads(constraints)
    if got != fixture["expected"]["denied_reads_line"]:
        out.append(f"the fixture constraints render {got!r}, expected {fixture['expected']['denied_reads_line']!r}")
    if render_denied_reads([]) != PREFIX + "None" or render_denied_reads(["use pytest"]) != PREFIX + "None":
        out.append("the scaffold line is not `Denied reads: None` when no entry exists")
    return out


# ------------------------------------------------------------------------------------------ law and registry
def pin_problems(read: Callable[[str], str]) -> List[str]:
    """Every pinned sentence must appear in the live text of its file; no fenced token may be backticked on a non-negated line."""
    out = [f"{rel} lacks the pinned text {pin!r}" for rel, pin in DOC_PINS if pin not in read(rel)]
    for rel in (RESEARCH, PLAN, REVIEW):
        for n, line in enumerate(read(rel).splitlines(), 1):
            for token in FENCED:
                at = line.find(f"`{token}")
                if at >= 0 and not NEGATION_RE.search(line[:at]):
                    out.append(f"{rel}:{n} backticks {token!r} outside a negated line")
    return out


def dispatcher_table(text: str) -> Dict[str, str]:
    table: Dict[str, str] = {}
    for line in text.split("## Explicit Dispatcher", 1)[-1].splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) == 2:
            table[cells[0]] = cells[1]
    return table


def registry_problems(read: Callable[[str], str]) -> List[str]:
    readmap = json.loads(read(READMAP))
    problems: List[str] = []
    if readmap.get("variants", {}).get("QA") != ["standard", "probe"]:
        problems.append("read map variants.QA is not ['standard', 'probe']")
    want_variant = {RESEARCH: None, PLAN: None, REVIEW: "standard"}
    for rel, variant in want_variant.items():
        entries = [e for e in readmap.get("files", []) if e.get("file") == rel]
        if len(entries) != 1 or entries[0].get("class") != "stage" or entries[0].get("workflows") != ["QA"]:
            problems.append(f"read map needs exactly one stage entry for {rel} limited to QA: {entries!r}")
        elif entries[0].get("variant") != variant:
            problems.append(f"{rel} variant is {entries[0].get('variant')!r}, expected {variant!r}"
                            + (" (qa-plan.md is read in both variants)" if rel == PLAN else ""))
        text = read(rel)
        if "(pending)" in text or "Not yet used" in text or len(text.encode("utf-8")) > FILE_CAP:
            problems.append(f"{rel} is still a stub or over {FILE_CAP} B ({len(text.encode('utf-8'))})")
    table = dispatcher_table(read(PROTOCOL))
    for cell, agent in DISPATCH_ROWS.items():
        if table.get(cell) != agent:
            problems.append(f"dispatcher maps {cell} to {table.get(cell)!r}, expected {agent}")
    return problems


def routing_problems(fixture: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for key, want in (("qa", "QA"), ("debug", "DEBUG")):
        got = law.route(fixture["requests"][key])["workflow"]
        if got != want:
            out.append(f"the {key} request {fixture['requests'][key]!r} routes to {got}, not {want}")
    return out


# ------------------------------------------------------------------------------------------------ transcript
_SWEEP: Dict[Tuple[str, str], str] = {}


def sweep_outcome(kind: str, root: Path) -> str:
    """'ok' or 'failed': the report kind rendered as a qa-re-plan report and run through the REAL sweep gate of `root`."""
    key = (str(root), kind)
    if key not in _SWEEP:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.md"
            path.write_text(SWEEP_REPORTS[kind], encoding="utf-8")
            try:
                proc = subprocess.run([sys.executable, str(root / "scripts" / "craftflow_qa_plan_gates.py"), "sweep", "--report", str(path)],
                                      capture_output=True, text=True, timeout=60)
                _SWEEP[key] = "ok" if proc.returncode == 0 else "failed"
            except (OSError, subprocess.SubprocessError):
                _SWEEP[key] = "failed"
    return _SWEEP[key]


def shape(fixture: Any) -> List[str]:
    if not isinstance(fixture, dict):
        return ["fixture must be an object"]
    problems: List[str] = []
    if fixture.get("workflow_type") != "QA":
        problems.append("workflow_type must be QA")
    expected = fixture.get("expected")
    if not isinstance(expected, dict) or not isinstance(expected.get("next_action"), str) or not expected["next_action"]:
        problems.append("expected.next_action must be a non-empty string (craftflow_machine.check_fixtures skips the fixture silently without it)")
    if not isinstance(expected, dict) or not isinstance(expected.get("denied_reads_line"), str):
        problems.append("expected.denied_reads_line must be a string")
    reqs = fixture.get("requests")
    if not isinstance(reqs, dict) or not all(isinstance(reqs.get(k), str) and reqs[k] for k in ("qa", "debug")):
        problems.append("requests needs non-empty `qa` and `debug` strings")
    cons = fixture.get("intent", {}).get("constraints") if isinstance(fixture.get("intent"), dict) else None
    if not isinstance(cons, list) or sum(1 for c in cons if isinstance(c, str) and c.startswith(PREFIX)) < 2:
        problems.append("intent.constraints must hold at least two `Denied reads:` entries")
    if not isinstance(fixture.get("sources"), list) or not fixture["sources"]:
        problems.append("sources must be a non-empty list")
    problems += grants.shape(fixture.get("grants"))  # H9: the grants negotiation, grant gate and preflight transcripts
    scenarios = fixture.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        return problems + ["fixture needs a non-empty `scenarios` list"]
    # Scenario floor: dropping the last scenario of a variant or approval mode must fail, not pass quietly.
    dicts = [sc for sc in scenarios if isinstance(sc, dict)]
    for variant in ("standard", "probe"):
        if not any(sc.get("variant") == variant for sc in dicts):
            problems.append(f"scenarios need at least one `{variant}` variant scenario")
    for mode in (True, False):
        if not any(sc.get("just_go") is mode for sc in dicts):
            problems.append(f"scenarios need at least one with just_go {str(mode).lower()}")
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


def sequence_problems(sc: Dict[str, Any], root: Optional[Path] = None) -> List[str]:
    base = Path(root) if root else Path(__file__).resolve().parent.parent
    steps, jg, variant, exp = sc["steps"], sc["just_go"], sc["variant"], sc["expected"]
    out: List[str] = []
    if steps[0]["op"] != "plan_done" or steps[0]["variant"] != variant:
        out.append(f"the first step must be plan_done for the {variant} variant")
    reviews: List[Tuple[int, str]] = []
    pruned: List[str] = []
    swept_ok = False
    asked = 0
    answered = approved = False
    gate: Optional[str] = None
    unblocked = False
    for i, s in enumerate(steps):
        op = s["op"]
        if unblocked:
            out.append(f"step {i}: {op} after the preflight task was unblocked")
            continue
        if op == "review":
            if variant == "probe":
                out.append(f"step {i}: the probe variant runs no plan review")
            n, verdict = s["pass"], s["verdict"]
            if n != len(reviews) + 1 or n > 2:
                out.append(f"step {i}: review pass {n} (at most 2 passes, in order)")
            if n == 2 and not swept_ok:
                out.append(f"step {i}: pass 2 ran without a passing amendment sweep")
            if verdict not in ("PASS", "FINDINGS") or (n == 2 and verdict != "PASS"):
                out.append(f"step {i}: pass {n} verdict {verdict!r} is not a path the law defines")
            reviews.append((n, verdict))
        elif op == "prune":
            pruned = sorted(s["tasks"])
            if reviews != [(1, "PASS")] or pruned != PRUNED:
                out.append(f"step {i}: prune after {reviews} of {pruned} (only a pass-1 PASS prunes exactly {PRUNED})")
        elif op == "replan":
            if not reviews or reviews[0][1] != "FINDINGS":
                out.append(f"step {i}: qa-re-plan ran without pass-1 FINDINGS")
            swept_ok = False
        elif op == "sweep":
            real = sweep_outcome(s["report"], base) if s["report"] in SWEEP_REPORTS else "unknown report"
            if real != s["outcome"]:
                out.append(f"step {i}: the real sweep gate gives {real!r}, the fixture says {s['outcome']!r}")
            swept_ok = s["outcome"] == "ok"
            nxt = steps[i + 1]["op"] if i + 1 < len(steps) else None
            if not swept_ok and nxt != "replan":
                out.append(f"step {i}: a failed sweep sends qa-re-plan back (next is {nxt})")
        elif op == "create_task":
            if s["phase"] == "qa-plan-review-2" and not swept_ok:
                out.append(f"step {i}: the pass-2 task was created before the sweep gate passed")
        elif op == "gate":
            gate = s["pending_gate"]
            if gate == "qa_test_plan_approval" and (jg or not _ready(variant, reviews)):
                out.append(f"step {i}: the approval gate needs a final PASS (or the probe plan) and no JUST_GO")
        elif op == "question":
            asked += 1
            if jg or gate != "qa_test_plan_approval" or asked > 1:
                out.append(f"step {i}: exactly one approval question, under the gate, never under JUST_GO")
        elif op == "answer":
            answered = asked == 1
        elif op == "event":
            if s["name"] != "test_plan_approved":
                continue
            auto = s.get("auto")
            if not _ready(variant, reviews):
                out.append(f"step {i}: test_plan_approved before the plan is ready for approval")
            if jg and auto != "just_go":
                out.append(f"step {i}: under JUST_GO the approval is logged with `auto: just_go`")
            if not jg and (auto is not None or not answered):
                out.append(f"step {i}: a manual approval follows the user's answer and carries no `auto`")
            approved = True
        elif op == "unblock":
            if s["task"] == "qa-preflight":
                if not approved:
                    out.append(f"step {i}: qa-preflight unblocked before test_plan_approved")
                unblocked = True
    if not unblocked:
        out.append("the transcript ends before the preflight task is unblocked")
    if jg and asked:
        out.append("a JUST_GO transcript asked a question")
    if not jg and (asked != 1 or not answered) and approved:
        out.append("a manual approval needs exactly one question and an answer")
    derived = {"pruned": pruned, "passes": len(reviews), "approval": "auto" if jg else "wait"}
    for key, value in derived.items():
        if key not in exp:
            out.append(f"expected lacks `{key}` (the transcript derives {value!r}); every scenario states all of {sorted(derived)}")
        elif exp[key] != value:
            out.append(f"expected {key} {exp[key]!r}, the transcript derives {value!r}")
    return [f"{sc['name']}: {p}" for p in out]


def _ready(variant: str, reviews: List[Tuple[int, str]]) -> bool:
    return variant == "probe" or (bool(reviews) and reviews[-1][1] == "PASS")


def check_qa(fixture: Any, root: Path) -> List[Tuple[str, List[str]]]:
    seq: List[str] = []
    for sc in fixture["scenarios"]:
        seq += sequence_problems(sc, root)
    # The grammar fixture is test data owned by the checker's own plugin tree, not law of the tree under check
    # (a `--plugin-root` copy carries only the registered replay fixtures).
    cases = json.loads((Path(__file__).resolve().parents[1] / CASES).read_text(encoding="utf-8"))

    def read(rel: str) -> str:
        return rd(root, rel)

    return [
        ("routing law sends the QA request to QA and the repair request to DEBUG", routing_problems(fixture)),
        ("registry, stub removal, qa-plan in both variants and dispatcher rows", registry_problems(read)),
        ("doc pins", pin_problems(read)),
        ("Denied reads grammar and scaffold rendering", denied_reads_problems(cases, fixture)),
        ("plan review DAG, sweep gate and test-plan approval transcript", seq),
    ] + grants.check_grants(fixture, read)


# fixture name -> (shape, run(fixture, root)); same registry shape as craftflow_route_replay_ch.CHECKS
CHECKS: Dict[str, Tuple[Callable[[Any], List[str]], Callable[[Any, Path], List[Tuple[str, List[str]]]]]] = {
    "qa-planning-replay.json": (shape, check_qa),
}
