#!/usr/bin/env python3
"""Tests for craftflow_stop_verify.py project config, `auto` command detection and the unchanged-tree skip.

Run: python3 tests/fixtures/test_craftflow_stop_verify_auto.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN_ROOT / "scripts" / "craftflow_stop_verify.py"

_passes = 0
_errors = []


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t"))


class Repo:
    def __init__(self, test_script="exit 0"):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        git(self.root, "init", "-q")
        (self.root / "package.json").write_text(json.dumps({"scripts": {"test": test_script}}))
        (self.root / "a.txt").write_text("a\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        # CI images may have no npm: a stand-in that runs the package.json test script keeps `npm test` real enough
        self.bin = self.root.parent / (self.root.name + "-bin")
        self.bin.mkdir()
        fake = self.bin / "npm"
        fake.write_text("#!/bin/sh\nexec sh -c \"$(" + sys.executable + " -c 'import json;print(json.load(open(\"package.json\"))[\"scripts\"][\"test\"])')\"\n")
        fake.chmod(0o755)

    def stop(self, **extra):
        payload = dict({"hook_event_name": "Stop", "cwd": str(self.root), "session_id": "s"}, **extra)
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root), PATH=str(self.bin) + os.pathsep + os.environ.get("PATH", ""))
        r = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(payload), capture_output=True, text=True,
                           env=env, timeout=60)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout) if r.stdout.strip() else None

    def enable(self, *args):
        r = subprocess.run([sys.executable, str(SCRIPT), "--enable", "--root", str(self.root), *args],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        return r.stdout

    def close(self):
        import shutil
        shutil.rmtree(self.bin, ignore_errors=True)
        self.tmp.cleanup()


def test_inert_without_project_file():
    r = Repo("exit 1")
    try:
        assert r.stop() is None
    finally:
        r.close()


def test_enable_auto_runs_detected_test_command_and_blocks_on_failure():
    r = Repo("echo 'Expected total 40, got 45' && exit 1")
    try:
        out = r.enable()
        assert "npm test" in out or "test" in out, out
        res = r.stop()
        assert res and res["decision"] == "block" and "Expected total 40, got 45" in res["reason"], res
    finally:
        r.close()


def test_passing_run_is_skipped_until_the_tree_changes():
    r = Repo("echo ran >> ran.log")
    try:
        r.enable()
        assert r.stop() is None
        (r.root / "ran.log").unlink()
        git(r.root, "status")
        assert r.stop() is None  # unchanged tree (ran.log is gone again): no second run
        assert not (r.root / "ran.log").exists()
        (r.root / "a.txt").write_text("changed\n")
        assert r.stop() is None
        assert (r.root / "ran.log").exists()  # the changed tree ran the command again
    finally:
        r.close()


def test_auto_without_a_detectable_command_stays_inert():
    r = Repo()
    try:
        (r.root / "package.json").unlink()
        git(r.root, "add", "-A")
        git(r.root, "commit", "-q", "-m", "x")
        r.enable()
        assert r.stop() is None
    finally:
        r.close()


def test_explicit_command_and_stop_hook_active():
    r = Repo()
    try:
        r.enable("--command", "echo boom >&2; exit 3")
        res = r.stop()
        assert res and "boom" in res["reason"] and "exit 3" in res["reason"], res
        assert r.stop(stop_hook_active=True) is None
    finally:
        r.close()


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
            print("  " + _errors[-1])
    print("\n%d passed, %d failed" % (_passes, len(_errors)))
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
