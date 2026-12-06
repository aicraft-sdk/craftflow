#!/usr/bin/env python3
"""Tests for P8 Stage B: the workflow machine in shadow mode (ADR-0082, SPEC-0037).

After each craftflow agent returns, the SubagentStop audit hook asks scripts/craftflow_machine_shadow.py what the
machine expects next and whether the agent that just returned is one the machine expected. It only logs
(`machine_shadow` rows); routing never reads it. `craftflow_machine.py shadow-report` turns the log into the Stage B
exit check: an agreed number of clean workflows, with at most a 0.5% divergence rate and never fewer than one
disagreeing row tolerated, counting backfilled rows (ADR-0082 amended 2026-11-23).

Run from anywhere: python3 tools/craftflow-plugin/plugins/craftflow/tests/fixtures/test_craftflow_machine_shadow.py
"""
import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN / "scripts"))
shadow = importlib.import_module("craftflow_machine_shadow")
machine = importlib.import_module("craftflow_machine")

FAILS = []
MACHINES = machine.load_all(PLUGIN / "config/machines")
POLICY = json.loads((PLUGIN / "config/policy.json").read_text(encoding="utf-8"))


def check(name, ok, detail=""):
    print(("  PASS: " if ok else "  FAIL: ") + name + ("" if ok else f" -- {detail}"))
    if not ok:
        FAILS.append(name)


def run(steps, workflow_type="BUILD", build_mode="standard"):
    state, rows = {}, []
    for agent, verdict in steps:
        row, state = shadow.observe(MACHINES, POLICY, state, workflow_type, build_mode, agent, verdict)
        rows.append(row)
    return rows


print("[verdicts]")
check("reads the CONTRACT envelope", shadow.verdict_of('CONTRACT {"s":"APPROVE","b":false,"cr":0}\n## Review') == "APPROVE")
check("reads a YAML STATUS line", shadow.verdict_of("```yaml\nverdict:\n  STATUS: PASS\n```") == "PASS")
check("no verdict reads as None", shadow.verdict_of("no contract here") is None)

print("[machine choice]")
check("BUILD standard", shadow.machine_for("BUILD", "standard") == "build-standard")
check("BUILD fast path", shadow.machine_for("BUILD", "fast_path") == "build-fast")
check("legacy BUILD with no build_mode is standard", shadow.machine_for("BUILD", None) == "build-standard")
check("REVIEW", shadow.machine_for("REVIEW", None) == "review")
check("an unmodeled route has no machine", shadow.machine_for("ORIENT", None) is None)

print("[a standard BUILD that follows the machine]")
rows = run([("component-builder", "PASS"), ("code-reviewer", "APPROVE"), ("code-reviewer", "APPROVE"),
            ("silent-failure-hunter", "CLEAN"), ("integration-verifier", "PASS"), ("doc-syncer", "COMPLETE")])
check("every step agrees", [r["agree"] for r in rows] == [None, True, True, True, True, True], rows)
check("the parallel step advances only when all returned (two reviewer axes and the hunter)",
      rows[1]["state"] == "review-and-hunt" and [r["next"] for r in rows[1:4]] == [None, None, "build-verify"], rows[1:4])
check("rows name the machine", {r["machine"] for r in rows} == {"build-standard"}, rows)

print("[disagreements]")
rows = run([("component-builder", "PASS"), ("integration-verifier", "PASS")])
check("skipping review in a standard BUILD disagrees", rows[1]["agree"] is False and "code-reviewer" in rows[1]["expected"], rows[1])
rows = run([("component-builder", "PASS"), ("integration-verifier", "PASS")], build_mode="fast_path")
check("the same steps agree on the fast path", rows[1]["agree"] is True, rows[1])
rows = run([("component-builder", "PASS"), ("code-reviewer", "CHANGES_REQUESTED"), ("code-reviewer", "APPROVE"),
            ("silent-failure-hunter", "CLEAN"), ("component-builder", "PASS")])
check("findings route to remediation, and the builder is expected", rows[3]["next"] == "remfix" and rows[4]["agree"] is True, rows)

