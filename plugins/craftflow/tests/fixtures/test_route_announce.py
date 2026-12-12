#!/usr/bin/env python3
"""craftflow_route_announce.py: PostToolUse reminder and Stop check (plain script)."""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN / "scripts" / "craftflow_route_announce.py"
sys.path.insert(0, str(PLUGIN / "scripts"))
ra = importlib.import_module("craftflow_route_announce")
STATE = tempfile.mkdtemp(prefix="cf-route-announce-")

FAILED = 0


def check(name, cond):
    global FAILED
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILED += 1


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def tool_result():
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]}}


def router_call(skill="craftflow:craftflow-router"):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": skill}}]}}


def work(name="Edit"):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": {}}]}}


def say(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def run(payload, env_extra=None):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=STATE)
    env.update(env_extra or {})
    p = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(payload), capture_output=True,
                       text=True, env=env, timeout=30)
    return p.returncode, p.stdout.strip()


def write_transcript(rows):
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    return path


# turn_verdict
check("no router -> no_router", ra.turn_verdict([user("hi"), say("hello")]) == "no_router")
check("router + workflow and lane lines -> announced",
      ra.turn_verdict([user("add x"), router_call(), tool_result(),
                       say("-> BUILD workflow (signals: add)\n-> DIRECT lane (BUILD, no risk signals)"), work()]) == "announced")
check("BUILD workflow line without lane -> missing",
      ra.turn_verdict([user("x"), router_call(), say("-> BUILD workflow (signals: add)")]) == "missing")
check("BUILD workflow + FAST-PATH line in later message -> announced",
      ra.turn_verdict([user("x"), router_call(), say("-> BUILD workflow (signals: add)"),
                       say("-> FAST-PATH BUILD (no risk signals)"), work()]) == "announced")
check("DEBUG workflow line alone -> announced (standard lane has no line)",
      ra.turn_verdict([user("x"), router_call(), say("-> DEBUG workflow (signals: bug)"), work("Read")]) == "announced")
check("ORIENT workflow line -> announced",
      ra.turn_verdict([user("x"), router_call(), say("-> ORIENT workflow (signals: how does)"), work("Grep")]) == "announced")
check("router + unicode arrow lane line -> announced",
      ra.turn_verdict([user("add x"), router_call(), tool_result(), say("→ DIRECT lane (BUILD, no risk signals)"), work()]) == "announced")
check("router + FULL BUILD line -> announced",
      ra.turn_verdict([user("x"), router_call(), say("-> FULL BUILD (risk signals: auth)"), work("Task")]) == "announced")
check("router + prose only -> missing",
      ra.turn_verdict([user("add x"), router_call(), tool_result(), say("This is BUILD, DIRECT lane.")]) == "missing")
check("announce in an earlier turn does not count",
      ra.turn_verdict([user("a"), router_call(), say("-> BUILD workflow (signals: a)"), user("b"), router_call(), say("done")]) == "missing")
check("router in earlier turn only -> no_router",
      ra.turn_verdict([user("a"), router_call(), say("-> BUILD workflow (x)"), user("b"), say("ok")]) == "no_router")
check("other skill ignored", ra.turn_verdict([user("a"), router_call("craftflow:status"), say("x")]) == "no_router")
check("meta user row is not a turn boundary",
      ra.turn_verdict([user("a"), router_call(), {"type": "user", "isMeta": True, "message": {"content": "skill text"}},
                       say("routes to BUILD")]) == "missing")
check("lowercase prose arrow not counted", ra.turn_verdict([user("a"), router_call(), say("-> build it")]) == "missing")

# stalled: the route line was printed, then nothing (gpt-5.3-codex, 2026-12-12 gateway pilot)
ROUTE = "-> BUILD workflow (signals: add)\n-> FULL BUILD (risk signals: several files)"
check("route line then end of turn -> stalled", ra.turn_verdict([user("x"), router_call(), tool_result(), say(ROUTE)]) == "stalled")
check("route line + short promise, no tool -> stalled",
      ra.turn_verdict([user("x"), router_call(), say(ROUTE + "\nI will now start the build.")]) == "stalled")
