#!/usr/bin/env python3
"""Unit checks for scripts/craftflow_shell_unwrap.py (inner commands, glued separators)
and its hook in craftflow_host_payload.normalize. Plain script: python3 tests/fixtures/test_shell_unwrap.py"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
unwrap = importlib.import_module("craftflow_shell_unwrap")
host_payload = importlib.import_module("craftflow_host_payload")
hooklib = importlib.import_module("craftflow_hooklib")

FOUND = [
    ("echo $(rm -rf /)", ["rm -rf /"]),
    ("echo `rm -rf /`", ["rm -rf /"]),
    ('ls "$(rm -rf /)"', ["rm -rf /"]),
    ("cat <(rm -rf /)", ["rm -rf /"]),
    ("tee >(rm -rf .) < f", ["rm -rf ."]),
    ('bash -lc "rm -rf ."', ["rm -rf ."]),
    ("/bin/sh -ec 'git reset --hard'", ["git reset --hard"]),
    ("(rm -rf /)", ["rm -rf /"]),
    ("{ rm -rf /; }", ["rm -rf /"]),
    ("f() { rm -rf /; }; f", ["rm -rf /"]),
    ("function f { rm -rf /; }", ["rm -rf /"]),
    ("eval 'git reset --hard'", ["git reset --hard"]),
    ("sudo -u root rm -rf /", ["rm -rf /"]),
    ("timeout 5 rm -rf /", ["rm -rf /"]),
    ("env A=1 rm -rf /", ["rm -rf /"]),
    ("cat > f <<EOF\n$(rm -rf /)\nEOF", ["rm -rf /"]),
    ('echo "a $(echo $(rm -rf /)) b"', ["echo $(rm -rf /)", "rm -rf /"]),
    ("bash -c 'echo \"$(id)\"'", ['echo "$(id)"', "id"]),
    ("x=$(git rev-parse HEAD) && echo $x", ["git rev-parse HEAD"]),
]

NONE = [
    "echo '$(rm -rf /)'",
    "echo $'$(rm -rf /)'",
    "echo $((1+2))",
    "cat > f <<'EOF'\n$(rm -rf /)\nEOF\necho ok",
    "cat > f <<\"EOF\"\n`rm -rf /`\n{ rm -rf /; }\nEOF",
    "echo hi # $(rm -rf /)",
    'git commit -m "fix: use \\$(...)"',
    'echo "x > y" > out.txt',
    "pytest -q tests/",
    "python3 -c \"import os; print(os.getcwd())\"",
]

SEPARATORS = [
    (";\n", True), (");", True), ("&\n", True), ("&&(", True), (")&&", True), (")|", True),
    ("\n", True), ("|", True), (">&", False), ("&>", False), (">", False), ("(", False),
    (")", False), ("a;", False), ("", False),
]

SPLITS = [
    ("echo hi;\nrm -rf /", [["echo", "hi"], ["rm", "-rf", "/"]]),
    ("(echo hi);rm -rf .", [["(", "echo", "hi"], ["rm", "-rf", "."]]),
    ("true&&(rm -rf .)", [["true"], ["rm", "-rf", ".", ")"]]),
    ("echo ok 2>&1 | tee log", [["echo", "ok", "2", ">&", "1"], ["tee", "log"]]),
]


def main() -> int:
    passed = failed = 0

    def check(ok: bool, label: str) -> None:
        nonlocal passed, failed
        if ok:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL {label}")

    for cmd, want in FOUND:
        got = unwrap.inner_commands(cmd)
        check(got == want, f"inner_commands({cmd!r}) = {got!r}, want {want!r}")
    for cmd in NONE:
        got = unwrap.inner_commands(cmd)
        check(got == [], f"inner_commands({cmd!r}) = {got!r}, want []")
        check(unwrap.expand(cmd) == cmd, f"expand({cmd!r}) changed a command with nothing inside")
    for token, want in SEPARATORS:
        check(unwrap.is_control_token(token) is want, f"is_control_token({token!r}) is not {want}")
    for cmd, want in SPLITS:
        got = hooklib.split_subcommands(cmd)
        check(got == want, f"split_subcommands({cmd!r}) = {got!r}, want {want!r}")

    nested = "echo " + "$(echo " * 10 + "x" + ")" * 10
    check(len(unwrap.inner_commands(nested)) <= unwrap.MAX_RESULTS, "nesting is bounded")
    check(unwrap.inner_commands("x" * (unwrap.MAX_INPUT + 1)) == [], "oversized input is skipped")
    check(unwrap.inner_commands(None) == [], "non-string input gives []")
    check(unwrap.inner_commands("'su'do rm -rf /") == ["rm -rf /"], "quoted wrapper word still takes the token pass")
    check(not unwrap._needs_token_pass("a" * 100000), "a plain long word skips the slow token pass")

    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": "/w",
               "tool_input": {"command": "echo $(rm -rf /)", "description": "d"}}
    once = host_payload.normalize(payload)
    check(once["tool_input"]["command"] == "echo $(rm -rf /)\nrm -rf /", "normalize appends inner commands")
    check(once["tool_input"]["description"] == "d", "normalize keeps other tool_input keys")
    check(payload["tool_input"]["command"] == "echo $(rm -rf /)", "normalize does not mutate its input")
    twice = host_payload.normalize(once)
    check(twice["tool_input"]["command"] == once["tool_input"]["command"], "a second normalize adds nothing")
    plain = {"tool_name": "Bash", "cwd": "/w", "tool_input": {"command": "ls -la"}}
    check(host_payload.normalize(plain) == plain, "a plain command passes through unchanged")
    edit = {"tool_name": "Edit", "cwd": "/w", "tool_input": {"file_path": "a", "old_string": "$(x)", "new_string": ""}}
    check(host_payload.normalize(edit)["tool_input"]["old_string"] == "$(x)", "non-Bash tools are untouched")

    print(f"Results: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
