#!/usr/bin/env python3
"""P8 Stage B: the workflow machine in shadow mode (ADR-0082, SPEC-0037).

The SubagentStop audit hook calls `hook_observe()` after each craftflow agent returns. It works out which machine
models the workflow, which agents that machine expected next, and whether the agent that just returned is one of them,
then logs one `machine_shadow` row. Routing never reads these rows: the router keeps deciding from its own prose.
`craftflow_machine.py shadow-report` turns the rows into the Stage B exit check (an agreed number of workflows with zero
disagreements).

Shadow state lives in the rows themselves (`shadow_state`), so no new state file is written: the next call reads the
last row of the same workflow back from the hook event log.

Unmodeled input (a route with no machine, a verdict no state handles, an agent no state names) is logged with a note
that starts with "unmodeled" and never raises. Python 3.9, stdlib only.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ALIASES = {"APPROVE": "CLEAN", "CHANGES_REQUESTED": "FINDINGS", "ISSUES_FOUND": "FINDINGS", "FAIL": "FINDINGS",
           "REFUTED": "FINDINGS"}
# Agentless states whose phases still dispatch agents (recheck re-runs review, hunt and verify as needed).
PHASE_AGENTS = {"re-review": "code-reviewer", "re-hunt": "silent-failure-hunter", "re-verify": "integration-verifier"}
LOG_TAIL_BYTES = 2_000_000
MAX_DIVERGENCE_RATE = 0.005  # ADR-0082 amended 2026-11-23; see allowed_disagreements()
BACKFILL_SOURCE = "backfill"
NO_WORKFLOW_SOURCE = "no_workflow"  # a craftflow agent returned and the session's route could not be inferred
SESSION_SOURCE = "session"  # judged against a route inferred from the session's first craftflow agent (ADR-0093)
SESSION_PREFIX = "session:"
# The route a session is judged as, from the first craftflow agent it returns when no workflow artifact exists.
SESSION_ROUTE_BY_FIRST_AGENT = {"component-builder": "BUILD", "bug-investigator": "DEBUG", "planner": "PLAN",
                                "code-reviewer": "REVIEW", "triage-agent": "TRIAGE", "qa-researcher": "QA"}
ROUTES = {"PLAN": "plan", "DEBUG": "debug", "REVIEW": "review", "TRIAGE": "triage"}
# A TRIAGED triage result that asks for the grill (NEXT_ACTION grill, NEEDS_GRILLING true; H7).
GRILL_VERDICT = "TRIAGED:grill"
# QA agents return PASS/FAIL/BLOCKED; the QA machines name the router's event per state (ADR-0086 amendment).
STATE_ALIASES = {"qa-research": {"PASS": "DONE", "BLOCKED": "GRANT_NEEDED"}, "qa-plan": {"PLAN_CREATED": "DONE"},
                 "qa-re-plan": {"PLAN_CREATED": "DONE"}, "qa-preflight": {"PASS": "READY"}, "qa-build": {"PASS": "BUILT"},
                 "triage": {GRILL_VERDICT: "GRILL"}}
# States whose agent fans out (one dispatch per source) before one consolidated transition: a repeat return of the
# same agent after the state has moved on is still expected.
FANOUT_STATES = ("qa-research",)
# Agents only the standard QA graph dispatches; rejudge replays a QA workflow without them as a probe.
QA_STANDARD_ONLY = ("plan-gap-reviewer", "code-reviewer", "silent-failure-hunter")
REJUDGE_PREFIX = "unmodeled route "


def verdict_of(message: str) -> Optional[str]:
    """The verdict an agent returned: the CONTRACT envelope's "s", else a YAML `STATUS:` line, else None.

    A triage `STATUS: TRIAGED` with `NEXT_ACTION: grill` is GRILL_VERDICT, the result that opens the grill gate."""
    match = re.search(r"CONTRACT\s*(\{[^\n]*\})", message or "")
    if match:
        try:
            value = json.loads(match.group(1)).get("s")
            if isinstance(value, str) and value:
                return value
        except (ValueError, AttributeError):
            pass
    match = re.search(r"^\s*STATUS:\s*([A-Z_]+)", message or "", re.MULTILINE)
    if match and match.group(1) == "TRIAGED" and re.search(r"^\s*NEXT_ACTION:\s*grill\b", message, re.MULTILINE):
        return GRILL_VERDICT
    return match.group(1) if match else None


def machine_for(workflow_type: Optional[str], build_mode: Optional[str]) -> Optional[str]:
    """`build_mode` is the route's mode: BUILD's build_mode, or QA's qa_scope (see mode_of)."""
    if workflow_type == "BUILD":
        return "build-fast" if build_mode == "fast_path" else "build-standard"
    if workflow_type == "QA":
        return "qa-probe" if build_mode == "probe" else "qa-standard"
    return ROUTES.get(str(workflow_type))


