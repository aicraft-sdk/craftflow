#!/usr/bin/env python3
"""Subprocess tests for craftflow_qa_guard.py: engagement (Claude session scan, Cursor anchor), fail-open scan,
audit mode, the Cursor adapter path end to end, hook registrations, and the disengaged import set and latency.

    python3 tests/fixtures/test_craftflow_qa_guard_hook.py
"""
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.realpath(os.path.join(HERE, "..", ".."))
GUARD = os.path.join(PLUGIN, "scripts", "craftflow_qa_guard.py")
ADAPTER = os.path.join(PLUGIN, "scripts", "craftflow_cursor_adapter.py")
LOG_NAME = "craftflow-hook-events.log"
SID = "11111111-2222-3333-4444-555555555555"
WF = "wf-qa-probe-1"
FAILS = []
SCRUBBED = ("CURSOR_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT", "CURSOR_PROJECT_ROOT", "CRAFTFLOW_QA_HOME")


def check(name, got, want):
    if got == want:
        print("PASS " + name)
    else:
        FAILS.append(name)
        print("FAIL %s\n  got:  %r\n  want: %r" % (name, got, want))


def artifact(wf=WF, phase="qa-plan", session=SID, wtype="QA", constraints=None):
    return {
        "workflow_id": wf, "workflow_type": wtype, "session_id": session, "phase_cursor": phase,
        "intent": {"constraints": constraints if constraints is not None else ["Denied reads: secret/ — benchmark baseline"]},
    }


def make_project(root, artifacts=(), events=None, age_s=0, anchor=None):
    """artifacts: list of (wf, dict-or-raw-text). events: {wf: [event names]}. age_s: mtime age for each artifact."""
    wfdir = os.path.join(root, ".craftflow", "state", "workflows")
    os.makedirs(wfdir, exist_ok=True)
    os.makedirs(os.path.join(root, "secret"), exist_ok=True)
    open(os.path.join(root, "secret", "notes.md"), "w").write("sentinel")
    for wf, body in artifacts:
        path = os.path.join(wfdir, wf + ".json")
        open(path, "w").write(body if isinstance(body, str) else json.dumps(body))
        if age_s:
            os.utime(path, (time.time() - age_s, time.time() - age_s))
    for wf, names in (events or {}).items():
        with open(os.path.join(wfdir, wf + ".events.jsonl"), "w") as fh:
            for name in names:
                fh.write(json.dumps({"ts": "2026-12-01T00:00:00Z", "wf": wf, "event": name}) + "\n")
    if anchor is not None:
        open(os.path.join(root, ".craftflow", "state", "cursor-wf.json"), "w").write(anchor if isinstance(anchor, str) else json.dumps(anchor))


def env_for(extra=None):
    env = {k: v for k, v in os.environ.items() if k not in SCRUBBED}
    env.update(extra or {})
    return env


def run_guard(payload, extra_env=None, raw=None):
    stdin = raw if raw is not None else json.dumps(payload)
    p = subprocess.run([sys.executable, GUARD], input=stdin, capture_output=True, text=True, env=env_for(extra_env))
    out = None
    if p.stdout.strip():
        out = json.loads(p.stdout)["hookSpecificOutput"]
    return p.returncode, out, p.stderr


def read_payload(root, tool="Read", ti=None, session=SID, cwd=True):
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": ti if ti is not None else {"file_path": "secret/notes.md"}}
    if session:
        payload["session_id"] = session
    if cwd:
        payload["cwd"] = root
    return payload


def log_events(root):
    path = os.path.join(root, ".craftflow", "state", LOG_NAME)
    if not os.path.exists(path):
        return []
    return [json.loads(line) for line in open(path).read().splitlines() if line.strip()]


def verdict(res):
    rc, out, _ = res
    return "deny" if out and out.get("permissionDecision") == "deny" else "allow"


