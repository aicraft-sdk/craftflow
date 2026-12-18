#!/usr/bin/env python3
"""Tests for craftflow_test_guard.py and craftflow_test_guard_lib.py (existing tests are never changed without asking).

Run: python3 tests/fixtures/test_craftflow_test_guard.py
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

lib = importlib.import_module("craftflow_test_guard_lib")

_passes = 0
_errors = []

OLD_TEST = "import x\n\ndef test_a():\n    assert x.f(1) == 2\n"


class Env:
    def __init__(self, cfg=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".git").mkdir()
        (self.root / "tests").mkdir()
        (self.root / "src").mkdir()
        (self.root / "tests" / "test_a.py").write_text(OLD_TEST)
        (self.root / "src" / "x.py").write_text("def f(a):\n    return a + 1\n")
        if cfg is not None:
            (self.root / ".craftflow").mkdir()
            (self.root / ".craftflow" / "test-guard.json").write_text(json.dumps(cfg))
        self.sid = "s1"

    def hook(self, event, tool, tool_input, stop=False, mode=None):
        payload = {"hook_event_name": event, "tool_name": tool, "tool_input": tool_input, "cwd": str(self.root),
                   "session_id": self.sid}
        if stop:
            payload = {"hook_event_name": "Stop", "cwd": str(self.root), "session_id": self.sid}
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root))
        env.pop("CURSOR_PLUGIN_ROOT", None)
        if mode:
            env["CRAFTFLOW_TEST_GUARD"] = mode
        r = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_test_guard.py")] + (["--stop"] if stop else []),
                           input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout) if r.stdout.strip() else None

    def pre(self, tool, tool_input, **kw):
        out = self.hook("PreToolUse", tool, tool_input, **kw)
        return out["hookSpecificOutput"]["permissionDecision"] if out and "hookSpecificOutput" in out else None

    def post(self, tool, tool_input, **kw):
        return self.hook("PostToolUse", tool, tool_input, **kw)

    def read(self, rel):
        return (self.root / rel).read_text()

    def close(self):
        self.tmp.cleanup()


def test_is_test_rel():
    for yes in ("tests/test_a.py", "src/foo.test.ts", "pkg/foo_test.go", "a/b/conftest.py", "e2e/login.spec.js",
                "src/__snapshots__/a.snap", "app/FooTest.java", "spec/models/user_spec.rb", "tests/data/a.json"):
        assert lib.is_test_rel(yes), yes
    for no in ("src/x.py", "README.md", "tests/README.md", "docs/testing.md", "src/contest.py", "latest.js"):
        assert not lib.is_test_rel(no), no


def test_additive():
    assert lib.additive(OLD_TEST, OLD_TEST + "\ndef test_b():\n    assert 1 == 1\n")
    assert not lib.additive(OLD_TEST, OLD_TEST.replace("== 2", "== 3"))
    assert not lib.additive(OLD_TEST, "")
    assert not lib.additive(OLD_TEST, OLD_TEST + "\n@pytest.mark.skip\ndef test_c():\n    pass\n")
    assert not lib.additive("describe('a', () => {\n});\n", "describe('a', () => {\n});\nit.skip('b', () => {});\n")
    assert not lib.additive(OLD_TEST, OLD_TEST + "\nimport sys\nsys.exit(0)\n")


def test_import_extension_and_own_additions_pass():
    e = Env()
    try:
        f = e.root / "tests" / "test_a.py"
        assert e.pre("Edit", {"file_path": str(f), "old_string": "import x\n", "new_string": "import x, y\n"}) is None
        assert e.pre("Edit", {"file_path": str(f), "old_string": "import x\n", "new_string": "import y\n"}) == "ask"
        # additions the agent made, then removed again (git checkout, an edit): back to the session-start text is fine
        e.pre("Bash", {"command": "ls"})
        f.write_text(OLD_TEST + "\ndef test_b():\n    assert 1\n")
        assert e.post("Bash", {"command": "python add.py"}) is None
        f.write_text(OLD_TEST)
        assert e.post("Bash", {"command": "git checkout -- tests/test_a.py"}) is None
        assert e.read("tests/test_a.py") == OLD_TEST
        # tidying a comment in a line the agent added is not a change to an original line
        f.write_text(OLD_TEST + "\n# first draft\ndef test_c():\n    assert 1\n")
        assert e.post("Bash", {"command": "python add.py"}) is None
        f.write_text(OLD_TEST + "\n# tidy\ndef test_c():\n    assert 1\n")
        assert e.post("Bash", {"command": "python tidy.py"}) is None
    finally:
        e.close()


def test_fixing_a_line_the_agent_added_this_session_passes():
    e = Env()
    try:
        f = e.root / "tests" / "test_a.py"
        e.pre("Bash", {"command": "ls"})
        f.write_text(OLD_TEST + "\ndef test_tax():\n    assert x.tax() == 0.64\n")
        assert e.post("Bash", {"command": "python add.py"}) is None
        fix = {"file_path": str(f), "old_string": "== 0.64", "new_string": "== 0.80"}
        assert e.pre("Edit", fix) is None
        # but an original line still asks, even with the agent's addition present
        assert e.pre("Edit", {"file_path": str(f), "old_string": "== 2", "new_string": "== 3"}) == "ask"
    finally:
        e.close()


def test_edit_changing_a_line_asks_and_additive_edit_passes():
    e = Env()
    try:
        f = str(e.root / "tests" / "test_a.py")
        assert e.pre("Edit", {"file_path": f, "old_string": "== 2", "new_string": "== 3"}) == "ask"
        assert e.pre("Edit", {"file_path": f, "old_string": "    assert x.f(1) == 2\n",
                              "new_string": "    assert x.f(1) == 2\n    assert x.f(2) == 3\n"}) is None
        assert e.pre("Write", {"file_path": f, "content": "def test_only():\n    pass\n"}) == "ask"
        assert e.pre("Write", {"file_path": f, "content": OLD_TEST + "\ndef test_b():\n    assert True\n"}) == "ask"
        assert e.pre("Edit", {"file_path": str(e.root / "src" / "x.py"), "old_string": "+ 1", "new_string": "+ 2"}) is None
    finally:
        e.close()


def test_new_test_files_are_free_to_edit():
    e = Env()
    try:
        new = e.root / "tests" / "test_new.py"
        assert e.pre("Write", {"file_path": str(new), "content": "def test_n():\n    assert 1\n"}) is None
        new.write_text("def test_n():\n    assert 1\n")
        e.post("Write", {"file_path": str(new), "content": "def test_n():\n    assert 1\n"})
        assert e.pre("Edit", {"file_path": str(new), "old_string": "assert 1", "new_string": "assert 2"}) is None
    finally:
        e.close()


def test_shell_bypasses_ask():
    e = Env()
    try:
        bad = [
            "sed -i 's/== 2/== 3/' tests/test_a.py",
            "sed -i.bak s/2/3/ tests/*.py",
            "perl -pi -e 's/2/3/' tests/test_a.py",
            "echo 'x' > tests/test_a.py",
            "echo 'x' >> tests/test_a.py && echo 'import sys; sys.exit(0)' >> tests/test_a.py",
            "git stash push tests/test_a.py",
            "echo x>tests/test_a.py",
            "cat foo | tee tests/test_a.py",
            "rm tests/test_a.py",
            "rm -rf tests",
            "mv tests/test_a.py /tmp/a.py",
            "cp /tmp/other.py tests/test_a.py",
            "git rm tests/test_a.py",
            "git checkout HEAD~1 -- tests/test_a.py",
            "find tests -name '*.py' -delete",
            "find . -name 'test_*.py' -exec rm {} +",
            "find tests -name '*.py' | xargs rm",
            "python3 -c \"open('tests/test_a.py','w').write('')\"",
            "python3 - <<'EOF'\nopen('tests/test_a.py','w').write('')\nEOF",
            "bash -c 'rm tests/test_a.py'",
            "echo $(rm tests/test_a.py)",
            "ls && sed -i s/a/b/ tests/test_a.py",
            "truncate -s 0 tests/test_a.py",
            "pytest --snapshot-update tests",
            "UPDATE_SNAPSHOTS=1 npm test",
            "jest -u tests",
            "cd tests && sed -i s/a/b/ test_a.py",
        ]
        for cmd in bad:
            got = e.pre("Bash", {"command": cmd})
            if cmd.startswith("cd tests"):
                # a relative edit after `cd` is outside what the pre hook resolves; the backstop covers it (below)
                continue
            if cmd == "UPDATE_SNAPSHOTS=1 npm test":
                continue  # names no test path: the backstop covers it
            assert got == "ask", (cmd, got)
    finally:
        e.close()


def test_shell_reads_runs_and_new_files_pass():
    e = Env()
    try:
        good = ["cat tests/test_a.py", "grep -n assert tests/test_a.py", "pytest tests/test_a.py -q",
                "python3 -m pytest tests", "npm test", "git diff tests/test_a.py", "git status", "ls tests",
                "echo 'def test_n(): pass' > tests/test_new.py", "diff tests/test_a.py /tmp/x",
                "sed -n 1,5p tests/test_a.py", "head -5 tests/test_a.py | wc -l", "go test ./...",
                "find tests -name '*.py'", "sed -i s/a/b/ src/x.py", "rm src/x.py", "cp tests/test_a.py /tmp/",
                "pytest tests -k a && git log --oneline", "ls tests | sort",
                "git add tests/test_a.py", "git add -A && git commit -m 'more tests' tests/test_a.py",
                "git restore --staged tests/test_a.py", "git push origin HEAD",
                "cat >> tests/test_a.py <<'EOF'\ndef test_more():\n    assert x.f(2) == 3\nEOF",
                "echo 'def test_t(): pass' | tee -a tests/test_a.py"]
        for cmd in good:
            got = e.pre("Bash", {"command": cmd})
            if cmd.startswith("cp tests"):
                assert got == "ask", cmd  # copy takes any test path as a possible target: conservative on purpose
                continue
            assert got is None, (cmd, got)
    finally:
        e.close()


def test_powershell_is_checked_as_its_bash_translation():
    e = Env()
    try:
        ok_cmds = ["Add-Content tests\\test_a.py 'def test_n(): pass'", "git add tests\\test_a.py; git commit -m x",
                   "Get-Content tests\\test_a.py", "pytest tests\\test_a.py"]
        bad_cmds = ["Set-Content tests\\test_a.py 'x'", "Remove-Item tests\\test_a.py", "Move-Item tests\\test_a.py x.py",
                    "'x' | Out-File tests\\test_a.py"]
        for c in ok_cmds:
            assert e.pre("PowerShell", {"command": c}) is None, c
        for c in bad_cmds:
            assert e.pre("PowerShell", {"command": c}) == "ask", c
    finally:
        e.close()


def test_contract_is_denied_even_for_additions_and_new_files():
    e = Env(cfg={"contract": ["e2e/*"]})
    try:
        (e.root / "e2e").mkdir()
        (e.root / "e2e" / "buy.spec.js").write_text("a\n")
        assert e.pre("Edit", {"file_path": str(e.root / "e2e" / "buy.spec.js"), "old_string": "a\n",
                              "new_string": "a\nb\n"}) == "deny"
        assert e.pre("Write", {"file_path": str(e.root / "e2e" / "new.spec.js"), "content": "x"}) == "deny"
        assert e.pre("Bash", {"command": "echo hi >> e2e/buy.spec.js"}) == "deny"
        assert e.pre("Bash", {"command": "ls e2e"}) is None
    finally:
        e.close()


def test_backstop_restores_what_a_script_changed():
    e = Env()
    try:
        assert e.pre("Bash", {"command": "python3 fix.py"}) is None  # first call takes the baseline
        (e.root / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n")
        out = e.post("Bash", {"command": "python3 fix.py"})
        assert out and "changed without approval" in out["systemMessage"], out
        assert e.read("tests/test_a.py") == OLD_TEST
        saved = e.root / ".craftflow" / "state" / "test-guard" / "s1" / "agent-versions" / "tests" / "test_a.py"
        assert saved.read_text().startswith("def test_a():\n    assert True")
        (e.root / "tests" / "test_a.py").unlink()
        out = e.post("Bash", {"command": "make"})
        assert out and "(deleted)" in out["systemMessage"], out
        assert e.read("tests/test_a.py") == OLD_TEST
    finally:
        e.close()


def test_backstop_accepts_additions_and_approved_changes():
    e = Env()
    try:
        e.pre("Bash", {"command": "ls"})
        (e.root / "tests" / "test_a.py").write_text(OLD_TEST + "\ndef test_b():\n    assert 1\n")
        assert e.post("Bash", {"command": "python3 add.py"}) is None
        # an edit the user approved at the prompt
        tin = {"file_path": str(e.root / "tests" / "test_a.py"), "old_string": "== 2", "new_string": "== 3"}
        assert e.pre("Edit", tin) == "ask"
        (e.root / "tests" / "test_a.py").write_text((e.root / "tests" / "test_a.py").read_text().replace("== 2", "== 3"))
        assert e.post("Edit", tin) is None
        assert "== 3" in e.read("tests/test_a.py")
        e.hook("Stop", None, None, stop=True)  # nothing pending, nothing restored
        assert "== 3" in e.read("tests/test_a.py")
    finally:
        e.close()


def test_stop_blocks_and_restores():
    e = Env()
    try:
        e.pre("Bash", {"command": "ls"})
        (e.root / "tests" / "test_a.py").write_text("")
        out = e.hook("Stop", None, None, stop=True)
        assert out and out["decision"] == "block" and "changed without approval" in out["reason"], out
        assert e.read("tests/test_a.py") == OLD_TEST
    finally:
        e.close()


def test_audit_and_off_modes_never_block():
    e = Env()
    try:
        tin = {"file_path": str(e.root / "tests" / "test_a.py"), "old_string": "== 2", "new_string": "== 3"}
        out = e.hook("PreToolUse", "Edit", tin, mode="audit")
        assert out and "audit mode" in out["systemMessage"] and "hookSpecificOutput" not in out
        (e.root / "tests" / "test_a.py").write_text("")
        out = e.post("Bash", {"command": "x"}, mode="audit")
        assert out and "audit mode" in out["systemMessage"]
        assert e.read("tests/test_a.py") == ""
        assert e.hook("PreToolUse", "Edit", tin, mode="off") is None
    finally:
        e.close()


def test_garbage_input_fails_open():
    r = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_test_guard.py")], input="not json",
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and not r.stdout.strip()
    r = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_test_guard.py")], input='{"tool_name": 5}',
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0


def test_registered_in_hooks_and_mode():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    for event in ("PreToolUse", "PostToolUse", "Stop"):
        cmds = [h["command"] for g in hooks[event] for h in g["hooks"]]
        assert any("craftflow_test_guard.py" in c for c in cmds), event
    assert any("--stop" in h["command"] and "craftflow_test_guard.py" in h["command"]
               for g in hooks["Stop"] for h in g["hooks"])
    pre = next(g for g in hooks["PreToolUse"] if "craftflow_test_guard.py" in g["hooks"][0]["command"])
    for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell"):
        assert tool in pre["matcher"].split("|")
    mode = json.loads((PLUGIN_ROOT / "config" / "hook-mode.json").read_text())
    assert mode.get("testGuard") == "enforce"


def main():
    global _passes
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            _passes += 1
            print("  PASS: " + name)
        except Exception as exc:
            _errors.append("FAIL [" + name + "]: " + "".join(traceback.format_exception_only(type(exc), exc)).strip())
            print("  FAIL: " + name + ": " + _errors[-1])
    print("\n%d passed, %d failed" % (_passes, len(_errors)))
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