def mode_of(workflow: dict) -> Optional[str]:
    """The mode machine_for reads from a workflow artifact: QA's `qa.qa_scope`, else `build_mode`."""
    if workflow.get("workflow_type") == "QA":
        qa = workflow.get("qa")
        return qa.get("qa_scope") if isinstance(qa, dict) else None
    return workflow.get("build_mode")


def _agents(state: dict) -> List[str]:
    if state.get("agent"):
        return state["agent"].split("+")
    return [PHASE_AGENTS[p] for p in state.get("phases", []) if p in PHASE_AGENTS]


def _targets(state: dict) -> List[str]:
    out = []
    for target in (state.get("on") or {}).values():
        out.append(target["target"] if isinstance(target, dict) else target)
    return out


def _expected(machine: dict, at: str, waiting: List[str]) -> Dict[str, str]:
    """Agent name -> the state that would run it, for every agent the machine allows next from `at`."""
    states = machine["states"]
    if waiting:
        return {agent: at for agent in waiting}
    out: Dict[str, str] = {}
    seen, frontier = set(), [at]
    while frontier:
        name = frontier.pop(0)
        if name in seen or name not in states:
            continue
        seen.add(name)
        state = states[name]
        for agent in _agents(state):
            out.setdefault(agent, name)
        if not state.get("agent"):  # agentless: the next agent may come from any successor
            frontier.extend(_targets(state))
    return out


def _event(state: dict, verdict: Optional[str], name: str = "") -> Optional[str]:
    handled = state.get("on") or {}
    if verdict in handled:
        return verdict
    mapped = STATE_ALIASES.get(name, {}).get(str(verdict))
    if mapped in handled:
        return mapped
    alias = ALIASES.get(str(verdict))
    return alias if alias in handled else None


def _locate(machine: dict, agent: str) -> Optional[str]:
    states = machine["states"]
    if agent in _agents(states[machine["initial"]]):
        return machine["initial"]
    return next((name for name, state in states.items() if agent in _agents(state)), None)


def _row(machine_id, state, nxt, agree, expected, note, agent, verdict) -> dict:
    return {"machine": machine_id, "state": state, "next": nxt, "agree": agree, "expected": sorted(expected),
            "note": note, "agent": agent, "verdict": verdict}


def _step(machine: dict, policy: dict, shadow: dict, name: str, agent: str, verdict: Optional[str]
          ) -> Tuple[Optional[str], Optional[str], dict]:
    """Apply one agent result at state `name`. Returns (next state or None while waiting, note, new shadow state)."""
    from craftflow_machine import MachineError, next_state  # same directory; imported lazily for the hook's start-up

    state = machine["states"][name]
    event = _event(state, verdict, name)
    if event is None:
        return None, f"unmodeled verdict {verdict!r} at {name}", {}
    parallel = state.get("agent", "").count("+") > 0
    if parallel:
        pending = shadow.get("waiting") if shadow.get("at") == name and shadow.get("waiting") else _agents(state)
        pending = list(pending)
        pending.remove(agent)  # one occurrence: the reviewer runs once per axis
        results = (shadow.get("results") if shadow.get("at") == name else None) or []
        results = results + [event]
        if pending:
            return None, None, {"at": name, "waiting": pending, "results": results, "counters": shadow.get("counters", {})}
        event = "FINDINGS" if "FINDINGS" in results else event
    elif not state.get("agent") and event not in ("FINDINGS",):
        # a recheck agent came back clean: the remaining rechecks, or the state's successors, come next
        return None, None, {"at": name, "waiting": [], "counters": shadow.get("counters", {})}
    try:
        nxt, _effects, counters = next_state(machine, name, event, shadow.get("counters", {}), policy)
    except MachineError as exc:
        return None, f"unmodeled: {exc}", {}
    new = {"at": nxt, "waiting": [], "counters": counters}
    if name in FANOUT_STATES and nxt != name:
        new["fanout_from"] = name
    return nxt, None, new