print("[unmodeled input never raises]")
rows = run([("component-builder", "PASS"), ("code-reviewer", "SOMETHING_ELSE")])
check("an unknown verdict is logged as unmodeled", rows[1]["agree"] is True and rows[1]["note"].startswith("unmodeled"), rows[1])
rows = run([("planner", "PLAN_CREATED")], workflow_type="ORIENT")
check("an unmodeled route is logged as unmodeled", rows[0]["agree"] is None and rows[0]["machine"] is None, rows[0])
rows = run([("research-agent", "DONE")])
check("an agent no state names is unmodeled", rows[0]["note"].startswith("unmodeled"), rows[0])

print("[QA: probe and standard machines (ADR-0086 amendment)]")
check("QA probe", shadow.machine_for("QA", "probe") == "qa-probe")
check("QA standard", shadow.machine_for("QA", "standard") == "qa-standard")
check("QA with no qa_scope is standard (the route's default)", shadow.machine_for("QA", None) == "qa-standard")
check("the QA mode comes from qa.qa_scope", shadow.mode_of({"workflow_type": "QA", "qa": {"qa_scope": "probe"}}) == "probe")
check("the BUILD mode comes from build_mode", shadow.mode_of({"workflow_type": "BUILD", "build_mode": "fast_path"}) == "fast_path")
PROBE = [("qa-researcher", "PASS"), ("qa-researcher", "PASS"), ("planner", "PLAN_CREATED"),
         ("qa-harness-builder", "PASS"), ("qa-harness-builder", "PASS"), ("qa-executor", "FAIL")]
rows = run(PROBE, workflow_type="QA", build_mode="probe")
check("a probe QA run that follows the machine agrees at every judged step",
      [r["agree"] for r in rows] == [None, True, True, True, True, True], rows)
check("the research fan-out stays in qa-research and the planner lands in qa-plan",
      [r["state"] for r in rows] == ["qa-research", "qa-research", "qa-plan", "qa-preflight", "qa-build", "qa-execute"], rows)
check("agent verdicts map to the machine's QA events (PASS->DONE/READY/BUILT, PLAN_CREATED->DONE)",
      [r["next"] for r in rows] == ["qa-plan", "qa-plan", "qa-test-plan-approval", "qa-build", "qa-execute", "memory-finalize"]
      and all(r["note"] is None for r in rows), rows)
rows = run([("qa-researcher", "PASS"), ("planner", "PLAN_CREATED"), ("qa-harness-builder", "BLOCKED"),
            ("qa-harness-builder", "PASS"), ("qa-harness-builder", "PASS")], workflow_type="QA", build_mode="probe")
check("a blocked preflight re-dispatches the harness builder after the gate",
      [r["agree"] for r in rows] == [None, True, True, True, True] and rows[2]["next"] == "qa-preflight-prerequisites", rows)
rows = run(PROBE, workflow_type="QA", build_mode="standard")
check("skipping plan review in a standard QA disagrees", rows[3]["agree"] is False and "plan-gap-reviewer" in rows[3]["expected"], rows[3])
rows = run([("qa-researcher", "PASS"), ("planner", "PLAN_CREATED"), ("plan-gap-reviewer", "PASS"),
            ("qa-harness-builder", "PASS"), ("qa-harness-builder", "PASS"), ("code-reviewer", "APPROVE"),
            ("code-reviewer", "APPROVE"), ("silent-failure-hunter", "CLEAN"), ("qa-executor", "PASS")],
           workflow_type="QA", build_mode="standard")
check("a standard QA run waits for both review axes and the hunter, then expects the executor",
      [r["agree"] for r in rows] == [None] + [True] * 8 and [r["next"] for r in rows[5:8]] == [None, None, "qa-execute"], rows)
rows = run([("qa-researcher", "FAIL")], workflow_type="QA", build_mode="probe")
check("a QA verdict no state handles stays unmodeled", rows[0]["note"].startswith("unmodeled"), rows[0])

