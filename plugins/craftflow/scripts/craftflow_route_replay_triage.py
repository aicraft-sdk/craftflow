#!/usr/bin/env python3
"""H7 replay checks for the TRIAGE route (used by craftflow_route_replay_check.py).

One fixture, `triage-pause-resume.json`: scenarios whose `steps` are the router's observable ops (announce, mint, agent contract,
gate, question, answer, grill, design saved, second-pass dispatch, out-of-scope write, terminal status, memory, handoff offer).
The checks read the LIVE route law, graph, kernel pointer, protocol dispatcher row, read map and Cursor binding of the plugin
root being checked:
  routing         every scenario request routes to TRIAGE under the routing law.
  doc pins        the law sentences the transcript relies on appear verbatim in the live files (`pin_problems`).
  transcript      the agent contract outcome comes from the REAL validator; the pauses (JUST_GO included), the second passes on
                  the same workflow, the grill and the cap, the out-of-scope write by the router, terminal-only memory (PP-4) and
                  the ask-once handoff hold. The oracle models phase state (grilling, pending gate) and prior-event state (a
                  question asked, an offer made, a decline recorded) in every arm.
  registry        the two files are registered in the read map, are no longer stubs and fit the byte cap; the dispatcher row exists.
  Cursor          the TRIAGE chain and the eight gate rows (`GATE_ROWS`) exist in routes.md.
  live CLI        a TRIAGE parent mints, finalizes, records a non-interactive decline, and mints a BUILD child on an accept.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import craftflow_route_replay_ch as chmod  # shared `section`
import craftflow_route_replay_handoff as hand
import craftflow_routing_law as law
from craftflow_contract_validate_triage import mask_inert
from craftflow_route_replay_triage_seq import (
    coverage_wants, sequence_problems, shape)
from craftflow_route_replay_triage_spec import (
    AGENT, CURSOR_PINS, CURSOR_ROUTES, DOC_PINS, FAILED, FILE_CAP, FRAGMENT_PINS, GATE_ROWS, GRAPH, HarnessError, KERNEL,
    PROTOCOL, ROUTE, SLUG_PATTERN, START, contract_fields, contract_outcome, contract_text, hand_brief, pin_problems, rd,
    rejected_enhancement)


__all__ = [
    "AGENT",
    "CHECKS",
    "CURSOR_PINS",
    "CURSOR_ROUTES",
    "DOC_PINS",
    "FAILED",
    "FRAGMENT_PINS",
    "GATE_ROWS",
    "GRAPH",
    "HarnessError",
    "KERNEL",
    "PROTOCOL",
    "ROUTE",
    "SLUG_PATTERN",
    "START",
    "contract_fields",
    "contract_outcome",
    "contract_text",
    "coverage_wants",
    "cursor_problems",
    "live_problems",
    "mask_inert",
    "pin_problems",
    "registry_problems",
    "rejected_enhancement",
    "routing_problems",
    "sequence_problems",
    "shape",
]


def routing_problems(fixture: Dict[str, Any]) -> List[str]:
    return [f"{sc['name']}: {sc['request']!r} routes to {got}, not TRIAGE" for sc in fixture["scenarios"]
            if (got := law.route(sc["request"])["workflow"]) != "TRIAGE"]


def registry_problems(root: Path) -> List[str]:
    readmap = json.loads(rd(root, "config/router-readmap.json"))
    problems: List[str] = []
    if readmap.get("variants", {}).get("TRIAGE") != ["standard"]:
        problems.append("read map variants.TRIAGE is not ['standard']")
    for rel in (ROUTE, GRAPH):
        entries = [e for e in readmap.get("files", []) if e.get("file") == rel]
        if len(entries) != 1 or entries[0].get("class") != "start" or entries[0].get("workflows") != ["TRIAGE"]:
            problems.append(f"read map needs exactly one start entry for {rel} limited to TRIAGE: {entries!r}")
        text = rd(root, rel)
        if "not yet available" in text.lower() or "(pending)" in text or len(text.encode("utf-8")) > FILE_CAP:
            problems.append(f"{rel} is still a stub or over {FILE_CAP} B ({len(text.encode('utf-8'))})")
    phases = chmod.section(rd(root, ROUTE), "TRIAGE phases")
    enum = next((l for l in rd(root, START).splitlines() if l.startswith("phase:{")), "")
    for token in ("triage", "memory-finalize"):
        if f"`{token}`" not in phases or token not in enum:
            problems.append(f"phase token {token} is missing from `### TRIAGE phases` or the task-metadata enum")
    table = {}
    for line in rd(root, PROTOCOL).split("## Explicit Dispatcher", 1)[-1].splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) == 2:
            table[cells[0]] = cells[1]
    if table.get("`triage`") != "`craftflow:triage-agent`":
        problems.append(f"dispatcher maps `triage` to {table.get('`triage`')!r}")
    agent = root / AGENT
    if not agent.is_file() or "model: sonnet" not in agent.read_text(encoding="utf-8").split("---")[1]:
        problems.append(f"{AGENT} is missing or not pinned to sonnet")
    return problems


def cursor_problems(root: Path) -> List[str]:
    routes = rd(root, CURSOR_ROUTES)
    body = chmod.section(routes, "TRIAGE")
    problems = [f"{CURSOR_ROUTES} ### TRIAGE lacks {p!r}" for p in CURSOR_PINS if p not in body]
    gates = chmod.section(routes, "Cursor route gate answers")
    every: List[str] = []
    for gate, rows_spec in GATE_ROWS.items():
        rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in gates.splitlines() if l.startswith(f"| `{gate}` |")]
        every += [" ".join(r) for r in rows]
        if len(rows) != len(rows_spec):
            problems.append(f"the `{gate}` gate has {len(rows)} rows, expected {len(rows_spec)}")
        for reply, needs in rows_spec:
            action = next((r[2] for r in rows if len(r) == 3 and r[1] == reply), None)
            if action is None:
                problems.append(f"the `{gate}` gate has no row for the reply {reply!r}")
            else:
                problems += [f"the `{gate}` row for {reply!r} lacks {n!r}" for n in needs if n not in action]
    failed_rows = [l for l in gates.splitlines() if l.startswith("| `triage_agent_failed` |")]
    if not failed_rows:
        problems.append("the retry | end table has no triage_agent_failed row")
    else:
        cells = [c.strip() for c in failed_rows[0].strip().strip("|").split("|")]
        for col, needs in ((1, ("re-dispatch the same task", "clear `pending_gate`")), (2, ("`workflow_failed`", "terminal memory", "clear `pending_gate`"))):
            problems += [f"the triage_agent_failed row lacks {n!r} in the {'retry' if col == 1 else 'end'} cell" for n in needs
                         if len(cells) != 3 or n not in cells[col]]
    if "skip" in " ".join(every).lower():
        problems.append("a TRIAGE gate row offers skip")
    if "AskUserQuestion" in body:
        problems.append("the Cursor chain uses AskUserQuestion")
    return problems


def live_problems(root: Path) -> List[str]:
    """A TRIAGE parent mints with phase triage and finalizes; a non-interactive decline mints nothing and BUILD stays refused; an
    accepted BUILD mints a child linked to the brief."""
    problems: List[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        lab = hand.Lab(root, os.path.join(tmp, "decline"), "TRIAGE")
        parent = json.loads((lab.dir / f"{lab.parent}.json").read_text(encoding="utf-8"))
        started = next((h for h in parent.get("status_history", []) if h.get("event") == "workflow_started"), {})
        if (parent.get("workflow_type"), started.get("phase")) != ("TRIAGE", "triage"):
            problems.append(f"parent artifact is {parent.get('workflow_type')} started in phase {started.get('phase')}")
        rel = hand_brief(lab.parent)
        (lab.project / rel).parent.mkdir(parents=True, exist_ok=True)
        (lab.project / rel).write_text("# brief\n", encoding="utf-8")
        args = ("--target", "BUILD", "--input", rel, "--input-kind", "brief", "--source-route", "TRIAGE")
        code, _, err = lab.cli(*args)
        if code != 3 or lab.children():
            problems.append(f"BUILD without an accept: exit {code} (want 3), children {lab.children()}, stderr {err.strip()!r}")
        rc = lab.cli("--record-decline", "--reason", "non_interactive", "--detail", "tool_unavailable", "--target", "BUILD")[0]
        declined = [(e.get("reason"), e.get("detail")) for e in lab.events(lab.parent) if e.get("event") == "handoff_declined"]
        if rc != 0 or declined != [("non_interactive", "tool_unavailable")]:
            problems.append(f"non-interactive decline: exit {rc}, events {declined}")
        if lab.cli(*args)[0] != 3 or lab.children():
            problems.append("a declined BUILD handoff was minted or not refused with exit 3")
        acc = hand.Lab(root, os.path.join(tmp, "accept"), "TRIAGE")
        rel = hand_brief(acc.parent)
        (acc.project / rel).parent.mkdir(parents=True, exist_ok=True)
        (acc.project / rel).write_text("# brief\n", encoding="utf-8")
        code, out, err = acc.cli("--record-accept", "--target", "BUILD", "--answer", "yes")
        accepted = hand.value(out, "accepted_event_id")
        if code != 0 or not accepted:
            return problems + [f"--record-accept: exit {code}, out {out.strip()!r}, err {err.strip()!r}"]
        code, out, err = acc.cli("--target", "BUILD", "--input", rel, "--input-kind", "brief", "--source-route", "TRIAGE",
                                 "--accepted-answer", accepted)
        child = hand.value(out, "child_workflow_uuid")
        if code != 0 or not child:
            return problems + [f"BUILD handoff after an accept: exit {code}, out {out.strip()!r}, err {err.strip()!r}"]
        try:
            art = json.loads((acc.dir / f"{child}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:  # a printed child id with no readable artifact is a named FAIL
            return problems + [f"BUILD handoff printed child {child!r} but its child artifact is unreadable: {exc}"]
        link = art.get("handoff") or {}
        got = (art.get("workflow_type"), art.get("parent_workflow_uuid"), link.get("source_route"), link.get("input_kind"), link.get("input_path"))
        if got != ("BUILD", acc.parent, "TRIAGE", "brief", rel):
            problems.append(f"child artifact link is {got}")
        if "handoff_started" not in [e.get("event") for e in acc.events(acc.parent)]:
            problems.append("parent log lacks handoff_started")
    return problems


def check_triage(fixture: Any, root: Path) -> List[Tuple[str, List[str]]]:
    seq: List[str] = []
    for sc in fixture["scenarios"]:
        seq += sequence_problems(sc, root)
    return [
        ("routing law sends the requests to TRIAGE", routing_problems(fixture)),
        ("doc pins", pin_problems(lambda rel: rd(root, rel))),
        ("agent contract, pauses, second passes, grill, out-of-scope, terminal and handoff transcript", seq),
        ("registry, stub removal, phases and dispatcher row", registry_problems(root)),
        ("Cursor chain and TRIAGE gate rows", cursor_problems(root)),
        ("live CLI: TRIAGE mint, decline and BUILD handoff", hand.live(live_problems, root)),
    ]


# fixture name -> (shape, run(fixture, root)); same registry shape as craftflow_route_replay_ch.CHECKS
CHECKS: Dict[str, Tuple[Callable[[Any], List[str]], Callable[[Any, Path], List[Tuple[str, List[str]]]]]] = {
    "triage-pause-resume.json": (shape, check_triage),
}
