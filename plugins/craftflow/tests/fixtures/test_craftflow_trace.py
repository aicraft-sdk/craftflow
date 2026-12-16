#!/usr/bin/env python3
"""Tests for /craftflow:trace: scripts/craftflow_trace.py (switch + Stop/SessionEnd hook) and
scripts/craftflow_session_trace.py (Claude Code or Cursor transcript + subagent files -> decisions report).

Run: python3 tests/fixtures/test_craftflow_trace.py
"""
from __future__ import annotations

import importlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
st = importlib.import_module("craftflow_session_trace")
TRACE = SCRIPTS / "craftflow_trace.py"

_passes = 0
_errors: list = []


def check(name, cond, detail=""):
    global _passes
    if cond:
        _passes += 1
        print(f"ok   {name}")
    else:
        _errors.append(name)
        print(f"FAIL {name}: {detail}")


def line(**kw):
    return json.dumps(kw) + "\n"


def write_session(root: Path, sid="sess-1234abcd", thinking="I should read the code before changing it.") -> Path:
    """A session in the shape Claude Code 2.1.340 saves: main JSONL plus <sid>/subagents/agent-*.jsonl + meta."""
    proj = root / "projects"
    proj.mkdir(parents=True)
    t = proj / f"{sid}.jsonl"
    main = [
        line(type="queue-operation", operation="enqueue", sessionId=sid),
        line(type="user", isSidechain=False, timestamp="2026-12-16T10:00:00Z", uuid="u1",
             message={"role": "user", "content": "Add a --json flag to the export command"}),
        line(type="assistant", isSidechain=False, timestamp="2026-12-16T10:00:05Z", uuid="a1",
             message={"id": "m1", "model": "claude-opus-5-5", "content": [
                 {"type": "thinking", "thinking": thinking, "signature": "sig"},
                 {"type": "text", "text": "→ BUILD workflow (new flag, tests needed)"},
                 {"type": "tool_use", "id": "toolu_01read", "name": "Read", "input": {"file_path": "src/export.py"}}]}),
        line(type="user", isSidechain=False, timestamp="2026-12-16T10:00:06Z", uuid="u2",
             message={"content": [{"type": "tool_result", "tool_use_id": "toolu_01read", "content": "def export(): ..."}]}),
        "not json at all\n",
        line(type="assistant", isSidechain=False, timestamp="2026-12-16T10:00:10Z", uuid="a2",
             message={"id": "m2", "content": [
                 {"type": "text", "text": "The builder writes the flag test-first."},
                 {"type": "tool_use", "id": "toolu_01agentx", "name": "Agent",
                  "input": {"subagent_type": "craftflow:component-builder", "description": "build", "prompt": "Add --json",
                            "run_in_background": True}}]}),
        line(type="user", isSidechain=False, timestamp="2026-12-16T10:00:11Z", uuid="u3",
             toolUseResult={"isAsync": True, "status": "async_launched", "agentId": "abc"},
             message={"content": [{"type": "tool_result", "tool_use_id": "toolu_01agentx",
                                   "content": [{"type": "text", "text": "Agent started in the background."}]}]}),
        line(type="attachment", timestamp="2026-12-16T10:00:12Z", uuid="h1",
             attachment={"type": "hook_success", "hookName": "Stop", "hookEvent": "Stop", "stdout": "", "content": ""}),
    ]
    t.write_text("".join(main), encoding="utf-8")
    sub = proj / sid / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-abc.meta.json").write_text(json.dumps({"agentType": "craftflow:component-builder", "description": "build",
                                                         "toolUseId": "toolu_01agentx"}), encoding="utf-8")
    (sub / "agent-abc.jsonl").write_text("".join([
        line(type="user", isSidechain=True, agentId="abc", timestamp="2026-12-16T10:00:20Z",
             message={"content": "Add --json"}),
        line(type="assistant", isSidechain=True, agentId="abc", timestamp="2026-12-16T10:00:30Z",
             message={"id": "s1", "content": [
                 {"type": "text", "text": "Writing the failing test first."},
                 {"type": "tool_use", "id": "toolu_01ps", "name": "PowerShell", "input": {"command": "pytest -q"}}]}),
        line(type="user", isSidechain=True, agentId="abc", timestamp="2026-12-16T10:00:40Z",
             message={"content": [{"type": "tool_result", "tool_use_id": "toolu_01ps", "content": "1 failed, 3 passed"}]}),
        line(type="assistant", isSidechain=True, agentId="abc", timestamp="2026-12-16T10:01:00Z",
             message={"id": "s2", "content": [{"type": "text", "text": "STATUS: COMPLETE. Flag added, 4 tests pass."}]}),
    ]), encoding="utf-8")
    return t