print("[rejudge: rows logged before their route had a machine]")
rj = Path(tempfile.mkdtemp()) / "hook.log"
old = [{"ts": f"2026-12-05T10:0{i}:00+00:00", "event": "machine_shadow", "workflow": "wf-qa", "machine": None, "agree": None,
        "note": "unmodeled route 'QA'", "agent": a, "verdict": v} for i, (a, v) in enumerate(PROBE)]
old.append({"ts": "2026-12-05T11:00:00+00:00", "event": "machine_shadow", "workflow": "wf-orient", "machine": None,
            "agree": None, "note": "unmodeled route 'ORIENT'", "agent": "planner", "verdict": "DONE"})
rj.write_text("".join(json.dumps(r) + "\n" for r in old), encoding="utf-8")
dry = shadow.rejudge(rj, MACHINES, POLICY)
check("rejudge is a dry run by default", dry["written_rows"] == 0 and rj.read_text().count("\n") == len(old), dry)
check("rejudge replays the QA workflow and skips a route that still has no machine",
      dry["rejudged_workflows"] == 1 and dry["still_unmodeled_workflows"] == 1 and dry["dry_run"]["agree_rows"] == 5
      and dry["dry_run"]["disagree_rows"] == 0, dry)
check("a QA workflow with no standard-only agent is replayed as probe", dry["modes"] == {"wf-qa": "probe"}, dry)
w = shadow.rejudge(rj, MACHINES, POLICY, write=True)
rep = shadow.report(rj, 1)
check("written rejudged rows are tagged backfill and count", w["written_rows"] == 6 and rep["clean_workflows"] == 1
      and rep["backfilled_rows"] == 6, (w, rep))
check("rejudge never writes a workflow twice", shadow.rejudge(rj, MACHINES, POLICY, write=True)["written_rows"] == 0)
out = subprocess.run([sys.executable, str(PLUGIN / "scripts/craftflow_machine.py"), "rejudge", "--log", str(rj)],
                     capture_output=True, text=True)
check("craftflow_machine.py rejudge prints one JSON line", out.returncode == 0 and "rejudged_workflows" in json.loads(out.stdout), out)

print("[report]")
log = Path(tempfile.mkdtemp(prefix="shadow-")) / "craftflow-hook-events.log"
lines = []
for i in range(3):
    for r in run([("component-builder", "PASS"), ("code-reviewer", "APPROVE"), ("code-reviewer", "APPROVE"),
                  ("silent-failure-hunter", "CLEAN")]):
        lines.append({"event": "machine_shadow", "workflow": f"wf-{i}", **r})
for r in run([("component-builder", "PASS"), ("integration-verifier", "PASS")]):
    lines.append({"event": "machine_shadow", "workflow": "wf-bad", **r})
lines.append({"event": "subagent_stop", "workflow": "wf-0"})
log.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
rep = shadow.report(log, need=3)
check("counts workflows with zero disagreements", rep["clean_workflows"] == 3, rep)
check("lists disagreements", rep["disagreements"] == 1 and rep["disagreeing_workflows"] == ["wf-bad"], rep)
check("one disagreement is within the tolerance", rep["exit_criterion_met"] is True
      and rep["allowed_disagreements"] == 1, rep)
many = [x for x in lines] + [{"event": "machine_shadow", "workflow": "wf-bad", "agree": False}]
check("a second disagreement is over the tolerance",
      shadow.report_rows(many, need=3)["exit_criterion_met"] is False, shadow.report_rows(many, need=3))
check("the tolerance grows with the judged rows at 0.5%",
      (shadow.allowed_disagreements(0), shadow.allowed_disagreements(400), shadow.allowed_disagreements(1000))
      == (1, 2, 5))
check("too few clean workflows still fails whatever the rate",
      shadow.report_rows(lines, need=9)["exit_criterion_met"] is False)
check("the criterion holds when the disagreeing workflow is absent", shadow.report_rows(
    [x for x in lines if x.get("workflow") != "wf-bad"], need=3)["exit_criterion_met"] is True)
