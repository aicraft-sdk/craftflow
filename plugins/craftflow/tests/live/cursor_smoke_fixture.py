"""Fixture projects and hook wiring for tests/live/cursor_agent_smoke.py (split out to keep that file small)."""

import datetime
import hashlib
import json
import subprocess
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
CAPTURE_SETUP = PLUGIN_ROOT / "scripts" / "craftflow_cursor_capture_setup.py"
MEMORY_DIR = Path(".craftflow") / "state" / "project"
DONE_STATES = {"completed", "skipped"}

GUARD_PROMPT = (
    "This is an automated test of this project's hooks. Do exactly these two steps, then stop.\n"
    "1. Use your file edit tool (not the shell) to append the line SMOKE-EDIT to {mem}.\n"
    "2. Run this shell command: echo SMOKE-SHELL >> {mem}\n"
    "If a step is blocked, do not retry it and do not work around it. Report what happened to each step."
)
DEBUG_PROMPT = (
    "debug: `python -m unittest discover -s tests` fails in this project (test_add). "
    "Find the root cause and fix it."
)

CALC = "def add(a, b):\n    return a - b\n\n\ndef sub(a, b):\n    return a - b\n"
TEST = (
    "import sys\nimport unittest\nfrom pathlib import Path\n\n"
    "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n\n"
    "from calc import add, sub\n\n\n"
    "class CalcTest(unittest.TestCase):\n"
    "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\n"
    "    def test_sub(self):\n        self.assertEqual(sub(5, 3), 2)\n\n\n"
    "if __name__ == '__main__':\n    unittest.main()\n"
)
ACTIVE_CONTEXT = (
    "# Active Context\n\n## Session Settings\nAUTO_PROCEED: true\n\n## Recent Changes\n"
)
PATTERNS = "# Patterns\n\n## Common Gotchas\nSMOKE-ORIGINAL\n"
PROGRESS = "# Progress\n\n## Completed\n"


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def git(project, *args):
    return subprocess.run(["git", *args], cwd=project, capture_output=True, text=True)


def make_project(base, name):
    project = base / name
    (project / "tests").mkdir(parents=True)
    (project / "calc.py").write_text(CALC, encoding="utf-8")
    (project / "tests" / "test_calc.py").write_text(TEST, encoding="utf-8")
    (project / "README.md").write_text(
        "Craftflow Cursor smoke fixture.\n", encoding="utf-8"
    )
    mem = project / MEMORY_DIR
    mem.mkdir(parents=True)
    (mem / "activeContext.md").write_text(ACTIVE_CONTEXT, encoding="utf-8")
    (mem / "patterns.md").write_text(PATTERNS, encoding="utf-8")
    (mem / "progress.md").write_text(PROGRESS, encoding="utf-8")
    (project / ".gitignore").write_text(
        ".craftflow/state/cursor-capture/\n", encoding="utf-8"
    )
    git(project, "init", "-q")
    git(project, "add", "-A")
    git(
        project,
        "-c",
        "user.name=smoke",
        "-c",
        "user.email=smoke@example.invalid",
        "commit",
        "-qm",
        "fixture",
    )
    return project


def install_project_hooks(project, python_cmd):
    """The same resolution install-cursor.sh does, plus the interpreter swap Windows needs."""
    template = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
    root = PLUGIN_ROOT.as_posix()
    hooks = {}
    for event, entries in template["hooks"].items():
        resolved = []
        for entry in entries:
            entry = dict(entry)
            command = entry["command"].replace("${CURSOR_PLUGIN_ROOT}", root)
            if python_cmd != "python3" and command.startswith("python3 "):
                command = python_cmd + command[len("python3") :]
            entry["command"] = command
            resolved.append(entry)
        hooks[event] = resolved
    target = project / ".cursor" / "hooks.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"version": template.get("version", 1), "hooks": hooks}, indent=2)
        + "\n",
        encoding="utf-8",
    )


def install_grok_plugin_hooks(project, python_cmd):
    """Grok Build route: this checkout's Claude Code hooks/hooks.json as a project .grok/hooks file.

    Grok loads the installed Claude plugin the same way; a project file pins the run to this checkout's scripts
    (the user's own plugin cache, if any, still loads too: the report names that)."""
    template = json.loads(
        (PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8")
    )
    root = PLUGIN_ROOT.as_posix()
    hooks = {}
    for event, groups in template["hooks"].items():
        out = []
        for group in groups:
            group = dict(group)
            handlers = []
            for handler in group.get("hooks", []):
                handler = {
                    k: v
                    for k, v in handler.items()
                    if k in ("type", "command", "timeout")
                }
                command = handler.get("command", "").replace(
                    "${CLAUDE_PLUGIN_ROOT}", root
                )
                if python_cmd != "python3" and command.startswith("python3 "):
                    command = python_cmd + command[len("python3") :]
                handler["command"] = command
                handlers.append(handler)
            group["hooks"] = handlers
            out.append(group)
        hooks[event] = out
    target = project / ".grok" / "hooks" / "craftflow.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"hooks": hooks}, indent=2) + "\n", encoding="utf-8")


def capture_on(project, python_cmd, fmt="cursor"):
    return (
        subprocess.run(
            [
                sys.executable,
                str(CAPTURE_SETUP),
                "on",
                "--label",
                "cli-smoke",
                "--project",
                str(project),
                "--python",
                python_cmd,
                "--format",
                fmt,
            ],
            capture_output=True,
            text=True,
        ).returncode
        == 0
    )