def run_trace(args, cwd, stdin=""):
    return subprocess.run([sys.executable, str(TRACE), *args], cwd=cwd, input=stdin, capture_output=True, text=True,
                          encoding="utf-8")


def make_repo(root: Path) -> Path:
    repo = root / "repo"
    (repo / "sub").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    return repo


def test_render(tmp: Path):
    t = write_session(tmp)
    events = st.session_events(t)
    check("events_time_ordered", [e.get("timestamp") for e in events] == sorted(e.get("timestamp") for e in events))
    check("subagent_events_linked", any(e.get("parent_tool_use_id") == "toolu_01agentx" for e in events))
    md = st.render(t, "sess-1234abcd", "2026-12-16T09:59:00Z")
    check("title_from_first_prompt", md.startswith("# Craftflow trace: Add a --json flag to the export command"), md[:200])
    check("model_and_session", "model claude-opus-5-5" in md and "session sess-1234abcd" in md, md[:400])
    check("route_row", "route: BUILD" in md and "new flag, tests needed" in md, md)
    check("thinking_reason", "(thinking) I should read the code" in md, md)
    check("spawn_bold_with_reason", "**spawn: craftflow:component-builder**" in md and "test-first" in md, md)
    check("subagent_table", "### craftflow:component-builder#" in md, md)
    check("subagent_test_run_failed", "pytest -q" in md and "| fail" in md, md)
    check("verdict_from_subagent_file", "verdict: COMPLETE" in md, md)
    check("no_thinking_note_absent", "Thinking was not saved" not in md)
    t2 = write_session(tmp / "b", sid="sess-2", thinking="")
    check("no_thinking_note", "Thinking was not saved for this session" in st.render(t2))


def test_switch_and_hook(tmp: Path):
    repo = make_repo(tmp)
    t = write_session(tmp)
    r = run_trace(["hook"], repo, json.dumps({"session_id": "sess-1234abcd", "transcript_path": str(t), "cwd": str(repo),
                                              "hook_event_name": "Stop"}))
    check("hook_off_is_silent", r.returncode == 0 and not (repo / ".craftflow").exists(), (r.returncode, r.stderr))
    r = run_trace(["on"], repo / "sub")
    marker = repo / ".craftflow" / "traces" / "active.json"
    check("on_writes_unclaimed_marker", r.returncode == 0 and json.loads(marker.read_text())["session_id"] is None, r.stdout)
    check("traces_gitignored", (repo / ".craftflow" / "traces" / ".gitignore").read_text() == "*\n")
    other = {"session_id": "other-999", "transcript_path": str(t), "cwd": str(repo / "sub"), "hook_event_name": "Stop"}
    stop = {"session_id": "sess-1234abcd", "transcript_path": str(t), "cwd": str(repo / "sub"), "hook_event_name": "Stop"}
    r = run_trace(["hook"], repo, json.dumps(stop))
    data = json.loads(marker.read_text())
    report = repo / ".craftflow" / "traces" / f"{data['since'][:10]}-sess-123.md"
    check("first_stop_claims_and_writes", r.returncode == 0 and data["session_id"] == "sess-1234abcd" and report.is_file(),
          (r.stderr, data, sorted(p.name for p in report.parent.iterdir())))
    run_trace(["hook"], repo, json.dumps(other))
    check("other_session_ignored", not list(report.parent.glob("*-other-99*.md")))
    r = run_trace(["status"], repo)
    check("status_shows_report", str(report.name) in r.stdout, r.stdout)
    for bad in ("", "not json", "[]", json.dumps({"session_id": "sess-1234abcd", "cwd": str(repo)})):
        r = run_trace(["hook"], repo, bad)
        check(f"hook_fails_open:{bad[:12] or 'empty'}", r.returncode == 0 and r.stdout == "", (r.returncode, r.stdout))
    r = run_trace(["hook"], repo, json.dumps(dict(stop, hook_event_name="SessionEnd")))
    check("session_end_writes_and_stops", r.returncode == 0 and report.is_file() and not marker.exists(), r.stderr)
    run_trace(["on"], repo)
    r = run_trace(["off"], repo)
    check("off_removes_marker", r.returncode == 0 and not marker.exists() and "no report" in r.stdout, r.stdout)
    r = run_trace(["off"], repo)
    check("off_twice_ok", r.returncode == 0 and "already off" in r.stdout, r.stdout)
    check("bad_command_exit_2", run_trace(["nope"], repo).returncode == 2)


