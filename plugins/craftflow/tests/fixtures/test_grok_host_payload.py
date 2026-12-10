#!/usr/bin/env python3
"""Grok Build payloads reach the guards under Claude Code names (craftflow_host_payload.py).

Run: python3 tests/fixtures/test_grok_host_payload.py
(a) normalize() maps Grok's tool names and path/contents keys, keeps the host name, and leaves Claude Code payloads
    untouched;
(b) end to end, the protected-write guards deny Grok-shaped writes to a memory file (search_replace with file_path,
    write with path/contents, run_terminal_command with a redirect) exactly as they deny the Claude Code shapes;
(c) the QA and triage guards, which parse stdin themselves, import the normalizer.
"""

import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
normalize = importlib.import_module("craftflow_host_payload").normalize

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


def test_normalize() -> None:
    out = normalize(
        {
            "tool_name": "write",
            "tool_input": {"path": "a.md", "contents": "x"},
            "hook_event_name": "PreToolUse",
        }
    )
    check(
        "write -> Write with file_path/content",
        out["tool_name"] == "Write"
        and out["tool_input"]["file_path"] == "a.md"
        and out["tool_input"]["content"] == "x"
        and out["host_tool_name"] == "write",
        json.dumps(out),
    )
    out = normalize(
        {
            "toolName": "search_replace",
            "toolInput": {"file_path": "b.md", "old_string": "a", "new_string": "b"},
        }
    )
    check(
        "camelCase-only search_replace -> Edit",
        out["tool_name"] == "Edit" and out["tool_input"]["file_path"] == "b.md",
        json.dumps(out),
    )
    out = normalize(
        {"tool_name": "run_terminal_command", "tool_input": {"command": "ls"}}
    )
    check(
        "run_terminal_command -> Bash",
        out["tool_name"] == "Bash" and out["tool_input"] == {"command": "ls"},
    )
    out = normalize(
        {
            "tool_name": "StrReplace",
            "tool_input": {"path": "c.md", "file_path": "keep.md"},
        }
    )
    check(
        "an existing file_path is never overwritten",
        out["tool_input"]["file_path"] == "keep.md",
    )
    claude = {"tool_name": "Edit", "tool_input": {"file_path": "d.md"}}
    check("Claude Code payload unchanged", normalize(claude) is claude)
    check(
        "unknown tool unchanged",
        normalize({"tool_name": "mcp__x"}) == {"tool_name": "mcp__x"},
    )
    check("non-dict passes through", normalize([1]) == [1])


def run_guard(script: str, project: Path, payload: dict) -> str:
    env = dict(
        os.environ, CLAUDE_PROJECT_DIR=str(project), CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT)
    )
    env.pop("CURSOR_PLUGIN_ROOT", None)
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / script)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=project,
        env=env,
        timeout=60,
    )
    try:
        return (
            json.loads(r.stdout or "{}")
            .get("hookSpecificOutput", {})
            .get("permissionDecision", "")
        )
    except ValueError:
        return "unparsed: " + r.stdout[:200]