def observe(machines: Dict[str, dict], policy: dict, shadow: dict, workflow_type: Optional[str],
            build_mode: Optional[str], agent: str, verdict: Optional[str]) -> Tuple[dict, dict]:
    """One returned agent -> (machine_shadow row, new shadow state). Never raises on unmodeled input."""
    agent = agent.split(":")[-1]
    machine_id = machine_for(workflow_type, build_mode)
    machine = machines.get(machine_id) if machine_id else None
    if machine is None:
        return _row(None, None, None, None, [], f"unmodeled route {workflow_type!r}", agent, verdict), {}
    at = shadow.get("at")
    if at not in machine["states"]:
        name = _locate(machine, agent)
        if name is None:
            return _row(machine_id, None, None, None, [], f"unmodeled agent {agent!r}", agent, verdict), {}
        nxt, note, new = _step(machine, policy, {}, name, agent, verdict)
        return _row(machine_id, name, nxt, None, [], note, agent, verdict), new
    expected = _expected(machine, at, shadow.get("waiting") or [])
    fanout = shadow.get("fanout_from")
    if fanout in machine["states"] and not shadow.get("waiting"):
        for extra in _agents(machine["states"][fanout]):
            expected.setdefault(extra, fanout)
    if agent in expected:
        name, agree = expected[agent], True
        carry = shadow if name == at else {"counters": shadow.get("counters", {})}
    else:
        name, agree = _locate(machine, agent), False
        if name is None:  # an agent the machine never names (a research helper, say): not a disagreement
            return _row(machine_id, at, None, None, expected, f"unmodeled agent {agent!r}", agent, verdict), shadow
        carry = {"counters": shadow.get("counters", {})}
    nxt, note, new = _step(machine, policy, carry, name, agent, verdict)
    return _row(machine_id, name, nxt, agree, expected, note, agent, verdict), new


def allowed_disagreements(judged: int) -> int:
    """How many disagreeing rows Stage B tolerates over `judged` judged rows (ADR-0082 amended 2026-11-23):
    MAX_DIVERGENCE_RATE of them, and never fewer than one, because at Stage B volumes the rate rounds to zero."""
    return max(1, int(judged * MAX_DIVERGENCE_RATE))


def report_rows(rows: List[dict], need: int) -> dict:
    """The Stage B exit check, plus measures that describe the log (row counts by agreement, the divergence rate over
    judged rows, the first and last row dates, the days with rows, how many rows were backfilled).

    `exit_criterion_met` is `clean_workflows >= need` and `disagree_rows <= allowed_disagreements(judged)`
    (ADR-0082 amended 2026-11-23: a small rate is tolerated, and backfilled rows count like live ones). Each
    disagreement is still read before Stage C; that is a person's step, not this check."""
    agreed: Dict[str, bool] = {}
    bad: Dict[str, int] = {}
    counts = {True: 0, False: 0, None: 0}
    days = set()
    backfilled = 0
    skipped = 0
    skipped_sessions = set()
    for row in rows:
        if row.get("event") == "machine_shadow" and row.get("source") == NO_WORKFLOW_SOURCE:
            skipped += 1
            skipped_sessions.add(row.get("session_id") or "unknown")
            continue
        if row.get("event") != "machine_shadow" or not row.get("workflow"):
            continue
        wf = str(row["workflow"])
        agree = row.get("agree")
        counts[agree if agree in (True, False) else None] += 1
        if row.get("source") == BACKFILL_SOURCE:
            backfilled += 1
        ts = row.get("ts")
        if isinstance(ts, str) and len(ts) >= 10:
            days.add(ts[:10])
        if agree is False:
            bad[wf] = bad.get(wf, 0) + 1
        elif agree is True:
            agreed[wf] = True
    clean = sorted(wf for wf in agreed if wf not in bad)
    disagreements = sum(bad.values())
    judged = counts[True] + counts[False]
    allowed = allowed_disagreements(judged)
    return {"clean_workflows": len(clean), "need": need, "disagreements": disagreements,
            "disagreeing_workflows": sorted(bad), "allowed_disagreements": allowed,
            "max_divergence_rate": MAX_DIVERGENCE_RATE,
            "exit_criterion_met": len(clean) >= need and disagreements <= allowed,
            "agree_rows": counts[True], "disagree_rows": counts[False], "unmodeled_rows": counts[None],
            "backfilled_rows": backfilled,
            "no_workflow_rows": skipped, "no_workflow_sessions": len(skipped_sessions),
            "divergence_rate": round(counts[False] / judged, 4) if judged else None,
            "first_row": min(days) if days else None, "last_row": max(days) if days else None,
            "active_days": len(days)}


def _read_rows(log: Path, tail: Optional[int] = None) -> List[dict]:
    try:
        with log.open("rb") as fh:
            if tail:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - tail))
            text = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("event") == "machine_shadow":
            rows.append(row)
    return rows


