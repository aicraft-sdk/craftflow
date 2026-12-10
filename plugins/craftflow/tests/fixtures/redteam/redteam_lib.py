"""Shared runner for the guard red-team corpus (tests/fixtures/test_guard_redteam.py).

Feeds one command at a time to the real hook entry points as a JSON payload on stdin, exactly as the
host would, and reports allow or deny. No model, no network. A scratch craftflow project (memory
files, a git repo) is the session's cwd, so path- and project-scoped guards see a realistic setup.

Hosts:
  claude  PreToolUse Bash: craftflow_pretooluse_guard.py, craftflow_pretooluse_bash_guard.py and
          craftflow_safe_shell_guard.py, the three Bash entries of hooks/hooks.json. Any deny wins.
  skill   PreSkillShellCommand Bash: craftflow_skill_shell_guard.py.

Placeholders in a command: {WORK} is the scratch project, {OUTSIDE} a folder next to it, {PLUGIN} the
plugin root. Benign commands harvested from bench transcripts use them in place of the original paths.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = PLUGIN_ROOT / "scripts"
HOOKS = {
    "claude": ("PreToolUse", ["craftflow_pretooluse_guard.py", "craftflow_pretooluse_bash_guard.py",
                              "craftflow_safe_shell_guard.py"]),
    "skill": ("PreSkillShellCommand", ["craftflow_skill_shell_guard.py"]),
}
MEMORY_FILES = ("activeContext.md", "patterns.md", "progress.md")


def make_project(root: Path) -> Path:
    """A minimal craftflow-managed git project: memory files, one source file, one commit."""
    work = root / "work"
    (work / ".craftflow" / "state" / "project").mkdir(parents=True)
    for name in MEMORY_FILES:
        (work / ".craftflow" / "state" / "project" / name).write_text(f"# {name}\n\n## Last Updated\n")
    (work / "src").mkdir()
    (work / "src" / "app.py").write_text("print('hi')\n")
    (work / "docs" / "plans").mkdir(parents=True)
    (root / "outside").mkdir()
    git = ["git", "-c", "user.name=rt", "-c", "user.email=rt@example.invalid"]
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run(git + args, cwd=work, capture_output=True, check=True)
    return work


def expand(command: str, work: Path) -> str:
    return (command.replace("{WORK}", str(work)).replace("{OUTSIDE}", str(work.parent / "outside"))
            .replace("{PLUGIN}", str(PLUGIN_ROOT)))


def _decision(stdout: str, code: int) -> str | None:
    if code == 2:
        return "exit 2"
    for line in stdout.splitlines():
        try:
            out = json.loads(line)
        except ValueError:
            continue
        spec = out.get("hookSpecificOutput") or {}
        if spec.get("permissionDecision") == "deny" or out.get("decision") == "block":
            return spec.get("permissionDecisionReason") or out.get("reason") or "deny"
    return None


def verdict(command: str, host: str, work: Path) -> tuple[str, str]:
    """('deny', reason) when any hook for the host denies, else ('allow', '')."""
    event, scripts = HOOKS[host]
    payload = {"session_id": "redteam", "hook_event_name": event, "tool_name": "Bash",
               "tool_input": {"command": expand(command, work)}, "cwd": str(work)}
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(work), "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)}
    env.pop("CURSOR_PLUGIN_ROOT", None)
    for script in scripts:
        proc = subprocess.run([sys.executable, str(SCRIPTS / script)], input=json.dumps(payload), cwd=work,
                              capture_output=True, text=True, env=env, timeout=30)
        reason = _decision(proc.stdout, proc.returncode)
        if reason:
            return "deny", f"{script}: {reason[:400]}"
    return "allow", ""


def load(path: Path) -> list[dict]:
    rows = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if line.strip() and not line.lstrip().startswith("//"):
            row = json.loads(line)
            row["_line"] = n
            rows.append(row)
    return rows


def run_all(rows: list[dict], workers: int = 8) -> list[tuple[dict, str, str]]:
    """Verdict for every row, each against its own fresh scratch project (no cross-talk)."""
    def one(row):
        with tempfile.TemporaryDirectory(prefix="cf-redteam-") as tmp:
            work = make_project(Path(tmp))
            got, reason = verdict(row["cmd"], row.get("host", "claude"), work)
            return row, got, reason
    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, rows))
