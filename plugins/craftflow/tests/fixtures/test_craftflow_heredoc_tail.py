#!/usr/bin/env python3
"""Tests for the tail rule in craftflow_heredoc_data.py.

Text after the last quoted data-sink heredoc (`echo "exit $?"`, a multi-line
`git commit -m "..."`, `cd "$(mktemp -d)"`) cannot turn an earlier body into
shell, because bash has read every body before it reads that text. It is kept
in the scan text and checked by the guard as usual. Text before or between
bodies still has to pass the strict line rule.

Run: python3 tests/fixtures/test_craftflow_heredoc_tail.py
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

hd = importlib.import_module("craftflow_heredoc_data")

RM = "rm " + "-rf /"
FENCE = "`" * 3
COMMIT = "git commit -q -F - <<'EOF'\nFix slugify (casefold, NFKD can't decompose)\nEOF\n"
README = "cat > README.md <<'EOF'\n# todo\n\n" + FENCE + "\npython3 -m todo add \"Buy milk\"\n" + FENCE + "\n\"Today\" is $TODO_TODAY.\nEOF\n"

# Shapes from the 2026-12-08 step 3 and step 4 benchmark transcripts that the guard denied
# only because of quotes or `$(`/`$?` after the last body.
TAIL_ALLOWED = [
    COMMIT + "git log --oneline -1; python3 \"C:/Project/x/craftflow_direct_lane.py\" log --workflow DEBUG --outcome done",
    README + "python3 -m pytest -q 2>&1 | tail -2\ncd \"$(mktemp -d)\" && export TODO_FILE=$PWD/t.json\n"
    "python3 -m todo add X --due 2026-13-01; echo \"exit $?\"\npython3 -m todo list; echo \"--- overdue\"",
    "cat > progress.md <<'EOF'\n# Progress (it's done)\nEOF\ncd ../../.. && git add src && git commit -q -m \"Add wrap helper\n\n"
    "Validates like clamp.\" && git log --oneline -2",
]

# Still not stripped: unsafe text before a body, or between two bodies.
NOT_STRIPPED = [
    # Simple one-line quoted words are allowed (PR 124); quotes bash expands or that span lines are not.
    ("quote before first body", "echo \"a$x\"\ncat > f <<'EOF'\nit's\nEOF"),
    ("subst before first body", "cd \"$(mktemp -d)\" && cat > f <<'EOF'\nx\nEOF"),
    ("quote between bodies", "cat > a <<'EOF'\nx\nEOF\necho $'a'\ncat > b <<'EOF'\ny\nEOF"),
    ("unquoted heredoc in tail", "cat > a <<'EOF'\nx\nEOF\necho \"a\"\ncat <<EOF\n$(" + RM + ")\nEOF"),
]

# The guard still checks the tail.
TAIL_DENIED = [
    COMMIT + "echo \"a\"; " + RM,
    COMMIT + "eval \"" + RM + "\"",
    COMMIT + "bash -c \"" + RM + "\"",
    COMMIT + "echo \"unterminated",
]

_passes = 0
_errors: list = []


def ok() -> None:
    global _passes
    _passes += 1


def fail(name: str, msg: str) -> None:
    _errors.append(name + ": " + msg)


def run_guard(command: str) -> bool:
    payload = {"tool_name": "Bash", "cwd": tempfile.gettempdir(), "tool_input": {"command": command}}
    env = {**os.environ, "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)}
    result = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_safe_shell_guard.py")],
                            input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)
    return '"permissionDecision": "deny"' in result.stdout or '"permissionDecision":"deny"' in result.stdout


def test_tail_is_kept_and_allowed() -> None:
    for idx, cmd in enumerate(TAIL_ALLOWED):
        got = hd.strip_data_sink_heredocs(cmd)
        if got is None:
            fail("tail_kept_" + str(idx), "not stripped")
            continue
        scan, bodies = got
        last_line = cmd.rstrip("\n").split("\n")[-1]
        if last_line not in scan or any(body in scan for body in bodies if body.strip()):
            fail("tail_kept_" + str(idx), "scan text must hold the tail and no body: " + repr(scan))
        elif run_guard(cmd):
            fail("tail_allowed_" + str(idx), "guard denied " + repr(cmd[:80]))
        else:
            ok()


def test_unsafe_text_before_or_between_bodies_is_not_stripped() -> None:
    for name, cmd in NOT_STRIPPED:
        if hd.strip_data_sink_heredocs(cmd) is None:
            ok()
        else:
            fail("not_stripped", name)


def test_guard_still_checks_the_tail() -> None:
    for idx, cmd in enumerate(TAIL_DENIED):
        if run_guard(cmd):
            ok()
        else:
            fail("tail_denied_" + str(idx), "guard allowed " + repr(cmd[-60:]))


def test_bash_never_runs_a_body_before_a_tail() -> None:
    bash = shutil.which("bash")
    if bash is None:
        ok()
        return
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        stub = root / "bin"
        stub.mkdir()
        marker = root / "ran"
        (stub / "rm").write_text("#!/bin/sh\ntouch " + str(marker) + "\n")
        (stub / "rm").chmod(0o755)
        cmd = "cat > out.txt <<'EOF'\n" + RM + "\n$(" + RM + ")\nEOF\necho \"done $?\""
        if hd.strip_data_sink_heredocs(cmd) is None:
            fail("bash_oracle", "the oracle command must be stripped")
            return
        env = {**os.environ, "PATH": str(stub) + os.pathsep + os.environ.get("PATH", "")}
        subprocess.run([bash, "-c", cmd], cwd=tmp, env=env, capture_output=True, timeout=30)
        if marker.exists():
            fail("bash_oracle", "bash ran a body line")
        else:
            ok()


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for test in tests:
        try:
            test()
        except Exception as exc:  # the harness reports every failure
            fail(test.__name__, type(exc).__name__ + ": " + str(exc) + "\n" + traceback.format_exc(limit=3))
    if _errors:
        for err in _errors:
            print(err, file=sys.stderr)
        print("FAIL (" + str(_passes) + " passed, " + str(len(_errors)) + " failed)", file=sys.stderr)
        return 1
    print("OK (" + str(_passes) + " passed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