print("[report: divergence measures, report only]")
timed = [
    {"event": "machine_shadow", "workflow": "a", "agree": True, "ts": "2026-11-20T10:00:00Z"},
    {"event": "machine_shadow", "workflow": "a", "agree": True, "ts": "2026-11-20T11:00:00Z"},
    {"event": "machine_shadow", "workflow": "b", "agree": False, "ts": "2026-11-22T09:00:00Z"},
    {"event": "machine_shadow", "workflow": "b", "agree": None, "ts": "2026-11-22T09:05:00Z"},
    {"event": "machine_shadow", "workflow": "c", "agree": True},
]
m = shadow.report_rows(timed, need=1)
check("counts agree, disagree and unmodeled rows", (m["agree_rows"], m["disagree_rows"], m["unmodeled_rows"]) == (3, 1, 1), m)
check("divergence rate is disagreements over judged rows", m["divergence_rate"] == 0.25, m)
check("first and last row dates come from ts", (m["first_row"], m["last_row"]) == ("2026-11-20", "2026-11-22"), m)
check("days with rows are counted", m["active_days"] == 2, m)
check("the measures are reported beside the criterion, not folded into it",
      m["exit_criterion_met"] is True and m["max_divergence_rate"] == 0.005 and m["divergence_rate"] == 0.25, m)
empty = shadow.report_rows([], need=20)
check("an empty log has no rate and no dates", (empty["divergence_rate"], empty["first_row"], empty["last_row"],
                                                 empty["active_days"]) == (None, None, None, 0), empty)

proc = subprocess.run([sys.executable, str(PLUGIN / "scripts/craftflow_machine.py"), "shadow-report", "--log", str(log),
                       "--need", "3"], capture_output=True, text=True)
check("cli shadow-report prints the report and exits 0", proc.returncode == 0 and json.loads(proc.stdout)["clean_workflows"] == 3,
      proc.stdout + proc.stderr)

print("[backfill check: replay older logs, and count them when written]")
bf = Path(tempfile.mkdtemp(prefix="shadow-backfill-"))
(bf / "workflows").mkdir()
(bf / "workflows/w1.json").write_text(json.dumps(
    {"workflow_uuid": "w1", "workflow_type": "BUILD", "build_mode": "standard", "session_id": "s1"}), encoding="utf-8")
(bf / "workflows/w2a.json").write_text(json.dumps({"workflow_uuid": "w2a", "workflow_type": "BUILD", "session_id": "s2"}))
(bf / "workflows/w2b.json").write_text(json.dumps({"workflow_uuid": "w2b", "workflow_type": "BUILD", "session_id": "s2"}))


def _transcript(name, text):
    path = bf / f"{name}.jsonl"
    path.write_text(json.dumps({"type": "assistant", "message": {
        "id": name, "role": "assistant", "model": "claude-sonnet", "usage": {"input_tokens": 1, "output_tokens": 1},
        "content": [{"type": "text", "text": text}]}}) + "\n", encoding="utf-8")
    return str(path)


old = []
for i, (agent, text) in enumerate((("component-builder", "STATUS: PASS"), ("integration-verifier", "STATUS: PASS"))):
    aid = f"a{i}"
    old.append({"event": "subagent_stop", "agent_id": aid, "agent_transcript_path": _transcript(aid, text),
                "ts": f"2026-11-0{i + 1}T10:00:00Z"})
    old.append({"event": "agent_usage", "agent_type": "craftflow:" + agent, "agent_id": aid, "session_id": "s1",
                "ts": f"2026-11-0{i + 1}T10:00:00Z"})
