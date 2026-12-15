#!/usr/bin/env python3
"""T1 (TRIAGE revival): the triage-agent write scope in `scripts/craftflow_triage_guard.py`, a sibling PreToolUse hook.

The triage-agent may Edit/Write/MultiEdit/NotebookEdit only under `.craftflow/triage/{uuid}/`; the router (no `agent_type`)
and every other agent are never decided by this hook. The Bash allow-list is pinned by test_triage_bash_scope.py, which
drives the same module. This file also pins the hook wiring (registered for Claude Code, a sibling of the pretooluse guard).

Run: python3 tests/fixtures/test_triage_guard.py   (non-zero exit on any FAIL)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
HOOK = PLUGIN_ROOT / "scripts" / "craftflow_triage_guard.py"
_passes = 0
_errors = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {detail}")
        print(f"  FAIL: {name}: {detail}")


def payload(project: Path, tool: str, path: str, agent_type="craftflow:triage-agent") -> dict:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    data = {"tool_name": tool, "cwd": str(project), "session_id": "0123abcd", "tool_input": {key: path, "content": "x"}}
    if agent_type is not None:
        data["agent_type"] = agent_type
    return data


def run_hook(project: Path, stdin: str):
    env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT), CLAUDE_PROJECT_DIR=str(project))
    res = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, env=env,
                         cwd=str(project), timeout=60)
    if not res.stdout.strip():
        return ("allow" if res.returncode == 0 else f"error rc={res.returncode}: {res.stderr}"), ""
    try:
        out = json.loads(res.stdout)["hookSpecificOutput"]
        return out["permissionDecision"], out["permissionDecisionReason"]
    except (ValueError, KeyError, TypeError):
        return "error:" + res.stdout, ""


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp) / "proj"
        (project / ".craftflow" / "state").mkdir(parents=True)
        (project / ".craftflow" / "triage" / "wf-1").mkdir(parents=True)
        (project / "src").mkdir()
        os.environ["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        os.environ["CLAUDE_PROJECT_DIR"] = str(project)
        import craftflow_triage_guard as guard

        def detail(tool, path, agent_type="craftflow:triage-agent"):
            data = payload(project, tool, path, agent_type)
            return guard._triage_write_detail(data, data["tool_input"])

        print("[write scope: allowed]")
        for tool, path in (("Write", ".craftflow/triage/wf-1/brief.md"), ("Write", str(project / ".craftflow/triage/wf-1/brief.md")),
                           ("Edit", ".craftflow/triage/wf-1/brief.md"), ("MultiEdit", ".craftflow/triage/wf-1/notes/a.md"),
                           ("NotebookEdit", ".craftflow/triage/wf-1/n.ipynb"), ("Write", "triage-agent.md")):
            agent = "craftflow:triage-agent" if path != "triage-agent.md" else None
            check(f"{tool} {path} is allowed" + ("" if agent else " for the router"), detail(tool, path, agent) is None,
                  repr(detail(tool, path, agent)))
        check("a bare `triage-agent` agent_type is the triage-agent too",
              detail("Write", "src/a.py", "triage-agent") is not None)

        print("[write scope: denied]")
        for path in ("src/a.py", ".out-of-scope/thing.md", ".craftflow/triage/brief.md", ".craftflow/triage/wf-1",
                     ".craftflow/state/progress.md", ".craftflow/triage/wf-1/../../../src/a.py", "/etc/passwd", ""):
            got = detail("Write", path)
            check(f"Write {path!r} is denied", bool(got), repr(got))
        link = project / ".craftflow" / "triage" / "wf-1" / "out"
        os.symlink(str(project / "src"), str(link))
        got = detail("Write", ".craftflow/triage/wf-1/out/a.py")
        check("a symlink out of the triage folder is denied (the target is resolved)", bool(got), repr(got))
        nocwd = {"tool_name": "Write", "agent_type": "craftflow:triage-agent", "tool_input": {"file_path": "brief.md"}}
        check("a relative path with no cwd is denied", bool(guard._triage_write_detail(nocwd, nocwd["tool_input"])))

        print("[never decides for others]")
        for agent in (None, "craftflow:component-builder", "craftflow:qa-harness-builder"):
            check(f"{agent or 'the router'} writing src/a.py is not decided here", detail("Write", "src/a.py", agent) is None)

        print("[fail closed]")
        real = guard._path_in_triage_scope

        def boom(*_a, **_k):
            raise RuntimeError("boom")

        guard._path_in_triage_scope = boom
        got = detail("Write", ".craftflow/triage/wf-1/brief.md")
        other = detail("Write", "src/a.py", None)
        guard._path_in_triage_scope = real
        check("a checker exception denies the triage-agent", bool(got) and "boom" in got, repr(got))
        check("a checker exception does not touch the router", other is None, repr(other))

        print("[the real hook]")
        verdict, reason = run_hook(project, json.dumps(payload(project, "Write", "src/a.py")))
        check("the hook denies an out-of-scope triage write and names the rule",
              verdict == "deny" and "triage-agent-write-scope" in reason and "src/a.py" in reason, f"{verdict} {reason!r}")
        verdict, _ = run_hook(project, json.dumps(payload(project, "Write", ".craftflow/triage/wf-1/brief.md")))
        check("the hook allows the brief", verdict == "allow", verdict)
        verdict, _ = run_hook(project, json.dumps(payload(project, "Write", "src/a.py", None)))
        check("the hook says nothing for the router", verdict == "allow", verdict)
        verdict, reason = run_hook(project, json.dumps({**payload(project, "Bash", ""), "tool_input": {"command": "git push"}}))
        check("the hook denies a triage-agent Bash write by the bash-scope rule", verdict == "deny" and "triage-agent-bash-scope" in reason,
              f"{verdict} {reason!r}")
        verdict, _ = run_hook(project, '{"agent_type": "craftflow:triage-agent", "tool_name": "Write", ')
        check("an unparsable payload that names the triage-agent denies", verdict == "deny", verdict)
        verdict, _ = run_hook(project, "not json")
        check("an unparsable payload that does not name it is left to the other guards", verdict == "allow", verdict)

        print("[wiring]")
        hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        cmds = [(entry.get("matcher"), h.get("command", "")) for entry in hooks["hooks"]["PreToolUse"] for h in entry["hooks"]]
        wired = [m for m, c in cmds if "craftflow_triage_guard.py" in c]
        check("registered once for Claude Code PreToolUse on every write tool, Bash and PowerShell",
              len(wired) == 1 and set(wired[0].split("|")) == {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell"}, str(wired))
        guard_src = (PLUGIN_ROOT / "scripts" / "craftflow_pretooluse_guard.py").read_text(encoding="utf-8")
        check("the frozen pretooluse guard carries no triage branch", "triage" not in guard_src)

    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