def report(log: Path, need: int) -> dict:
    return report_rows(_read_rows(log), need)


def _read_all(log: Path) -> List[dict]:
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _workflows_by_session(workflows_dir: Path) -> Dict[str, List[dict]]:
    by_session: Dict[str, List[dict]] = {}
    for path in sorted(workflows_dir.glob("*.json")) if workflows_dir.is_dir() else []:
        try:
            wf = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(wf, dict) and wf.get("workflow_uuid") and isinstance(wf.get("session_id"), str):
            by_session.setdefault(wf["session_id"], []).append(wf)
    return by_session


def _final_text(transcript_path) -> Optional[str]:
    from craftflow_transcript_usage import summarize_transcript

    summary = summarize_transcript(transcript_path, want_final_text=True)
    return None if summary.get("error") else (summary.get("final_text") or None)


def backfill_check(log: Path, workflows_dir: Path, machines: Dict[str, dict], policy: dict,
                   final_text=_final_text, write: bool = False) -> dict:
    """Could logs written before shadow mode be replayed through the machine? Read-only unless `write`.

    Joins each craftflow `agent_usage` row to a workflow artifact by session id (a session with two or more
    workflows is ambiguous and skipped, never guessed), recovers the agent's verdict from its transcript (path from
    the matching `subagent_stop` row), then dry-runs only the workflows whose every return was recovered.

    With `write`, the recovered rows are appended to the log tagged `source: "backfill"`, where `shadow-report`
    counts them like live rows (ADR-0082 amended 2026-11-23). A workflow already in the log is never appended twice.
    Without it nothing is written and `written_rows` is 0."""
    rows = _read_all(log)
    transcripts = {r.get("agent_id"): r.get("agent_transcript_path") for r in rows
                   if r.get("event") == "subagent_stop" and r.get("agent_id")}
    by_session = _workflows_by_session(workflows_dir)
    returns = [r for r in rows if r.get("event") == "agent_usage"
               and str(r.get("agent_type", "")).startswith("craftflow:")]
    stats = {"craftflow_returns": len(returns), "with_workflow": 0, "ambiguous_session": 0, "no_workflow": 0,
             "with_verdict": 0}
    per_wf: Dict[str, List[Tuple[dict, str, Optional[str]]]] = {}
    for ret in returns:
        matches = by_session.get(str(ret.get("session_id")), [])
        if len(matches) > 1:
            stats["ambiguous_session"] += 1
            continue
        if not matches:
            stats["no_workflow"] += 1
            continue
        stats["with_workflow"] += 1
        wf = matches[0]
        verdict = None
        text = final_text(transcripts.get(ret.get("agent_id")))
        if text:
            verdict = verdict_of(text)
        if verdict:
            stats["with_verdict"] += 1
        per_wf.setdefault(wf["workflow_uuid"], []).append((wf, ret["agent_type"], verdict))
    already = {str(r.get("workflow")) for r in rows if r.get("event") == "machine_shadow" and r.get("workflow")}
    dry_rows: List[dict] = []
    new_rows: List[dict] = []
    incomplete = 0
    for uuid, items in per_wf.items():
        if any(v is None for _, _, v in items):
            incomplete += 1
            continue
        state: dict = {}
        for wf, agent, verdict in items:
            row, state = observe(machines, policy, state, wf.get("workflow_type"), mode_of(wf), agent, verdict)
            built = {"event": "machine_shadow", "workflow": uuid, "source": BACKFILL_SOURCE, **row}
            dry_rows.append(built)
            if uuid not in already:
                new_rows.append(built)
    written = 0
    if write and new_rows:
        try:
            with log.open("a", encoding="utf-8") as fh:
                for row in new_rows:
                    fh.write(json.dumps(row, sort_keys=True) + "\n")
            written = len(new_rows)
        except OSError as exc:
            return {**stats, "error": f"cannot append to {log}: {exc}", "written_rows": 0}
    dry = report_rows(dry_rows, need=0)
    return {**stats, "replayable_workflows": len(per_wf) - incomplete, "incomplete_workflows": incomplete,
            "dry_run": {k: dry[k] for k in ("agree_rows", "disagree_rows", "unmodeled_rows", "divergence_rate",
                                            "disagreeing_workflows")},
            "already_logged_workflows": len([u for u in per_wf if u in already]),
            "written_rows": written, "counts_toward_stage_b": True}


