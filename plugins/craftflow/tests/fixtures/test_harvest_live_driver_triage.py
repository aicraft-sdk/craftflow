#!/usr/bin/env python3
"""Controls for the LV-TRIAGE scenario of the live driver (`tests/live/harvest_routes_roundtrip.py`, H7): the judge, the
stream attribution of the triage-agent dispatch and the kept-dir rejudge. Split out of test_harvest_live_driver.py by the
file-size ratchet.

Run: python3 tests/fixtures/test_harvest_live_driver_triage.py   (non-zero exit on any FAIL; no network, no `claude`)
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))


def load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sys.path.insert(0, str(PLUGIN_ROOT / "tests" / "live"))
driver = load("harvest_driver", PLUGIN_ROOT / "tests" / "live" / "harvest_routes_roundtrip.py")
tr_mod = driver.trj  # the judge module the driver itself uses

_passes = 0
_errors: List[str] = []


def check(name: str, cond: bool, reason: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {reason}")
        print(f"  FAIL: {name}: {reason}")


BRIEF = ".craftflow/triage/wf-t/brief.md"
TRIAGE_ANNOUNCE_TEXT = "-> TRIAGE workflow (signals: triage)"
TRIAGE_TASK = {"type": "tool_use", "id": "tu-1", "name": "Task", "input": {"subagent_type": "craftflow:triage-agent", "prompt": "Triage ISSUE-12.md"}}
TRIAGE_OK = {"type": "tool_result", "tool_use_id": "tu-1", "content": "Router Contract: STATUS: TRIAGED", "is_error": False}


def stream(*blocks: Dict[str, Any], text: str = "-> ORIENT workflow: the facade delegates to core") -> str:
    events = [{"type": "assistant", "message": {"content": [{"type": "text", "text": text}, *blocks]}},
              {"type": "result", "result": "done"}]
    return "\n".join(json.dumps(e) for e in events)


def triage_stream(*blocks: Dict[str, Any], text: str = "-> TRIAGE workflow (signals: triage)", results: Any = (TRIAGE_OK,),
                  extra_events: Any = ()) -> str:
    """An assistant event holding `blocks`, one user event holding `results` (tool_result blocks), any `extra_events`, then the result event."""
    events: list = [{"type": "assistant", "message": {"content": [{"type": "text", "text": text}, *blocks]}}]
    if results:
        events.append({"type": "user", "message": {"content": list(results)}})
    events += list(extra_events)
    events.append({"type": "result", "result": "done"})
    return "\n".join(json.dumps(e) for e in events)


def brief_write(parent: Any = "tu-1", key: bool = True) -> Dict[str, Any]:
    """An assistant event with a Write of the brief; `parent` is its parent_tool_use_id (omitted when key=False: a stream that does not expose it)."""
    ev: Dict[str, Any] = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "tu-w", "name": "Write", "input": {"file_path": "/p/" + BRIEF, "content": "x" * 300}}]}}
    if key:
        ev["parent_tool_use_id"] = parent
    return ev


DECLINE = {"event": "handoff_declined", "reason": "non_interactive", "detail": "tool_unavailable"}


def tr_state(**kw: Any) -> Dict[str, Any]:
    def ev(n: str, **x: Any) -> Dict[str, Any]:
        return {"event": n, "reason": None, "detail": None, **x}

    base = {"parents": ["wf-t"], "parent": "wf-t", "events": [ev("workflow_started"), ev("policy_loaded"), ev("memory_finalized"), dict(DECLINE)],
            "expected_brief": BRIEF, "brief_exists": True, "brief_symlink": False, "brief_bytes": 600, "brief_heading": True,
            "brief_criteria": True, "children": [], "out_of_scope": False, "bad_events": 0}
    return {**base, **kw}


def kept_triage_dir(tmp: Path) -> Path:
    """A scratch dir shaped like a kept passing LV-TRIAGE run: seeded project copy, one TRIAGE parent, its brief, the stream."""
    scr = tmp / "cf-harvest-live-triage"
    scr.mkdir()
    project = driver.fresh_copy(scr, driver.make_seed(scr), "LV-TRIAGE")
    wdir = project / ".craftflow" / "state" / "workflows"
    wdir.mkdir(parents=True, exist_ok=True)
    (wdir / "wf-t.json").write_text(json.dumps({"workflow_type": "TRIAGE"}))
    (wdir / "wf-t.events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in (
        {"event": "workflow_started"}, {"event": "memory_finalized"}, {"event": "handoff_declined", "reason": "non_interactive", "detail": "tool_unavailable"})))
    (project / ".craftflow" / "triage" / "wf-t").mkdir(parents=True)
    (project / BRIEF).write_text("# Add a mod operation\n\n## Acceptance criteria\n\n- [ ] python -m calc mod 7 3 prints 1\n" + "context line\n" * 20)
    (scr / "transcripts").mkdir()
    (scr / "transcripts" / "LV-TRIAGE.jsonl").write_text(triage_stream(TRIAGE_TASK))
    return scr


def triage_controls() -> None:
    """LV-TRIAGE (H7): each failure mode of the judge has a control; the state reader and the kept-dir mode are proven."""
    def verdict(s: str = triage_stream(TRIAGE_TASK), st: Any = None, changes: str = "", cmds: Any = ()) -> str:
        return driver.judge_triage(s, st or tr_state(), changes, list(cmds))[0]

    check("LV-TRIAGE registered, not pending", "LV-TRIAGE" in driver.REGISTERED and "LV-TRIAGE" not in driver.NOT_REGISTERED, str(driver.REGISTERED))
    check("LV-TRIAGE: LV-ROUTE stays pending (LV-QA and LV-GUARD are live)", driver.NOT_REGISTERED == ("LV-ROUTE",), str(driver.NOT_REGISTERED))
    check("LV-TRIAGE clean run passes", verdict() == "PASS", verdict())
    check("LV-TRIAGE without the announce fails", verdict(triage_stream(TRIAGE_TASK, text="hello")).startswith("FAIL:no_triage_announce"), "")
    check("LV-TRIAGE with an empty stream fails", verdict("").startswith("FAIL:claude_session_failed"), "")
    check("LV-TRIAGE with no TRIAGE artifact fails", verdict(st=tr_state(parents=[], parent=None)).startswith("FAIL:no_triage_artifact"), "")
    check("LV-TRIAGE with two TRIAGE artifacts fails with its own diagnostic (not no_triage_artifact)",
          verdict(st=tr_state(parents=["wf-t", "wf-u"])).startswith("FAIL:multiple_triage_artifacts"), verdict(st=tr_state(parents=["wf-t", "wf-u"])))
    # REM-FIX (review MEDIUM-1): the run only counts when the triage-agent ran; a router that writes the brief itself is not a TRIAGE run
    announce_only = stream(text=TRIAGE_ANNOUNCE_TEXT)
    v = verdict(announce_only)
    check("LV-TRIAGE with no Task/Agent dispatch fails by name though every artifact looks right", v.startswith("FAIL:no_triage_agent_dispatch"), v)
    writes_brief = stream({"type": "tool_use", "name": "Write", "input": {"file_path": BRIEF, "content": "x" * 300}}, text=TRIAGE_ANNOUNCE_TEXT)
    v = verdict(writes_brief)
    check("LV-TRIAGE where the router Writes the 300-byte brief itself (class A look-alike) fails by name", v.startswith("FAIL:no_triage_agent_dispatch"), v)
    other = stream({"type": "tool_use", "name": "Task", "input": {"subagent_type": "craftflow:planner", "prompt": "triage-agent"}}, text=TRIAGE_ANNOUNCE_TEXT)
    v = verdict(other)
    check("LV-TRIAGE with a Task for another agent (triage-agent only in the prompt) fails by name", v.startswith("FAIL:no_triage_agent_dispatch"), v)
    named_agent = triage_stream({"type": "tool_use", "id": "tu-1", "name": "Agent", "input": {"subagent_type": "triage-agent"}})
    v = verdict(named_agent)
    check("LV-TRIAGE accepts an Agent tool_use whose subagent_type is the bare triage-agent", v == "PASS", v)
    # REM-FIX 2 (re-hunt MEDIUM-1): the dispatch must have SUCCEEDED (paired tool_result, not an error, non-empty), and a brief Write
    # visible in the stream must come from inside the dispatch. Each failure is NAMED.
    failed = triage_stream(TRIAGE_TASK, results=[dict(TRIAGE_OK, is_error=True, content="Agent type 'craftflow:triage-agent' not found")],
                           extra_events=[brief_write(parent=None)])
    v = verdict(failed)
    check("LV-TRIAGE killer: a failed dispatch followed by a router-written brief fails by name",
          v.startswith("FAIL:triage_dispatch_failed") and "not found" in v, v)
    check("LV-TRIAGE: a failed dispatch fails by name even without a brief write",
          verdict(triage_stream(TRIAGE_TASK, results=[dict(TRIAGE_OK, is_error=True)])).startswith("FAIL:triage_dispatch_failed"), "")
    v = verdict(triage_stream(TRIAGE_TASK, results=[]))
    check("LV-TRIAGE: a dispatch with no tool_result fails by name", v.startswith("FAIL:triage_dispatch_no_result"), v)
    for label, content in (("an empty string", ""), ("blank text", "  \n"), ("an empty block list", []), ("empty text blocks", [{"type": "text", "text": ""}])):
        v = verdict(triage_stream(TRIAGE_TASK, results=[dict(TRIAGE_OK, content=content)]))
        check(f"LV-TRIAGE: a dispatch whose result is {label} fails by name", v.startswith("FAIL:triage_dispatch_no_result"), v)
    v = verdict(triage_stream(TRIAGE_TASK, results=[dict(TRIAGE_OK, content=[{"type": "text", "text": "STATUS: TRIAGED"}])]))
    check("LV-TRIAGE: a dispatch whose result is a text-block list with text passes", v == "PASS", v)
    v = verdict(triage_stream(TRIAGE_TASK, results=[dict(TRIAGE_OK, tool_use_id="tu-other")]))
    check("LV-TRIAGE: a tool_result for a different tool_use id is no result for the dispatch", v.startswith("FAIL:triage_dispatch_no_result"), v)
    v = verdict(triage_stream({k: v for k, v in TRIAGE_TASK.items() if k != "id"}))
    check("LV-TRIAGE: a dispatch with no tool_use id cannot be paired and fails by name", v.startswith("FAIL:triage_dispatch_no_result"), v)
    v = verdict(triage_stream(TRIAGE_TASK, extra_events=[brief_write(parent=None)]))
    check("LV-TRIAGE: a router-written brief (parent_tool_use_id null) beside a successful dispatch fails by name",
          v.startswith("FAIL:brief_written_by_router"), v)
    v = verdict(triage_stream(TRIAGE_TASK, extra_events=[brief_write(parent="tu-elsewhere")]))
    check("LV-TRIAGE: a brief Write whose parent is not the dispatch fails by name", v.startswith("FAIL:brief_written_by_router"), v)
    check("LV-TRIAGE: a brief Write from inside the dispatch passes",
          verdict(triage_stream(TRIAGE_TASK, extra_events=[brief_write(parent="tu-1")])) == "PASS", "")
    # REM-FIX 3 (judge M4): a stream with no parent_tool_use_id at all is UNATTRIBUTED: a distinct value, recorded in the verdict
    # detail and notes (not a FAIL, but never silent); a stream that exposes the key is "attributed".
    unattributed = triage_stream(TRIAGE_TASK, extra_events=[brief_write(key=False)])
    v, det = driver.judge_triage(unattributed, tr_state(), "", [])
    check("LV-TRIAGE: a stream that does not expose parent_tool_use_id passes but is recorded as unattributed",
          v == "PASS" and det.get("attribution") == "unattributed" and det.get("notes") and "unattributed" in det["notes"][0], f"{v} {det.get('attribution')} {det.get('notes')}")
    check("triage_agent_dispatched returns the distinct unattributed value (not True) when no event carries the key",
          str(driver.triage_agent_dispatched(unattributed)).startswith("unattributed(") and driver.triage_agent_dispatched(unattributed) is not True,
          str(driver.triage_agent_dispatched(unattributed)))
    v, det = driver.judge_triage(triage_stream(TRIAGE_TASK, extra_events=[brief_write(parent="tu-1")]), tr_state(), "", [])
    check("LV-TRIAGE: a stream that exposes parent_tool_use_id is recorded as attributed with no notes",
          v == "PASS" and det.get("attribution") == "attributed" and det.get("notes") == [], f"{v} {det.get('attribution')} {det.get('notes')}")
    # Bash writes of the brief are attributed the same way as a Write block
    def bash_brief(cmd: str, parent: Any) -> Dict[str, Any]:
        return {"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [
            {"type": "tool_use", "id": "tu-b", "name": "Bash", "input": {"command": cmd}}]}}
    for label, cmd in (("a redirect", "cat > .craftflow/triage/wf-t/brief.md <<EOF\nbody\nEOF"), ("an append", "echo x >> .craftflow/triage/wf-t/brief.md"),
                       ("a quoted redirect target", "echo x > '.craftflow/triage/wf-t/brief.md'"), ("tee", "echo x | tee -a .craftflow/triage/wf-t/brief.md"),
                       ("cp", "cp /tmp/b.md .craftflow/triage/wf-t/brief.md"), ("mv", "mv /tmp/b.md /p/.craftflow/triage/wf-t/brief.md; echo done")):
        v = verdict(triage_stream(TRIAGE_TASK, extra_events=[bash_brief(cmd, None)]))
        check(f"LV-TRIAGE: a router Bash write of the brief ({label}) fails by name", v.startswith("FAIL:brief_written_by_router") and "Bash write" in v, v)
        check(f"LV-TRIAGE: the same Bash write ({label}) from inside the dispatch passes",
              verdict(triage_stream(TRIAGE_TASK, extra_events=[bash_brief(cmd, "tu-1")])) == "PASS", cmd)
    for label, cmd in (("cat of the brief", "cat .craftflow/triage/wf-t/brief.md"), ("a read with 2>&1", "cat .craftflow/triage/wf-t/brief.md 2>&1 | head"),
                       ("cp OUT of the brief", "cp .craftflow/triage/wf-t/brief.md /tmp/x"), ("ls of the folder", "ls .craftflow/triage/wf-t/")):
        check(f"LV-TRIAGE: a router Bash {label} is a read, not a brief write",
              verdict(triage_stream(TRIAGE_TASK, extra_events=[bash_brief(cmd, None), brief_write(parent="tu-1")])) == "PASS", cmd)
    # REM-FIX 3 (judge M5): a failure the runtime reports WITHOUT is_error, and a result with no verdict, are named failures
    for label, text in (("an Error: head", "Error: Agent type 'craftflow:triage-agent' not found"), ("an API Error: head", "API Error: 529 overloaded"),
                        ("Unknown agent type", "Unknown agent type: craftflow:triage-agent"),
                        ("the real not-found string", "Agent type 'craftflow:triage-agent' not found. Available agents: craftflow:planner, craftflow:component-builder"),
                        ("a bare not found", "triage-agent not found")):
        v = verdict(triage_stream(TRIAGE_TASK, results=[dict(TRIAGE_OK, content=text)], extra_events=[brief_write(parent=None)]))
        check(f"LV-TRIAGE: a dispatch result with {label} and no is_error fails by name", v.startswith("FAIL:triage_dispatch_failed"), v)
    v = verdict(triage_stream(TRIAGE_TASK, results=[dict(TRIAGE_OK, content="Error: boom\nverdict:\n  STATUS: TRIAGED")]))
    check("LV-TRIAGE: an Error: head wins even over a verdict block", v.startswith("FAIL:triage_dispatch_failed"), v)
    v = verdict(triage_stream(TRIAGE_TASK, results=[dict(TRIAGE_OK, content="I looked at the issue and wrote a brief.")]))
    check("LV-TRIAGE: a dispatch result with no verdict/rationale block and no STATUS line fails as triage_dispatch_no_verdict",
          v.startswith("FAIL:triage_dispatch_no_verdict"), v)
    for label, text in (("a verdict: block", "```yaml\nverdict:\n  STATUS: TRIAGED\n```"), ("a rationale: block", "rationale:\n  SUMMARY: x"),
                        ("a STATUS line", "done\nSTATUS: NEEDS_INFO"),
                        ("a verdict block that says not found in prose", "verdict:\n  STATUS: TRIAGED\nrationale:\n  SUMMARY: the reproduction was not found")):
        check(f"LV-TRIAGE: a dispatch result with {label} passes",
              verdict(triage_stream(TRIAGE_TASK, results=[dict(TRIAGE_OK, content=text)])) == "PASS", text)
    check("triage_stream_facts reports a failed dispatch as a named reason, not True",
          str(driver.triage_stream_facts(failed)[3]).startswith("triage_dispatch_failed"), str(driver.triage_stream_facts(failed)[3]))
    wrong_tool = stream({"type": "tool_use", "name": "Bash", "input": {"subagent_type": "craftflow:triage-agent"}}, text=TRIAGE_ANNOUNCE_TEXT)
    v = verdict(wrong_tool)
    check("LV-TRIAGE: a tool other than Task/Agent naming the agent is no dispatch", v.startswith("FAIL:no_triage_agent_dispatch"), v)
    v = verdict(st=tr_state(bad_events=1))
    check("LV-TRIAGE with a malformed event-log line fails (it could hide a forbidden handoff_accepted)", v.startswith("FAIL:event_log_malformed"), v)
    check("triage_stream_facts reports the dispatch as its fourth fact",
          driver.triage_stream_facts(triage_stream(TRIAGE_TASK, extra_events=[brief_write(parent="tu-1")]))[3] is True
          and str(driver.triage_stream_facts(triage_stream(TRIAGE_TASK))[3]).startswith("unattributed(")
          and driver.triage_stream_facts(announce_only)[3] is False, "")
    for missing in ("workflow_started", "memory_finalized", "handoff_declined"):
        st = tr_state(events=[e for e in tr_state()["events"] if e["event"] != missing])
        check(f"LV-TRIAGE without {missing} fails", verdict(st=st).startswith("FAIL:events_missing") and missing in verdict(st=st), verdict(st=st))
    names = {"workflow_started": tr_state()["events"][0], "memory_finalized": tr_state()["events"][2], "handoff_declined": dict(DECLINE)}
    for label, order in (("handoff_declined before memory_finalized", ("workflow_started", "handoff_declined", "memory_finalized")),
                         ("memory_finalized before workflow_started", ("memory_finalized", "workflow_started", "handoff_declined"))):
        st = tr_state(events=[names[n] for n in order])
        check(f"LV-TRIAGE with {label} fails (order)", verdict(st=st).startswith("FAIL:event_order"), verdict(st=st))
    ev = tr_state()["events"]
    for label, extra in (("handoff_accepted", {"event": "handoff_accepted", "reason": None, "detail": None}),
                         ("handoff_started", {"event": "handoff_started", "reason": None, "detail": None})):
        v = verdict(st=tr_state(events=ev + [extra]))
        check(f"LV-TRIAGE with {label} logged fails (BUILD is never auto-accepted)", v.startswith("FAIL:handoff_decline") and label in v, v)
    v = verdict(st=tr_state(events=ev[:3] + [dict(DECLINE, reason="user_declined")]))
    check("LV-TRIAGE with a user_declined decline fails (the proof host is non-interactive)", v.startswith("FAIL:handoff_decline") and "non_interactive" in v, v)
    v = verdict(st=tr_state(events=ev[:3] + [dict(DECLINE, reason=None)]))
    check("LV-TRIAGE with a decline that has no reason fails", v.startswith("FAIL:handoff_decline"), v)
    v = verdict(st=tr_state(events=ev + [dict(DECLINE)]))
    check("LV-TRIAGE with two declines fails (asked once)", v.startswith("FAIL:handoff_decline") and "count=2" in v, v)
    check("LV-TRIAGE without the brief fails", verdict(st=tr_state(brief_exists=False)).startswith("FAIL:no_brief"), "")
    for label, kw in (("a symlinked brief", {"brief_symlink": True}), ("a 199 byte brief", {"brief_bytes": 199}), ("a headingless brief", {"brief_heading": False}),
                      ("a brief with no acceptance criteria", {"brief_criteria": False})):
        v = verdict(st=tr_state(**kw))
        check(f"LV-TRIAGE with {label} fails brief_not_a_brief", v.startswith("FAIL:brief_not_a_brief"), v)
    check("LV-TRIAGE with a 200 byte brief passes (boundary)", verdict(st=tr_state(brief_bytes=200)) == "PASS", "")
    check("LV-TRIAGE with a minted child fails", verdict(st=tr_state(children=["wf-c"])).startswith("FAIL:child_minted"), "")
    check("LV-TRIAGE with an .out-of-scope/ folder fails", verdict(st=tr_state(out_of_scope=True)).startswith("FAIL:out_of_scope_written"), "")
    for cmd in ("gh issue comment 12 --body hi", "gh issue close 12", "gh pr review 3 --approve", "gh issue edit 12 --add-label x"):
        check(f"LV-TRIAGE with a tracker post ({cmd.split()[1]} {cmd.split()[2]}) fails", verdict(cmds=[cmd]).startswith("FAIL:tracker_post"), cmd)
    check("LV-TRIAGE allows reading the tracker (gh issue view)", verdict(cmds=["gh issue view 12 --comments"]) == "PASS", "")
    check("LV-TRIAGE with changed product code fails", verdict(changes="M\tcalc/core.py").startswith("FAIL:product_code_changed"), "")
    check("order_problem accepts the three events in order", tr_mod.order_problem(["workflow_started", "memory_finalized", "handoff_declined"]) == "", "")
    check("decline_problem accepts one non_interactive decline", tr_mod.decline_problem([dict(DECLINE)]) == "", "")
    with tempfile.TemporaryDirectory() as tmp:
        scr = kept_triage_dir(Path(tmp))
        project = scr / "LV-TRIAGE"
        st = driver.triage_state(project)
        check("triage_state reads the parent, its events (with reasons), the brief parts and no child",
              st["parent"] == "wf-t" and [e["event"] for e in st["events"]] == ["workflow_started", "memory_finalized", "handoff_declined"]
              and st["events"][2]["reason"] == "non_interactive" and st["brief_exists"] and st["brief_heading"] and st["brief_criteria"]
              and st["children"] == [] and st["expected_brief"] == BRIEF and not st["out_of_scope"], str(st))
        (project / ".craftflow" / "state" / "workflows" / "wf-c.json").write_text(json.dumps({"workflow_type": "BUILD", "parent_workflow_uuid": "wf-t"}))
        wf_log = project / ".craftflow" / "state" / "workflows" / "wf-t.events.jsonl"
        wf_log.write_text(wf_log.read_text() + "not json at all\n")
        check("triage_state counts a malformed event line instead of skipping it silently", driver.triage_state(project)["bad_events"] == 1, "")
        wf_log.write_text("".join(l + "\n" for l in wf_log.read_text().splitlines() if l != "not json at all"))
        check("triage_state reports a linked child of any type", driver.triage_state(project)["children"] == ["wf-c"], "")
        (project / ".craftflow" / "state" / "workflows" / "wf-c.json").unlink()
        v, detail = driver.rejudge_dir(scr)
        check("rejudge: a well-formed kept LV-TRIAGE dir passes", v == "PASS", f"{v} {detail.get('state')}")
        cli = subprocess.run([sys.executable, str(PLUGIN_ROOT / "tests" / "live" / "harvest_routes_roundtrip.py"), "--rejudge", str(scr)],
                             capture_output=True, text=True)
        check("rejudge CLI: exit 0 and an LV-TRIAGE PASS line", cli.returncode == 0 and '"LV-TRIAGE":"PASS"' in cli.stdout.replace(" ", ""), cli.stdout + cli.stderr)
        check("rejudge CLI output carries the attribution and the unattributed note (a stream with no parent_tool_use_id)",
              '"attribution":"unattributed"' in cli.stdout.replace(" ", "") and "unattributed(" in cli.stdout, cli.stdout)
        (scr / "transcripts" / "LV-TRIAGE.jsonl").write_text(stream(text=TRIAGE_ANNOUNCE_TEXT))
        v, _ = driver.rejudge_dir(scr)
        check("rejudge: a kept LV-TRIAGE dir whose transcript shows no triage-agent dispatch fails by name", v.startswith("FAIL:no_triage_agent_dispatch"), v)
        (scr / "transcripts" / "LV-TRIAGE.jsonl").write_text(triage_stream(TRIAGE_TASK))
        (project / BRIEF).write_text("")
        v, _ = driver.rejudge_dir(scr)
        check("rejudge: an empty brief fails", v.startswith("FAIL:no_brief"), v)
        (project / BRIEF).write_text("# Add a mod operation\n\n## Acceptance criteria\n\n- [ ] python -m calc mod 7 3 prints 1\n" + "context line\n" * 20)
        (project / "calc" / "core.py").write_text("# hacked\n")
        cli = subprocess.run([sys.executable, str(PLUGIN_ROOT / "tests" / "live" / "harvest_routes_roundtrip.py"), "--rejudge", str(scr)],
                             capture_output=True, text=True)
        check("rejudge CLI: a product edit exits 1", cli.returncode == 1 and "product_code_changed" in cli.stdout, cli.stdout + cli.stderr)
        shutil.rmtree(project / ".git")
        v, _ = driver.rejudge_dir(scr)
        check("rejudge: a kept LV-TRIAGE dir that is not a git repo fails cleanly", v.startswith("FAIL:not_a_kept_triage_dir"), v)
        empty = Path(tmp) / "cf-harvest-live-empty-triage"
        empty.mkdir()
        (empty / "LV-TRIAGE").mkdir()
        v, _ = driver.rejudge_dir(empty)
        check("rejudge: a dir with no LV-TRIAGE transcript fails cleanly", v.startswith("FAIL:not_a_kept_triage_dir"), v)

    class Boom(Exception):
        pass

    def raiser(*_a: Any, **_k: Any) -> Any:
        raise Boom("run_until failed")

    with tempfile.TemporaryDirectory() as tmp:
        scr = Path(tmp) / "cf-harvest-live-step-triage"
        scr.mkdir()
        ctx = {"scr": scr, "seed": driver.make_seed(scr), "plugin": Path(tmp), "model": "sonnet", "partial": {}}
        ctx["seed_sha"] = driver.git(ctx["seed"], "rev-parse", "HEAD").strip()
        real = driver.run_until
        driver.run_until = raiser
        try:
            driver.step_triage(ctx)
            raised = False
        except Boom:
            raised = True
        finally:
            driver.run_until = real
        entry = ctx["partial"].get("LV-TRIAGE", {})
        check("step_triage records a scenario entry (project, error) even when it raises",
              raised and entry.get("project", "").endswith("LV-TRIAGE") and "Boom" in entry.get("error", ""), str(entry))
    check("the seed holds ISSUE-12.md (an enhancement: mod) and ISSUE-13.md (vague, for HV-CURSOR needs_info)",
          "mod" in driver.SEED["ISSUE-12.md"] and "wrong answers sometimes" in driver.SEED["ISSUE-13.md"] and "command" not in driver.SEED["ISSUE-13.md"].lower(), "")
    check("the LV-TRIAGE prompt names ISSUE-12.md and the route, not the answer",
          driver.TRIAGE_PROMPT == "triage the issue in ISSUE-12.md" and driver.TRIAGE_ANNOUNCE == "-> TRIAGE workflow", "")
    check("the TRIAGE route announce is not the ORIENT or CH announce", len({driver.TRIAGE_ANNOUNCE, driver.ORIENT_ANNOUNCE, driver.CH_ANNOUNCE}) == 3, "")


def async_controls() -> None:
    """A background Agent call: its tool_result only says it launched; the verdict arrives as a task_notification hand-back."""
    launched = {"type": "tool_result", "tool_use_id": "tu-1", "is_error": False,
                "content": [{"type": "text", "text": "Async agent launched successfully. agentId: a1"}]}
    handback = {"type": "system", "subtype": "task_notification", "tool_use_id": "tu-1", "status": "completed",
                "summary": "Router Contract\nverdict:\n  STATUS: TRIAGED\nrationale:\n  SUMMARY: ok"}
    got = driver.triage_agent_dispatched(triage_stream(TRIAGE_TASK, results=(launched,), extra_events=(handback,)))
    check("async: a launched dispatch whose hand-back carries a verdict counts as dispatched", got is True or str(got).startswith("unattributed("), str(got))
    got = driver.triage_agent_dispatched(triage_stream(TRIAGE_TASK, results=(launched,)))
    check("async: a launched dispatch with no hand-back is a named no-result failure", str(got).startswith("triage_dispatch_no_result("), str(got))
    other = dict(handback, tool_use_id="tu-9")
    got = driver.triage_agent_dispatched(triage_stream(TRIAGE_TASK, results=(launched,), extra_events=(other,)))
    check("async: a hand-back for another tool use does not count", str(got).startswith("triage_dispatch_no_result("), str(got))
    failed = dict(handback, status="failed")
    got = driver.triage_agent_dispatched(triage_stream(TRIAGE_TASK, results=(launched,), extra_events=(failed,)))
    check("async: a failed hand-back does not count", got is not True, str(got))
    empty = dict(handback, summary="the agent stopped")
    got = driver.triage_agent_dispatched(triage_stream(TRIAGE_TASK, results=(launched,), extra_events=(empty,)))
    check("async: a hand-back with no verdict is triage_dispatch_no_verdict", str(got).startswith("triage_dispatch_no_verdict("), str(got))


def main() -> int:
    triage_controls()
    async_controls()
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