check("tool call after route line -> announced",
      ra.turn_verdict([user("x"), router_call(), say(ROUTE), work(), tool_result(), say("Done.")]) == "announced")
check("tool call only before route line -> stalled",
      ra.turn_verdict([user("x"), router_call(), work("Read"), tool_result(), say(ROUTE)]) == "stalled")
check("clarifying question after route line -> announced",
      ra.turn_verdict([user("x"), router_call(), say(ROUTE + "\nShould the cache be per user or global?")]) == "announced")
check("long direct answer after route line -> announced",
      ra.turn_verdict([user("how"), router_call(), say("-> ORIENT workflow (signals: how)\n" + "It works like this. " * 20)]) == "announced")
check("second route line resets the count",
      ra.turn_verdict([user("x"), router_call(), say(ROUTE), work(), say(ROUTE)]) == "stalled")

# Stop end to end
missing = write_transcript([user("add a pow op"), router_call(), tool_result(), say("Done, BUILD via DIRECT lane.")])
ok = write_transcript([user("add a pow op"), router_call(), tool_result(), say("-> DIRECT lane (BUILD, no risk signals)"), work(),
                       tool_result(), say("Added pow.")])
stalled = write_transcript([user("add a pow op"), router_call(), tool_result(), say("-> DIRECT lane (BUILD, no risk signals)")])
code, out = run({"hook_event_name": "Stop", "transcript_path": missing, "session_id": "s"})
check("stop blocks when missing", code == 0 and json.loads(out or "{}").get("decision") == "block")
code, out = run({"hook_event_name": "Stop", "transcript_path": ok, "session_id": "s"})
check("stop allows when announced", code == 0 and out == "")
code, out = run({"hook_event_name": "Stop", "transcript_path": stalled, "session_id": "s"})
check("stop blocks a stall and asks to carry on", code == 0 and "not the answer" in json.loads(out or "{}").get("reason", ""))
code, out = run({"hook_event_name": "Stop", "transcript_path": stalled, "stop_hook_active": True})
check("stop_hook_active allows a stall", code == 0 and out == "")
code, out = run({"hook_event_name": "Stop", "transcript_path": missing, "stop_hook_active": True})
check("stop_hook_active always allows", code == 0 and out == "")
code, out = run({"hook_event_name": "Stop"})
check("no transcript path allows", code == 0 and out == "")
code, out = run({"hook_event_name": "Stop", "transcript_path": "/nonexistent/x.jsonl"})
check("missing transcript allows", code == 0 and out == "")
code, out = run({})
check("empty payload allows", code == 0 and out == "")

# PostToolUse reminder
code, out = run({"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": "craftflow:craftflow-router"}})
ctx = json.loads(out or "{}").get("hookSpecificOutput", {}).get("additionalContext", "") if out else ""
check("router load adds reminder", code == 0 and "route line" in ctx)
check("router load names the kernel file to read unless DIRECT", "Unless the route is DIRECT" in ctx and ctx.count("/skills/craftflow-router/references/workflow-kernel.md") == 1
      and Path(ctx.split("`")[-2]).is_file())
code, out = run({"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": "craftflow:status"}})
check("other skill: no reminder", code == 0 and out == "")
code, out = run({"hook_event_name": "PostToolUse", "tool_name": "Read", "tool_input": {"file_path": "x"}})
check("other tool: no reminder", code == 0 and out == "")

# garbage transcript lines are skipped
fd, junk = tempfile.mkstemp(suffix=".jsonl")
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    fh.write("not json\n[1,2]\n" + json.dumps(user("a")) + "\n" + json.dumps(router_call()) + "\n" + json.dumps(say("x")) + "\n")
code, out = run({"hook_event_name": "Stop", "transcript_path": junk})
check("junk lines skipped, still blocks", code == 0 and '"block"' in out)

for p in (missing, ok, stalled, junk):
    os.unlink(p)
print(f"FAILED: {FAILED}")
sys.exit(1 if FAILED else 0)