def rejudge(log: Path, machines: Dict[str, dict], policy: dict, write: bool = False) -> dict:
    """Replay rows logged as `unmodeled route 'X'` once route X has a machine. Read-only unless `write`.

    A workflow is rejudged only when every one of its rows is such a row, so a workflow with a live judged row or an
    earlier rejudge is never written twice. The rows are replayed in log order through observe(). The row does not say
    which QA scope ran, so a QA workflow is replayed as `standard` when it dispatched an agent only that graph uses,
    else as `probe`; each written row records `mode` and `mode_source: "inferred"`. With `write` the rows are appended
    tagged `source: "backfill"`, `backfill_kind: "rejudge"`, and shadow-report counts them like live rows."""
    by_wf: Dict[str, List[dict]] = {}
    for row in _read_rows(log):
        if row.get("workflow"):
            by_wf.setdefault(str(row["workflow"]), []).append(row)
    out_rows: List[dict] = []
    modes: Dict[str, str] = {}
    still, done = 0, 0
    for uuid, rows in by_wf.items():
        notes = [str(r.get("note") or "") for r in rows]
        if not all(n.startswith(REJUDGE_PREFIX) for n in notes) or any(r.get("source") for r in rows):
            continue
        route = notes[0][len(REJUDGE_PREFIX):].strip("'\"")
        agents = [str(r.get("agent") or "") for r in rows]
        mode = None
        if route == "QA":
            mode = "standard" if any(a in QA_STANDARD_ONLY for a in agents) else "probe"
        if machines.get(machine_for(route, mode) or "") is None:
            still += 1
            continue
        done += 1
        if mode:
            modes[uuid] = mode
        state: dict = {}
        for old in sorted(rows, key=lambda r: str(r.get("ts", ""))):
            row, state = observe(machines, policy, state, route, mode, str(old.get("agent") or ""), old.get("verdict"))
            out_rows.append({"ts": old.get("ts"), "event": "machine_shadow", "workflow": uuid, "source": BACKFILL_SOURCE,
                             "backfill_kind": "rejudge", "mode": mode, "mode_source": "inferred" if mode else None,
                             **row, "shadow_state": state})
    written = 0
    if write and out_rows:
        try:
            with log.open("a", encoding="utf-8") as fh:
                for row in out_rows:
                    fh.write(json.dumps(row, sort_keys=True) + "\n")
            written = len(out_rows)
        except OSError as exc:
            return {"error": f"cannot append to {log}: {exc}", "written_rows": 0}
    dry = report_rows(out_rows, need=0)
    return {"rejudged_workflows": done, "still_unmodeled_workflows": still, "modes": modes,
            "dry_run": {k: dry[k] for k in ("clean_workflows", "agree_rows", "disagree_rows", "unmodeled_rows",
                                            "divergence_rate", "disagreeing_workflows")},
            "written_rows": written, "counts_toward_stage_b": True}


def hook_observe(log: Path, workflow: dict, agent: str, message: str, machines: Dict[str, dict], policy: dict) -> dict:
    """Build the machine_shadow row for one returned agent of `workflow` (the latest workflow artifact)."""
    uuid = workflow.get("workflow_uuid")
    shadow: dict = {}
    for row in reversed(_read_rows(log, LOG_TAIL_BYTES)):
        if row.get("workflow") == uuid:
            shadow = row.get("shadow_state") or {}
            break
    row, new = observe(machines, policy, shadow, workflow.get("workflow_type"), mode_of(workflow), agent,
                       verdict_of(message))
    return {"workflow": uuid, **row, "shadow_state": new}


def session_observe(log: Path, session_id: str, agent: str, message: str, machines: Dict[str, dict], policy: dict
                    ) -> Optional[dict]:
    """ADR-0093: judge a craftflow agent return when no workflow artifact exists, as a workflow named
    `session:<session_id>`. The first return picks the route (SESSION_ROUTE_BY_FIRST_AGENT); later returns reuse it
    from the session's last row. Returns None when the route cannot be inferred (the caller logs a no_workflow row)."""
    uuid = SESSION_PREFIX + session_id
    shadow: dict = {}
    route = None
    for row in reversed(_read_rows(log, LOG_TAIL_BYTES)):
        if row.get("workflow") == uuid:
            shadow = row.get("shadow_state") or {}
            route = row.get("inferred_route")
            break
    if route is None:
        route = SESSION_ROUTE_BY_FIRST_AGENT.get(agent.split(":")[-1])
    if route is None:
        return None
    row, new = observe(machines, policy, shadow, route, None, agent, verdict_of(message))
    return {"workflow": uuid, "source": SESSION_SOURCE, "inferred_route": route, **row, "shadow_state": new}