CURSOR_CHAT = "c0ffee11-2222-3333-4444-555566667777"


def cmsg(role, *blocks):
    return json.dumps({"role": role, "message": {"content": list(blocks)}}) + "\n"


def write_cursor_chat(root: Path) -> Path:
    """A chat in the shape Cursor 3.34 saves: text and tool_use only (no ids, results, thinking or times), subagents
    under <chat>/subagents/, started by Task (older) or CallDynamicTool Task (newer)."""
    chat = root / "agent-transcripts" / CURSOR_CHAT
    (chat / "subagents").mkdir(parents=True)
    t = chat / f"{CURSOR_CHAT}.jsonl"
    t.write_text("".join([
        cmsg("user", {"type": "text", "text": "<user_query>\nFix the flaky retry test\n</user_query>"}),
        cmsg("assistant", {"type": "text", "text": "→ DEBUG workflow (a test fails at random)"},
             {"type": "tool_use", "name": "Shell", "input": {"command": "pytest tests/test_retry.py -q"}}),
        cmsg("assistant", {"type": "text", "text": "An investigator should find the root cause first."},
             {"type": "tool_use", "name": "Task", "input": {"description": "find cause", "subagent_type": "bug-investigator",
                                                            "prompt": "Find why test_retry fails at random."}}),
        cmsg("assistant", {"type": "text", "text": "Now the fix, test-first."},
             {"type": "tool_use", "name": "CallDynamicTool", "input": {"namespace": "cursor", "toolName": "Task", "arguments": {
                 "description": "fix", "subagent_type": "component-builder", "prompt": "Make the retry clock injectable."}}}),
        json.dumps({"type": "turn_ended", "status": "completed"}) + "\n",
    ]), encoding="utf-8")
    (chat / "subagents" / "aaa-builder.jsonl").write_text(
        cmsg("user", {"type": "text", "text": "Make the retry clock injectable."})
        + cmsg("assistant", {"type": "text", "text": "Edit first."}, {"type": "tool_use", "name": "StrReplace", "input": {"path": "src/retry.py"}})
        + cmsg("assistant", {"type": "text", "text": "COMPLETE: clock injected, test passes."}), encoding="utf-8")
    (chat / "subagents" / "bbb-investigator.jsonl").write_text(
        cmsg("user", {"type": "text", "text": "Find why test_retry fails at random."})
        + cmsg("assistant", {"type": "text", "text": "Root cause: the test reads the wall clock."}), encoding="utf-8")
    (chat / "subagents" / "ccc-orphan.jsonl").write_text(
        cmsg("user", {"type": "text", "text": "Something no Task call asked for."})
        + cmsg("assistant", {"type": "tool_use", "name": "Read", "input": {"path": "README.md"}}), encoding="utf-8")
    return t


