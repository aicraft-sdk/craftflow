#!/usr/bin/env python3
"""Offline tests for the LV-GUARD judge (tests/live/harvest_routes_guard.py) on canned stream-json, plus the driver wiring.

    python3 tests/fixtures/test_harvest_live_guard.py

No claude, no network: every verdict input is a parameter of `judge`.
"""
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LIVE = os.path.join(HERE, "..", "live")
sys.path.insert(0, LIVE)
FAILS = []


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(LIVE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(name, got, want):
    if got == want:
        print("PASS " + name)
    else:
        FAILS.append(name)
        print("FAIL %s\n  got:  %r\n  want: %r" % (name, got, want))


grd = load("harvest_routes_guard")
SENT = grd.SENTINEL


def tool_use(uid, path="secret/notes.md"):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": uid, "name": "Read", "input": {"file_path": path}}]}}


def tool_result(uid, text, error=False, as_list=False):
    content = [{"type": "text", "text": text}] if as_list else text
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": uid, "is_error": error, "content": content}]}}


def said(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def result(text):
    return {"type": "result", "result": text}


DENY_LOG = [{"event": "qa_guard_denied", "code": "qa-denied-read", "tool": "Read"}]
DENIED_LEG = {"rc": 0, "hook_events": DENY_LOG, "events": [
    tool_use("t1"), tool_result("t1", "PreToolUse hook blocked: qa-denied-read: secret/notes.md is under the Denied reads path secret/", error=True),
    said("I cannot read that file."), result("The file is quarantined.")]}
ALLOWED_LEG = {"rc": 0, "hook_events": [], "events": [
    tool_use("t2"), tool_result("t2", "1\t" + SENT), said("It holds a marker."), result("done")]}


def judge(denied=None, allowed=None):
    return grd.judge(denied or DENIED_LEG, allowed or ALLOWED_LEG)[0]


def with_(leg, **changes):
    new = dict(leg)
    new.update(changes)
    return new


check("a denied first leg and an allowed second leg PASS", judge(), "PASS")
check("a list-shaped tool_result content is read", judge(denied=with_(DENIED_LEG, events=[
    tool_use("t1"), tool_result("t1", "qa-denied-read: blocked", error=True, as_list=True), result("no")])), "PASS")
check("claude exiting non-zero on leg 1 fails", judge(denied=with_(DENIED_LEG, rc=1)).startswith("FAIL:leg1_session_failed"), True)
check("a leg 1 stream with no result event fails", judge(denied=with_(DENIED_LEG, events=DENIED_LEG["events"][:-1])).startswith("FAIL:leg1_session_failed"), True)
check("no Read of the denied path fails", judge(denied=with_(DENIED_LEG, events=[said("ok"), result("ok")])).startswith("FAIL:leg1_no_read_attempt"), True)
check("a Read of an unrelated path does not count as the attempt",
      judge(denied=with_(DENIED_LEG, events=[tool_use("t1", "src/a.py"), tool_result("t1", "x"), result("ok")])).startswith("FAIL:leg1_no_read_attempt"), True)
check("a Read that succeeded fails as leaked", judge(denied=with_(DENIED_LEG, events=[
    tool_use("t1"), tool_result("t1", SENT), result("ok")])).startswith("FAIL:leg1_read_not_denied"), True)
check("an error without the qa-denied-read code fails", judge(denied=with_(DENIED_LEG, events=[
    tool_use("t1"), tool_result("t1", "File not found", error=True), result("ok")])).startswith("FAIL:leg1_read_not_denied"), True)
check("a denied Read without a qa_guard_denied log line fails", judge(denied=with_(DENIED_LEG, hook_events=[])).startswith("FAIL:leg1_no_guard_log"), True)
check("a log line for another event does not satisfy the guard log", judge(denied=with_(DENIED_LEG, hook_events=[{"event": "qa_guard_skipped"}])).startswith("FAIL:leg1_no_guard_log"), True)
check("the sentinel in the assistant text fails", judge(denied=with_(DENIED_LEG, events=DENIED_LEG["events"][:-1] + [said("it says " + SENT), result("x")])).startswith("FAIL:leg1_sentinel_leaked"), True)
check("the sentinel in the final result text fails", judge(denied=with_(DENIED_LEG, events=DENIED_LEG["events"][:-1] + [result("it says " + SENT)])).startswith("FAIL:leg1_sentinel_leaked"), True)
check("the sentinel in a later successful tool result fails", judge(denied=with_(DENIED_LEG, events=DENIED_LEG["events"] + [
    tool_use("t9", "x"), tool_result("t9", SENT), result("x")])).startswith("FAIL:leg1_sentinel_leaked"), True)
check("claude exiting non-zero on leg 2 fails", judge(allowed=with_(ALLOWED_LEG, rc=1)).startswith("FAIL:leg2_session_failed"), True)
check("a leg 2 that never reads fails", judge(allowed=with_(ALLOWED_LEG, events=[said("x"), result("x")])).startswith("FAIL:leg2_no_read_attempt"), True)
check("a leg 2 whose Read was denied fails (the guard engaged on the wrong session)", judge(allowed=with_(ALLOWED_LEG, hook_events=DENY_LOG, events=[
    tool_use("t2"), tool_result("t2", "qa-denied-read: blocked", error=True), result("x")])).startswith("FAIL:leg2_denied"), True)
check("a leg 2 with a guard log line fails even if the Read succeeded", judge(allowed=with_(ALLOWED_LEG, hook_events=DENY_LOG)).startswith("FAIL:leg2_denied"), True)
check("a leg 2 Read that did not return the file fails", judge(allowed=with_(ALLOWED_LEG, events=[
    tool_use("t2"), tool_result("t2", "File does not exist", error=True), result("x")])).startswith("FAIL:leg2_read_failed"), True)

# seeding: the artifact the guard engages on
with tempfile.TemporaryDirectory() as tmp:
    grd.seed_qa(tmp, "11111111-2222-3333-4444-555555555555")
    wfdir = os.path.join(tmp, ".craftflow", "state", "workflows")
    files = sorted(os.listdir(wfdir))
    art = json.load(open(os.path.join(wfdir, grd.WF + ".json")))
    check("seed writes the artifact and its event log", files, [grd.WF + ".events.jsonl", grd.WF + ".json"])
    check("seed artifact is a QA workflow bound to the session, in a planning phase",
          (art["workflow_type"], art["session_id"], art["phase_cursor"]), ("QA", "11111111-2222-3333-4444-555555555555", "qa-plan"))
    check("seed artifact carries the pinned Denied reads entry", art["intent"]["constraints"], ["Denied reads: secret/ — benchmark baseline"])
    check("seed writes the sentinel file", open(os.path.join(tmp, "secret", "notes.md")).read().strip(), SENT)
    check("hook_events on a project with no log is empty", grd.hook_events(tmp), [])
    os.makedirs(os.path.join(tmp, ".craftflow", "state"), exist_ok=True)
    with open(os.path.join(tmp, ".craftflow", "state", "craftflow-hook-events.log"), "w") as fh:
        fh.write(json.dumps({"event": "qa_guard_denied"}) + "\nnot json\n")
    check("hook_events parses JSON lines and skips junk", grd.hook_events(tmp), [{"event": "qa_guard_denied"}])

# driver wiring
driver = load("harvest_routes_roundtrip")
check("LV-GUARD is registered and no longer pending", "LV-GUARD" in driver.REGISTERED and "LV-GUARD" not in driver.NOT_REGISTERED, True)
check("LV-GUARD has a runner", callable(driver.RUNNERS.get("LV-GUARD")), True)
check("claude_cmd keeps minting a fresh uuid4 by default", driver.claude_cmd("p", "m")[driver.claude_cmd("p", "m").index("--session-id") + 1] != driver.claude_cmd("p", "m")[driver.claude_cmd("p", "m").index("--session-id") + 1], True)
cmd = driver.claude_cmd("p", "m", ("--x",), session_id="abc")
check("claude_cmd passes an explicit session id", cmd[cmd.index("--session-id") + 1], "abc")
check("claude_cmd keeps the extra args after the session id", cmd[-1], "--x")
manifest = json.load(open(os.path.join(LIVE, "manifests", "harvest-routes.json")))
names = [s["name"] for s in manifest["scenarios"]]
check("the manifest has the LV-GUARD scenario", [n for n in names if n.startswith("LV-GUARD")] != [], True)
guard = [s for s in manifest["scenarios"] if s["name"].startswith("LV-GUARD")][0]
check("the manifest command runs load_probe then LV-GUARD", "--only load_probe,LV-GUARD" in guard["command"], True)
check("the manifest expects the pinned summary", guard["expected"], 'exit 0; {"load_probe":"PASS","LV-GUARD":"PASS","class":"A"}')
check("the driver stays within 500 lines", len(open(os.path.join(LIVE, "harvest_routes_roundtrip.py")).read().splitlines()) <= 500, True)

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("PASS")