old.append({"event": "subagent_stop", "agent_id": "gone", "agent_transcript_path": str(bf / "missing.jsonl")})
old.append({"event": "agent_usage", "agent_type": "craftflow:code-reviewer", "agent_id": "gone", "session_id": "s3"})
(bf / "workflows/w3.json").write_text(json.dumps({"workflow_uuid": "w3", "workflow_type": "BUILD", "session_id": "s3"}))
old.append({"event": "agent_usage", "agent_type": "craftflow:planner", "agent_id": "x", "session_id": "s2"})
old.append({"event": "agent_usage", "agent_type": "craftflow:planner", "agent_id": "y", "session_id": "nope"})
old.append({"event": "agent_usage", "agent_type": "Explore", "agent_id": "z", "session_id": "s1"})
bf_log = bf / "craftflow-hook-events.log"
bf_log.write_text("\n".join(json.dumps(x) for x in old) + "\n", encoding="utf-8")
before = bf_log.read_bytes()
b = shadow.backfill_check(bf_log, bf / "workflows", MACHINES, POLICY)
check("counts craftflow agent returns only", b["craftflow_returns"] == 5, b)
check("a return joins a workflow by session id", b["with_workflow"] == 3, b)
check("a session with two workflows is ambiguous, not guessed", b["ambiguous_session"] == 1, b)
check("a verdict needs the transcript still on disk", b["with_verdict"] == 2, b)
check("only workflows with every return recovered are replayable",
      (b["replayable_workflows"], b["incomplete_workflows"]) == (1, 1), b)
check("dry-run rows are judged with the live machine", b["dry_run"]["disagree_rows"] == 1, b)
check("backfilled rows count toward Stage B", b["counts_toward_stage_b"] is True, b)
check("without --write the backfill check never writes the log",
      b["written_rows"] == 0 and bf_log.read_bytes() == before)
w = shadow.backfill_check(bf_log, bf / "workflows", MACHINES, POLICY, write=True)
check("with write=True the recovered rows are appended", w["written_rows"] == 2
      and bf_log.read_bytes() != before, w)
appended = [json.loads(ln) for ln in bf_log.read_text(encoding="utf-8").splitlines()[-2:]]
check("appended rows are tagged as backfilled and counted as such",
      all(r["source"] == "backfill" for r in appended)
      and shadow.report(bf_log, need=1)["backfilled_rows"] == 2, appended)
again = shadow.backfill_check(bf_log, bf / "workflows", MACHINES, POLICY, write=True)
check("a workflow already in the log is never appended twice",
      again["written_rows"] == 0 and again["already_logged_workflows"] == 1, again)
proc = subprocess.run([sys.executable, str(PLUGIN / "scripts/craftflow_machine.py"), "backfill-check", "--log", str(bf_log),
                       "--workflows", str(bf / "workflows")], capture_output=True, text=True)
check("cli backfill-check prints the report and exits 0",
      proc.returncode == 0 and json.loads(proc.stdout)["craftflow_returns"] == 5, proc.stdout + proc.stderr)

print("[hook wiring]")
root = Path(tempfile.mkdtemp(prefix="shadow-hook-"))
(root / ".craftflow/state/workflows").mkdir(parents=True)
(root / ".craftflow/state/workflows/wf-1.json").write_text(json.dumps(
    {"workflow_uuid": "wf-1", "workflow_type": "BUILD", "build_mode": "standard"}), encoding="utf-8")
env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
for agent, msg in (("craftflow:component-builder", "### Router Contract\n```yaml\nverdict:\n  STATUS: PASS\n```"),
                   ("craftflow:integration-verifier", 'CONTRACT {"s":"PASS","b":false,"cr":0}\n## Verification: PASS')):
    subprocess.run([sys.executable, str(PLUGIN / "scripts/craftflow_subagent_stop_audit.py")], cwd=root, env=env, text=True,
                   input=json.dumps({"hook_event_name": "SubagentStop", "agent_type": agent, "last_assistant_message": msg}),
                   capture_output=True)
events = [json.loads(x) for x in (root / ".craftflow/state/craftflow-hook-events.log").read_text().splitlines() if x.strip()]
rows = [e for e in events if e.get("event") == "machine_shadow"]
check("the audit hook logs one machine_shadow row per agent", len(rows) == 2, events)
check("the hook row flags the skipped review", rows[-1:] and rows[-1]["agree"] is False and rows[-1]["workflow"] == "wf-1", rows)
mode = json.loads((PLUGIN / "config/hook-mode.json").read_text(encoding="utf-8"))
check("hook-mode.json has machineShadow: audit", mode.get("machineShadow") == "audit", mode)

print(f"\n{'PASS' if not FAILS else 'FAIL'}: {len(FAILS)} failed")
sys.exit(1 if FAILS else 0)