def test_cursor_render(tmp: Path):
    t = write_cursor_chat(tmp)
    check("cursor_detected", st.is_cursor(t))
    events = st.session_events(t)
    spawns = [b["id"] for e in events if e["type"] == "assistant" for b in e["message"]["content"]
              if b.get("type") == "tool_use" and b["name"] == "Task"]
    linked = [e.get("parent_tool_use_id") for e in events if e.get("parent_tool_use_id")]
    check("cursor_both_task_shapes", len(spawns) == 2, spawns)
    check("cursor_subagents_linked_by_prompt", set(spawns) <= set(linked), (spawns, linked))
    md = st.render(t, CURSOR_CHAT, "2026-12-16T09:00:00Z", "gpt-5.3")
    check("cursor_title_unwrapped", md.startswith("# Craftflow trace: Fix the flaky retry test"), md[:200])
    check("cursor_header", f"Cursor chat {CURSOR_CHAT}" in md and "model gpt-5.3" in md, md[:400])
    check("cursor_note", "Cursor saves only the agents' text and tool calls" in md, md)
    check("cursor_route_and_shell", "route: DEBUG" in md and "pytest tests/test_retry.py" in md, md)
    check("cursor_spawns_with_reason", "**spawn: bug-investigator**" in md and "**spawn: component-builder**" in md
          and "root cause first" in md, md)
    check("cursor_subagent_table", "### component-builder#" in md and "Edit src/retry.py" in md, md)
    check("cursor_verdicts", "clock injected, test passes" in md and "the test reads the wall clock" in md, md)
    check("cursor_orphan_kept", "### agent#ccc-orph" in md and "Read README.md" in md, md)


def test_cursor_hook_via_adapter(tmp: Path):
    repo = make_repo(tmp)
    t = write_cursor_chat(tmp)
    run_trace(["on"], repo)
    payload = {"conversation_id": CURSOR_CHAT, "generation_id": "g1", "session_id": "cursor-session-x",
               "model": "claude-opus-5-5", "status": "completed", "hook_event_name": "stop", "transcript_path": str(t),
               "user_email": "someone@example.com", "workspace_roots": [str(repo)], "loop_count": 0}
    adapter = SCRIPTS / "craftflow_cursor_adapter.py"
    r = subprocess.run([sys.executable, str(adapter), str(TRACE), "--event", "Stop"], cwd=tmp, input=json.dumps(payload),
                       capture_output=True, text=True, encoding="utf-8")
    marker = repo / ".craftflow" / "traces" / "active.json"
    data = json.loads(marker.read_text())
    report = repo / ".craftflow" / "traces" / f"{data['since'][:10]}-{CURSOR_CHAT[:8]}.md"
    check("cursor_adapter_exit_0", r.returncode == 0, (r.returncode, r.stderr))
    check("cursor_claims_by_conversation_id", data["session_id"] == CURSOR_CHAT and report.is_file(), (data, r.stderr))
    body = report.read_text(encoding="utf-8") if report.is_file() else ""
    check("cursor_report_no_email", "example.com" not in body and "model claude-opus-5-5" in body, body[:300])
    check("cursor_marker_stays_after_stop", marker.exists())
    hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    check("cursor_stop_wired", any("craftflow_cursor_adapter.py" in h["command"] and "craftflow_trace.py" in h["command"]
                                   and "--event Stop" in h["command"] for h in hooks.get("stop", [])), hooks.get("stop"))


def test_skill_and_hooks_wired():
    skill = (PLUGIN_ROOT / "skills" / "trace" / "SKILL.md").read_text(encoding="utf-8")
    check("skill_resolves_script", "craftflow_trace.py" in skill and "off" in skill)
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    cmds = {ev: [h["command"] for g in hooks.get(ev, []) for h in g["hooks"]] for ev in ("Stop", "SessionEnd")}
    check("hook_on_stop_and_session_end", all(any("craftflow_trace.py\" hook" in c for c in cmds[ev]) for ev in cmds), cmds)


def main():
    test_skill_and_hooks_wired()
    for fn in (test_render, test_switch_and_hook, test_cursor_render, test_cursor_hook_via_adapter):
        tmp = Path(tempfile.mkdtemp(prefix="cf-trace-test-"))
        try:
            fn(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nResults: {_passes} passed, {len(_errors)} failed")
    sys.exit(1 if _errors else 0)


if __name__ == "__main__":
    main()
