#!/usr/bin/env python3
"""Cursor host gaps, second Cursor Cloud Agent report (2026-12-09).

Run: python3 tests/fixtures/test_cursor_host_gaps.py
(a) cursor-router and its routes reference name files as `{CF}/...`, never the ai-craft monorepo path, and say how
    to resolve `{CF}`; install-cursor.sh links `~/.cursor/craftflow` to the plugin root;
(b) the adapter maps Cursor's `Shell` tool to `Bash`, so the Bash guards fire on Cursor;
(c) the stop hook sends an unattended agent back to an open workflow once, and stays quiet otherwise;
(d) the Cursor hooks template runs memory-protect-restore after edits, subagent stops and stops.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import importlib
import time
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
decide = importlib.import_module("craftflow_cursor_stop_resume").decide

MONOREPO = "tools/craftflow-plugin/plugins/craftflow/"
WF = "wf-20261209-134800-c8f4a2b1"

_passes = 0
_errors: list = []


def check(name: str, cond: bool, reason: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {reason}")
        print(f"  FAIL: {name}: {reason}")


def test_paths() -> None:
    router = (PLUGIN_ROOT / "skills" / "cursor-router" / "SKILL.md").read_text(encoding="utf-8")
    routes = (PLUGIN_ROOT / "skills" / "cursor-router" / "references" / "routes.md").read_text(encoding="utf-8")
    # one hit stays on purpose: § 1's fallback to a Conductor workspace copy, under the workspace root
    check("cursor-router has no monorepo-only path", router.count(MONOREPO) == 1
          and f"read the workspace copy `{MONOREPO}skills/<skill>/SKILL.md`" in router, f"{router.count(MONOREPO)} hits")
    check("routes.md has no monorepo-only path", MONOREPO not in routes, f"{routes.count(MONOREPO)} hits")
    check("agent briefs use {CF}", "`{CF}/agents/integration-verifier.md`" in router)
    head = router[: router.find("## Agent File Paths")]
    check("{CF} is defined before first use", "`{CF}` is the craftflow plugin root" in head
          and "~/.cursor/craftflow" in head and "tools/craftflow-plugin/plugins/craftflow" in head)


def test_install_link() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        env = dict(os.environ, HOME=str(home), HTTPS_PROXY="http://127.0.0.1:9", https_proxy="http://127.0.0.1:9")
        for k in ("CURSOR_RULES_DIR", "CURSOR_SKILLS_DIR", "CURSOR_HOME", "CURSOR_CRAFTFLOW_LINK"):
            env.pop(k, None)
        r = subprocess.run(["bash", str(PLUGIN_ROOT / "install-cursor.sh")], input="", capture_output=True, text=True,
                           timeout=120, env=env, cwd=str(home))
        link = home / ".cursor" / "craftflow"
        ok = link.is_symlink() and link.resolve() == PLUGIN_ROOT.resolve() and (link / "agents" / "planner.md").is_file()
        check("install-cursor links ~/.cursor/craftflow to the plugin root", ok, f"exit {r.returncode}: {r.stderr[-300:]}")
        r2 = subprocess.run(["bash", str(PLUGIN_ROOT / "install-cursor.sh")], input="", capture_output=True, text=True,
                            timeout=120, env=env, cwd=str(home))
        check("re-run keeps the link", r2.returncode == 0 and link.is_symlink(), r2.stderr[-300:])


def _adapter(script: str, payload: dict, root: Path, tool: str = "", event: str = "PreToolUse"):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), CURSOR_PROJECT_ROOT=str(root))
    args = [sys.executable, str(SCRIPTS / "craftflow_cursor_adapter.py"), str(SCRIPTS / script), "--event", event]
    if tool:
        args += ["--tool", tool]
    return subprocess.run(args, input=json.dumps(payload), capture_output=True, text=True, env=env, cwd=root, timeout=60)


def test_shell_alias() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        bad = {"tool_name": "Shell", "tool_input": {"command": "rm -rf / --no-preserve-root"}, "cwd": str(root)}
        r = _adapter("craftflow_safe_shell_guard.py", bad, root, tool="Bash")
        check("Cursor Shell call reaches the Bash safe-shell guard and is blocked", r.returncode == 2,
              f"rc={r.returncode} err={r.stderr[-300:]!r}")
        fine = {"tool_name": "Shell", "tool_input": {"command": "git status"}, "cwd": str(root)}
        r = _adapter("craftflow_safe_shell_guard.py", fine, root, tool="Bash")
        check("harmless Cursor Shell call passes", r.returncode == 0, f"rc={r.returncode} err={r.stderr[-300:]!r}")


def test_edit_alias() -> None:
    """Cursor's edit tool (StrReplace, path) must reach the Edit/Write memory guard, not be filtered out."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        mem = root / ".craftflow" / "state" / "project"
        mem.mkdir(parents=True)
        (mem / "patterns.md").write_text("# patterns\n", encoding="utf-8")
        target = str(mem / "patterns.md")
        for tool_input in ({"file_path": target, "old_string": "x", "new_string": "y"}, {"path": target}):
            bad = {"tool_name": "StrReplace", "tool_input": tool_input, "cwd": str(root)}
            r = _adapter("craftflow_pretooluse_guard.py", bad, root, tool="Edit,Write")
            denied = r.returncode == 2 or '"deny"' in r.stdout
            check("Cursor StrReplace on a memory file is denied (%s)" % sorted(tool_input)[0], denied,
                  f"rc={r.returncode} out={r.stdout[-300:]!r} err={r.stderr[-300:]!r}")
        # Cursor's real Shell payload: no top-level cwd, tool_input.cwd "" (Cursor 3.33 capture, 2026-12-10).
        shell = {"tool_name": "Shell", "tool_input": {"command": "echo X >> .craftflow/state/project/patterns.md",
                                                      "cwd": ""}, "workspace_roots": [str(root)]}
        r = _adapter("craftflow_pretooluse_guard.py", shell, root, tool="Bash")
        check("Cursor Shell redirect to a memory file without a payload cwd is denied",
              r.returncode == 2 or '"deny"' in r.stdout, f"rc={r.returncode} out={r.stdout[-300:]!r}")
        fine = {"tool_name": "StrReplace", "tool_input": {"file_path": str(root / "calc.py")}, "cwd": str(root)}
        r = _adapter("craftflow_pretooluse_guard.py", fine, root, tool="Edit,Write")
        check("Cursor StrReplace on an ordinary file passes", r.returncode == 0 and '"deny"' not in r.stdout,
              f"rc={r.returncode} out={r.stdout[-300:]!r}")