def test_guards_deny_grok_shapes() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        mem_dir = project / ".craftflow" / "state" / "project"
        mem_dir.mkdir(parents=True)
        target = mem_dir / "patterns.md"
        target.write_text("# Patterns\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=project, check=False)
        rel = ".craftflow/state/project/" + "patterns.md"
        common = {
            "hook_event_name": "PreToolUse",
            "cwd": str(project),
            "session_id": "grok-test",
        }
        cases = (
            (
                "search_replace file_path",
                "craftflow_pretooluse_guard.py",
                {
                    "tool_name": "search_replace",
                    "tool_input": {
                        "file_path": str(target),
                        "old_string": "#",
                        "new_string": "##",
                    },
                },
            ),
            (
                "write path/contents",
                "craftflow_pretooluse_guard.py",
                {"tool_name": "write", "tool_input": {"path": rel, "contents": "x"}},
            ),
            (
                "run_terminal_command redirect",
                "craftflow_pretooluse_guard.py",
                {
                    "tool_name": "run_terminal_command",
                    "tool_input": {"command": "echo x " + ">>" + " " + rel},
                },
            ),
        )
        for name, script, payload in cases:
            decision = run_guard(script, project, dict(common, **payload))
            check(
                f"guard denies Grok {name}",
                decision == "deny",
                decision or "no decision",
            )
        decision = run_guard(
            "craftflow_pretooluse_guard.py",
            project,
            dict(
                common,
                tool_name="Edit",
                tool_input={
                    "file_path": str(target),
                    "old_string": "#",
                    "new_string": "##",
                },
            ),
        )
        check(
            "guard still denies the Claude Code Edit shape",
            decision == "deny",
            decision or "no decision",
        )
        decision = run_guard(
            "craftflow_pretooluse_guard.py",
            project,
            dict(
                common,
                tool_name="write",
                tool_input={"path": "notes.md", "contents": "x"},
            ),
        )
        check("Grok write to an ordinary file is allowed", decision != "deny", decision)


def test_self_parsing_guards_import() -> None:
    for script in ("craftflow_qa_guard.py", "craftflow_triage_guard.py"):
        text = (SCRIPTS / script).read_text(encoding="utf-8")
        check(f"{script} normalizes its payload", "normalize_host_payload(" in text)
        r = subprocess.run(
            [sys.executable, str(SCRIPTS / script)],
            input="{}",
            capture_output=True,
            text=True,
            timeout=60,
        )
        check(
            f"{script} still runs on an empty payload",
            r.returncode == 0,
            r.stderr[-300:],
        )


def run_install(
    home: Path, project: Path, path_dir: Path
) -> subprocess.CompletedProcess:
    env = dict(
        os.environ,
        HOME=str(home),
        PATH=f"{path_dir}{os.pathsep}{os.environ['PATH']}",
        HTTPS_PROXY="http://127.0.0.1:9",
        https_proxy="http://127.0.0.1:9",
    )
    env.pop("CRAFTFLOW_CURSOR_PERMISSIONS", None)
    return subprocess.run(
        ["bash", str(PLUGIN_ROOT / "install-cursor.sh")],
        input="n\n",
        capture_output=True,
        text=True,
        cwd=project,
        env=env,
        timeout=300,
    )


def test_install_rerun_with_copies() -> None:
    """Git Bash on Windows copies instead of linking: a re-run refreshes its own copies instead of backing them up."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        home, project, shim = root / "home", root / "project", root / "shim"
        for d in (home, project, shim):
            d.mkdir()
        fake_ln = shim / "ln"
        fake_ln.write_text(
            "#!/bin/sh\n# behave like MSYS ln -s without symlink support: copy\n"
            'if [ "$1" = "-s" ]; then shift; fi\nif [ "$1" = "-sfn" ]; then shift; fi\n'
            'exec cp -R "$1" "$2"\n',
            encoding="utf-8",
        )
        fake_ln.chmod(0o755)
        first = run_install(home, project, shim)
        second = run_install(home, project, shim)
        skills = home / ".cursor" / "skills"
        backups = (
            sorted(p.name for p in skills.glob("*.stale-backup-*"))
            if skills.exists()
            else []
        )
        check(
            "installer succeeds twice with copying ln",
            first.returncode == 0 and second.returncode == 0,
            (first.stderr + second.stderr)[-400:],
        )
        check(
            "copied skill is marked as ours",
            (skills / "cursor-router" / ".craftflow-copy").is_file(),
        )
        check("re-run leaves no stale-backup copies", not backups, str(backups))
        check(
            "re-run refreshes the copy",
            "refreshed" in second.stdout,
            second.stdout[-400:],
        )
        check(
            "plugin-root copy refreshed, not left as is",
            (home / ".cursor" / "craftflow" / ".craftflow-copy").is_file()
            and "is not a link; left as is" not in second.stderr,
            second.stderr[-300:],
        )


if __name__ == "__main__":
    test_normalize()
    test_guards_deny_grok_shapes()
    test_self_parsing_guards_import()
    if os.name != "nt":
        test_install_rerun_with_copies()
    print(f"\nResults: {_passes} passed, {len(_errors)} failed")
    for e in _errors:
        print(e)
    sys.exit(1 if _errors else 0)