with tempfile.TemporaryDirectory() as tmp:
    def project(name, **kw):
        root = os.path.realpath(os.path.join(tmp, name))
        os.makedirs(root)
        make_project(root, **kw)
        return root

    # --- Claude: session scan -----------------------------------------------------------------------------
    root = project("claude-live", artifacts=[(WF, artifact())])
    res = run_guard(read_payload(root))
    check("claude: a matching session with a denied read is denied", (res[0], verdict(res)), (0, "deny"))
    check("claude: the deny reason carries the code", res[1]["permissionDecisionReason"].startswith("qa-denied-read"), True)
    check("claude: the deny output names the PreToolUse event", res[1]["hookEventName"], "PreToolUse")
    denied = [e for e in log_events(root) if e["event"] == "qa_guard_denied"]
    check("claude: qa_guard_denied is logged once with tool and reason code", [(e["tool"], e["code"], e["wf"]) for e in denied], [("Read", "qa-denied-read", WF)])
    check("claude: an allowed read in the same run is allowed", verdict(run_guard(read_payload(root, ti={"file_path": "src/a.py"}))), "allow")
    check("claude: a planning write outside the allowlist is denied", verdict(run_guard(read_payload(root, tool="Write", ti={"file_path": "src/a.py"}))), "deny")
    check("claude: a write into the qa folder is allowed", verdict(run_guard(read_payload(root, tool="Write", ti={"file_path": ".craftflow/qa/%s/test-plan.md" % WF}))), "allow")
    check("claude: Bash cat of a denied path is denied", verdict(run_guard(read_payload(root, tool="Bash", ti={"command": "cat secret/notes.md"}))), "deny")
    check("claude: an unknown tool is allowed", verdict(run_guard(read_payload(root, tool="WebFetch", ti={"url": "x"}))), "allow")

    pre = project("claude-preflight", artifacts=[(WF, artifact(phase="qa-preflight"))])
    check("claude: qa-preflight is not a planning phase, writes are allowed", verdict(run_guard(read_payload(pre, tool="Write", ti={"file_path": "src/a.py"}))), "allow")

    other = project("claude-other-session", artifacts=[(WF, artifact())])
    res = run_guard(read_payload(other, session="99999999-0000-0000-0000-000000000000"))
    check("claude: another session is allowed", verdict(res), "allow")
    check("claude: a disengaged run writes nothing", (res[1], res[2], log_events(other)), (None, "", []))
    check("claude: a payload with no session id is allowed", verdict(run_guard(read_payload(other, session=None))), "allow")
    check("claude: a non-QA workflow with the same session is allowed", verdict(run_guard(read_payload(project("claude-build", artifacts=[(WF, artifact(wtype="BUILD"))])))), "allow")

    for done in ("memory_finalized", "workflow_failed", "workflow_completed"):
        fin = project("claude-fin-" + done, artifacts=[(WF, artifact())], events={WF: ["workflow_started", done]})
        check("claude: a workflow with %s is finished, allow" % done, verdict(run_guard(read_payload(fin))), "allow")
    unfin = project("claude-unfinished", artifacts=[(WF, artifact())], events={WF: ["workflow_started", "phase_entered"]})
    check("claude: an unfinished event log keeps the guard engaged", verdict(run_guard(read_payload(unfin))), "deny")

    old = project("claude-old", artifacts=[(WF, artifact())], age_s=73 * 3600)
    check("claude: an artifact older than 72 h is allowed", verdict(run_guard(read_payload(old))), "allow")

    newest = project("claude-two", artifacts=[("wf-qa-old", artifact(wf="wf-qa-old", phase="qa-execute")), ("wf-qa-new", artifact(wf="wf-qa-new", phase="qa-plan"))])
    os.utime(os.path.join(newest, ".craftflow", "state", "workflows", "wf-qa-old.json"), (time.time() - 600, time.time() - 600))
    check("claude: with two artifacts for one session the newest wins (planning phase denies)", verdict(run_guard(read_payload(newest, tool="Write", ti={"file_path": "src/a.py"}))), "deny")
    newest2 = project("claude-two-fin", artifacts=[("wf-qa-old", artifact(wf="wf-qa-old", phase="qa-execute")), ("wf-qa-new", artifact(wf="wf-qa-new", phase="qa-plan"))], events={"wf-qa-new": ["memory_finalized"]})
    os.utime(os.path.join(newest2, ".craftflow", "state", "workflows", "wf-qa-old.json"), (time.time() - 600, time.time() - 600))
    check("claude: a finished newest falls through to the unfinished older one (execute phase allows the write)", verdict(run_guard(read_payload(newest2, tool="Write", ti={"file_path": "src/a.py"}))), "allow")

    # the documented 100-artifact bound: the live artifact is the oldest of 101 and drops out of the window
    def crowded(name, extra):
        arts = [("wf-qa-live", artifact(wf="wf-qa-live"))] + [("wf-filler-%03d" % i, artifact(wf="wf-filler-%03d" % i, wtype="BUILD", session="x")) for i in range(extra)]
        r = project(name, artifacts=arts)
        wfdir = os.path.join(r, ".craftflow", "state", "workflows")
        os.utime(os.path.join(wfdir, "wf-qa-live.json"), (time.time() - 3000, time.time() - 3000))
        for i in range(extra):
            os.utime(os.path.join(wfdir, "wf-filler-%03d.json" % i), (time.time() - 2000 + i, time.time() - 2000 + i))
        return r
    check("claude: the live artifact at position 100 still engages", verdict(run_guard(read_payload(crowded("crowd-100", 99)))), "deny")
    check("claude: the live artifact at position 101 is outside the documented bound, allow", verdict(run_guard(read_payload(crowded("crowd-101", 100)))), "allow")

    corrupt = project("claude-corrupt", artifacts=[(WF, '{"workflow_type": "QA", "session_id": "' + SID + '", "phase_cur')])
    res = run_guard(read_payload(corrupt))
    check("claude: a corrupt QA artifact never engages the guard", verdict(res), "allow")
    check("claude: a corrupt QA artifact logs qa_guard_skipped", [e["event"] for e in log_events(corrupt)], ["qa_guard_skipped"])
    check("claude: the skipped log carries a reason and no event key clash", [e.get("reason") for e in log_events(corrupt)], ["corrupt-artifact"])
    check("claude: unparseable stdin is allowed", run_guard(None, raw="{not json")[0:2], (0, None))
    check("claude: non-object stdin is allowed", run_guard(None, raw="[1,2]")[0:2], (0, None))
    check("claude: no project found is allowed", verdict(run_guard({"tool_name": "Read", "tool_input": {"file_path": "secret/x"}, "session_id": SID, "cwd": "/nonexistent-dir-xyz"})), "allow")

    # --- audit mode ----------------------------------------------------------------------------------------------
    audit_plugin = os.path.join(tmp, "audit-plugin")
    os.makedirs(os.path.join(audit_plugin, "config"))
    json.dump({"qaGuard": "audit"}, open(os.path.join(audit_plugin, "config", "hook-mode.json"), "w"))
    aud = project("audit", artifacts=[(WF, artifact())])
    res = run_guard(read_payload(aud), {"CLAUDE_PLUGIN_ROOT": audit_plugin})
    check("audit: the denied read is allowed", verdict(res), "allow")
    check("audit: the would-be deny is logged with mode audit", [(e["event"], e["mode"]) for e in log_events(aud)], [("qa_guard_denied", "audit")])
    shipped = json.load(open(os.path.join(PLUGIN, "config", "hook-mode.json")))
    check("the shipped qaGuard mode is block", shipped.get("qaGuard"), "block")

    # --- Cursor: anchor ------------------------------------------------------------------------------------------
    cur_env = {"CURSOR_PLUGIN_ROOT": PLUGIN}
    cur = project("cursor-live", artifacts=[(WF, artifact(session="cursor-has-no-session"))], anchor={"type": "QA", "wf": WF})
    res = run_guard(read_payload(cur, session=None), cur_env)
    check("cursor: an anchor naming an unfinished QA artifact denies a denied read", verdict(res), "deny")
    check("cursor: the planning phase comes from the artifact", verdict(run_guard(read_payload(cur, tool="Write", ti={"file_path": "src/a.py"}, session=None), cur_env)), "deny")
    check("claude: a Cursor anchor is ignored without CURSOR_PLUGIN_ROOT (session matching only)", verdict(run_guard(read_payload(cur, session="other-session"))), "allow")
    check("cursor: no anchor file is allowed", verdict(run_guard(read_payload(project("cursor-none", artifacts=[(WF, artifact())]), session=None), cur_env)), "allow")
    check("cursor: the Claude session scan is not used under Cursor", verdict(run_guard(read_payload(project("cursor-scan", artifacts=[(WF, artifact())]), session=SID), cur_env)), "allow")
    check("cursor: an anchor naming a non-QA workflow is allowed", verdict(run_guard(read_payload(project("cursor-build", artifacts=[(WF, artifact(wtype="BUILD"))], anchor={"type": "QA", "wf": WF}), session=None), cur_env)), "allow")
    check("cursor: a non-QA anchor type is allowed", verdict(run_guard(read_payload(project("cursor-type", artifacts=[(WF, artifact())], anchor={"type": "BUILD", "wf": WF}), session=None), cur_env)), "allow")
    check("cursor: an anchor whose artifact is missing is allowed", verdict(run_guard(read_payload(project("cursor-missing", anchor={"type": "QA", "wf": WF}), session=None), cur_env)), "allow")
    fin = project("cursor-fin", artifacts=[(WF, artifact())], events={WF: ["memory_finalized"]}, anchor={"type": "QA", "wf": WF})
    check("cursor: an anchor naming a finished workflow is allowed", verdict(run_guard(read_payload(fin, session=None), cur_env)), "allow")
    check("cursor: an anchor wf that tries to leave the workflows folder is allowed", verdict(run_guard(read_payload(project("cursor-trav", artifacts=[(WF, artifact())], anchor={"type": "QA", "wf": "../../x"}), session=None), cur_env)), "allow")
    bad = project("cursor-corrupt", artifacts=[(WF, artifact())], anchor="{oops")
    res = run_guard(read_payload(bad, session=None), cur_env)
    check("cursor: a corrupt anchor never engages and logs qa_guard_skipped", (verdict(res), [(e["event"], e.get("reason")) for e in log_events(bad)]), ("allow", [("qa_guard_skipped", "corrupt-anchor")]))
    nocwd = project("cursor-nocwd", artifacts=[(WF, artifact())], anchor={"type": "QA", "wf": WF})
    check("cursor: a payload without cwd falls back to CLAUDE_PROJECT_DIR", verdict(run_guard(read_payload(nocwd, session=None, cwd=False), dict(cur_env, CLAUDE_PROJECT_DIR=nocwd))), "deny")
    check("claude: a payload without cwd falls back to CLAUDE_PROJECT_DIR", verdict(run_guard(read_payload(root, cwd=False), {"CLAUDE_PROJECT_DIR": root})), "deny")
    sub = os.path.join(root, "calc")
    os.makedirs(sub)
    check("claude: a cwd below the project root still finds the project", verdict(run_guard(dict(read_payload(root, ti={"file_path": "../secret/notes.md"}), cwd=sub))), "deny")

    # --- the H10 hunt: surfaced silent failures ------------------------------------------------------------------
    unk = project("claude-unknown-phase", artifacts=[(WF, artifact(phase="qa-future"))])
    res = run_guard(read_payload(unk, tool="Write", ti={"file_path": "src/a.py"}))
    check("H5 claude: an unknown phase fails closed for a write", (verdict(res), "not a known QA phase" in res[1]["permissionDecisionReason"]), ("deny", True))
    check("H5 claude: a missing phase_cursor fails closed for a write", verdict(run_guard(read_payload(project("claude-nophase", artifacts=[(WF, artifact(phase=None))]), tool="Write", ti={"file_path": "src/a.py"}))), "deny")
    mal = project("claude-malformed", artifacts=[(WF, artifact(constraints=["Denied reads: Denied reads: x — d", "Denied reads: secret/ — ok"]))])
    res = run_guard(read_payload(mal, ti={"file_path": "src/a.py"}))
    check("M5 claude: a malformed Denied reads entry still allows an unrelated read", verdict(res), "allow")
    check("M5 claude: the malformed entry is logged as qa_guard_skipped", [(e["event"], e.get("reason"), e.get("wf")) for e in log_events(mal)], [("qa_guard_skipped", "denied-reads-malformed", WF)])
    check("M5 claude: a clean run logs nothing for an allowed read", log_events(project("claude-clean", artifacts=[(WF, artifact())])), [])
    mal2 = project("claude-malformed-deny", artifacts=[(WF, artifact(constraints=["Denied reads: Denied reads: x — d", "Denied reads: secret/ — ok"]))])
    res = run_guard(read_payload(mal2))
    check("M5 claude: a denied read still denies and logs both events", (verdict(res), sorted(e["event"] for e in log_events(mal2))), ("deny", ["qa_guard_denied", "qa_guard_skipped"]))
    miss = project("cursor-dangling", anchor={"type": "QA", "wf": WF})
    check("M3 cursor: an anchor naming a missing artifact allows and logs anchor-dangling", (verdict(run_guard(read_payload(miss, session=None), cur_env)), [(e["event"], e.get("reason")) for e in log_events(miss)]), ("allow", [("qa_guard_skipped", "anchor-dangling")]))
    trav = project("cursor-badwf", artifacts=[(WF, artifact())], anchor={"type": "QA", "wf": "../../x"})
    check("M3 cursor: an anchor with an invalid wf allows and logs anchor-bad-wf", (verdict(run_guard(read_payload(trav, session=None), cur_env)), [(e["event"], e.get("reason")) for e in log_events(trav)]), ("allow", [("qa_guard_skipped", "anchor-bad-wf")]))
    check("M3 cursor: no anchor still writes nothing", log_events(project("cursor-noanchor", artifacts=[(WF, artifact())])), [])

    # --- the adapter end to end (Cursor payload shape, no unknown flag) ------------------------------------------
    def adapter(project_root, tool="Read", ti=None, flags=None):
        cursor_payload = {"event": "preToolUse", "toolName": tool, "toolInput": ti if ti is not None else {"file_path": "secret/notes.md"}, "cwd": project_root}
        cmd = [sys.executable, ADAPTER, GUARD, "--tool", tool, "--event", "PreToolUse"] + (flags or [])
        env = env_for({"CURSOR_PROJECT_ROOT": project_root})
        return subprocess.run(cmd, input=json.dumps(cursor_payload), capture_output=True, text=True, env=env)
    p = adapter(cur)
    direct = run_guard(read_payload(cur, session=None), cur_env)
    check("adapter: a denied read exits 2", p.returncode, 2)
    check("adapter: stderr is the guard's reason", p.stderr.strip(), direct[1]["permissionDecisionReason"])
    check("adapter: the guard was reached with no unknown flag (no argparse usage error)", "usage:" in p.stderr, False)
    p = adapter(cur, ti={"file_path": "src/a.py"})
    check("adapter: an allowed read exits 0 with no output", (p.returncode, p.stdout, p.stderr), (0, "", ""))
    p = adapter(project("adapter-none", artifacts=[(WF, artifact())]))
    check("adapter: with no anchor the same read exits 0", p.returncode, 0)
    p = adapter(cur, tool="Bash", ti={"command": "cat secret/notes.md"})
    check("adapter: a denied Bash read exits 2", p.returncode, 2)

    # --- registrations -------------------------------------------------------------------------------------------
    cursor_hooks = json.load(open(os.path.join(PLUGIN, "hooks.json")))
    entries = [e["command"] for e in cursor_hooks["hooks"]["preToolUse"] if "craftflow_qa_guard.py" in e["command"]]
    tools_seen = []
    flags_ok = True
    for command in entries:
        words = shlex.split(command)
        after = words[words.index([w for w in words if w.endswith("craftflow_qa_guard.py")][0]) + 1:]
        flags_ok = flags_ok and after[0::2] == ["--tool", "--event"] and after[3] == "PreToolUse"
        tools_seen.append(after[1])
    check("cursor hooks.json registers the guard for Read, Edit/Write and Bash", sorted(tools_seen), ["Bash", "Edit,Write", "Read"])
    check("cursor hooks.json guard entries pass only --tool and --event, with the canonical event", flags_ok, True)
    check("cursor hooks.json routes the guard through the adapter", all("craftflow_cursor_adapter.py" in c for c in entries), True)
    claude_hooks = json.load(open(os.path.join(PLUGIN, "hooks", "hooks.json")))
    claude_entries = [h for group in claude_hooks["hooks"]["PreToolUse"] for h in group["hooks"] if "craftflow_qa_guard.py" in h["command"]]
    matchers = [g["matcher"] for g in claude_hooks["hooks"]["PreToolUse"] if any("craftflow_qa_guard.py" in h["command"] for h in g["hooks"])]
    check("claude hooks.json registers one guard entry", len(claude_entries), 1)
    check("claude hooks.json matcher covers every guarded tool", matchers, ["Read|Grep|Glob|Edit|Write|MultiEdit|NotebookEdit|Bash|PowerShell"])

    # --- host detection stays in step with the shared helper -----------------------------------------------------
    sys.path.insert(0, os.path.join(PLUGIN, "scripts"))
    spec = importlib.util.spec_from_file_location("craftflow_hooklib", os.path.join(PLUGIN, "scripts", "craftflow_hooklib.py"))
    hooklib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hooklib)
    guard_spec = importlib.util.spec_from_file_location("craftflow_qa_guard", GUARD)
    guard_mod = importlib.util.module_from_spec(guard_spec)
    guard_spec.loader.exec_module(guard_mod)
    for env in ({}, {"CURSOR_PLUGIN_ROOT": ""}, {"CURSOR_PLUGIN_ROOT": "/x"}):
        check("host detection matches hooklib.is_cursor_host for %r" % env, guard_mod.is_cursor_host(env), hooklib.is_cursor_host(env))

    # --- latency: disengaged path ---------------------------------------------------------------------------------
    # ADR-0075: disengaged, the guard imports only json/os/re/sys/time (plus the small payload normalizer), so it costs
    # about as much as a bare interpreter. Two checks hold that line without timing the interpreter itself, which is
    # what flaked on the shared NAS runners (two runners on one 4-core box; the p95 of 40 runs is the 3rd-worst sample):
    #   1. imports, deterministic: what the guard imports beyond a stdlib-only interpreter is pinned. This is the
    #      regression that ate the old p95 headroom (#136 and #144 pulled in pathlib, typing and shlex).
    #   2. own cost, timed: the guard and a stdlib-only baseline run interleaved after a warm-up, and the median of the
    #      paired differences must stay within 10 ms x scale. A load spike hits both runs of a pair and cancels out.
    scale = max(float(os.environ.get("CRAFTFLOW_TIMING_BUDGET_SCALE", "1") or "1"), 1.0)
    fill = project("timing", artifacts=[("wf-fill-%03d" % i, artifact(wf="wf-fill-%03d" % i, wtype="BUILD", session="x")) for i in range(100)])
    for i in range(3):
        make_project(fill, artifacts=[("wf-qa-x%d" % i, artifact(wf="wf-qa-x%d" % i, session="someone-else"))])
    payload = json.dumps(read_payload(fill))
    guard_cmd = [sys.executable, GUARD]
    baseline = [sys.executable, "-c", "import json, os, re, sys, time; sys.stdin.buffer.read()"]

    def imported(cmd):
        p = subprocess.run([cmd[0], "-X", "importtime"] + cmd[1:], input=payload, capture_output=True, text=True, env=env_for())
        return {line.rsplit("|", 1)[1].strip() for line in p.stderr.splitlines() if line.startswith("import time:") and "|" in line}

    extra = sorted(imported(guard_cmd) - imported(baseline) - {"package", "__future__", "craftflow_host_payload"})
    check("timing: the disengaged guard imports nothing beyond the stdlib baseline", extra, [])

    def timed(cmd):
        t0 = time.perf_counter()
        subprocess.run(cmd, input=payload, capture_output=True, text=True, env=env_for())
        return (time.perf_counter() - t0) * 1000

    for _ in range(3):  # warm-up: .pyc writes and a cold page cache are not the guard's cost
        timed(guard_cmd)
        timed(baseline)
    guard_ms, base_ms = [], []
    for i in range(40):
        if i % 2:  # alternate the order so neither side always runs second
            base_ms.append(timed(baseline))
            guard_ms.append(timed(guard_cmd))
        else:
            guard_ms.append(timed(guard_cmd))
            base_ms.append(timed(baseline))
    own = sorted(g - b for g, b in zip(guard_ms, base_ms))[len(guard_ms) // 2]
    whole = sorted(guard_ms)
    print("INFO timing: guard median %.1f ms, p95 %.1f ms; stdlib baseline median %.1f ms"
          % (whole[len(whole) // 2], whole[int(len(whole) * 0.95) - 1], sorted(base_ms)[len(base_ms) // 2]))
    check("timing: disengaged own cost %.1f ms (median over the stdlib baseline) is within 10 ms x scale %.1f" % (own, scale),
          own <= 10 * scale, True)

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("PASS")