def _project(tmp: Path, status: dict, auto: bool = True, completed: bool = False, **extra) -> Path:
    state = tmp / ".craftflow" / "state"
    (state / "project").mkdir(parents=True, exist_ok=True)
    (state / "workflows").mkdir(exist_ok=True)
    wf = {"wf": WF, "type": "BUILD", "phases": list(status), "status": status, "pending_gate": None,
          "pending_skill_approval": None}
    wf.update(extra)
    (state / "cursor-wf.json").write_text(json.dumps(wf), encoding="utf-8")
    settings = "AUTO_PROCEED: true" if auto else "AUTO_PROCEED: false"
    (state / "project" / "activeContext.md").write_text(f"# ctx\n\n## Session Settings\n{settings}\n\n## Decisions\n",
                                                        encoding="utf-8")
    events = '{"event":"workflow_started"}\n' + ('{"event":"workflow_completed"}\n' if completed else "")
    (state / "workflows" / f"{WF}.events.jsonl").write_text(events, encoding="utf-8")
    return tmp


def test_stop_resume() -> None:
    open_chain = {"component-builder": "completed", "integration-verifier": "pending"}
    done_chain = {"component-builder": "completed", "integration-verifier": "completed"}
    with tempfile.TemporaryDirectory() as t:
        msg = decide({"status": "completed", "loop_count": 0}, _project(Path(t), open_chain))
        check("open phase -> followup naming it", bool(msg) and WF in msg and "integration-verifier" in msg, repr(msg))
    with tempfile.TemporaryDirectory() as t:
        msg = decide({}, _project(Path(t), done_chain))
        check("phases done, no workflow_completed -> finalize followup", bool(msg) and "§ 8" in msg, repr(msg))
    with tempfile.TemporaryDirectory() as t:
        check("finalized workflow -> quiet", decide({}, _project(Path(t), done_chain, completed=True)) is None)
    with tempfile.TemporaryDirectory() as t:
        check("second stop of the turn -> quiet", decide({"loop_count": 1}, _project(Path(t), open_chain)) is None)
    with tempfile.TemporaryDirectory() as t:
        check("aborted turn -> quiet", decide({"status": "aborted"}, _project(Path(t), open_chain)) is None)
    with tempfile.TemporaryDirectory() as t:
        check("interactive (no AUTO_PROCEED) -> quiet", decide({}, _project(Path(t), open_chain, auto=False)) is None)
    with tempfile.TemporaryDirectory() as t:
        check("pending_gate waits on a person -> quiet",
              decide({}, _project(Path(t), open_chain, pending_gate="phase_integration-verifier_failed")) is None)
    with tempfile.TemporaryDirectory() as t:
        stopped = {"component-builder": "failed", "integration-verifier": "pending"}
        msg = decide({}, _project(Path(t), stopped))
        check("stopped chain (c) is not resumed, only finalized", bool(msg) and "§ 8 Memory Finalization has not run" in msg,
              repr(msg))
    with tempfile.TemporaryDirectory() as t:
        root = _project(Path(t), open_chain)
        check("stale anchor (over 24h) -> quiet", decide({}, root, now=time.time() + 25 * 3600) is None)
    with tempfile.TemporaryDirectory() as t:
        check("no cursor-wf.json -> quiet", decide({}, Path(t)) is None)
    with tempfile.TemporaryDirectory() as t:
        root = _project(Path(t), open_chain)
        r = _adapter("craftflow_cursor_stop_resume.py", {"status": "completed", "loop_count": 0}, root, event="Stop")
        try:
            out = json.loads(r.stdout)
        except ValueError:
            out = {}
        check("adapter emits Cursor's followup_message JSON", r.returncode == 0 and WF in out.get("followup_message", ""),
              f"rc={r.returncode} out={r.stdout!r}")


def test_hooks_template() -> None:
    hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))["hooks"]

    def wired(event: str, script: str) -> bool:
        return any(script in e.get("command", "") for e in hooks.get(event, []))

    for event in ("afterFileEdit", "subagentStop", "stop"):
        check(f"memory-protect-restore on {event}", wired(event, "craftflow_memory_protect_restore.py"))
    check("stop-resume on stop", wired("stop", "craftflow_cursor_stop_resume.py"))


if __name__ == "__main__":
    test_paths()
    test_install_link()
    test_shell_alias()
    test_edit_alias()
    test_stop_resume()
    test_hooks_template()
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for e in _errors:
        print(e)
    sys.exit(1 if _errors else 0)
