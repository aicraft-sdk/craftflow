#!/usr/bin/env python3
"""Tests for the big-output guard (craftflow_big_output_guard.py, wired into
craftflow_pretooluse_guard.py on the Read and Bash matchers).

Run: python3 tests/fixtures/test_craftflow_big_output_guard.py
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

big = importlib.import_module("craftflow_big_output_guard")

_passes = 0
_failures: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global _passes
    if ok:
        _passes += 1
        print(f"PASS {name}")
    else:
        _failures.append(name)
        print(f"FAIL {name} {detail}")


def make_files(root: Path) -> tuple:
    big_file = root / "big.py"
    big_file.write_text("x = 1\n" * 4000)  # 24000 bytes
    small_file = root / "small.py"
    small_file.write_text("x = 1\n" * 100)
    edge = root / "edge.txt"
    edge.write_text("a" * big.BIG_OUTPUT_BYTES)  # exactly at the cap: allowed
    image = root / "shot.png"
    image.write_bytes(b"\x89PNG" + b"0" * 40000)
    return big_file, small_file, edge, image


def test_read_target(root: Path) -> None:
    big_file, small_file, edge, image = make_files(root)
    check("read: big full read is a target", big.read_target({"file_path": str(big_file)}) == (str(big_file), 24000))
    check("read: small file allowed", big.read_target({"file_path": str(small_file)}) is None)
    check("read: exactly at the cap allowed", big.read_target({"file_path": str(edge)}) is None)
    check("read: limit allows", big.read_target({"file_path": str(big_file), "limit": 200}) is None)
    check("read: offset allows", big.read_target({"file_path": str(big_file), "offset": 10}) is None)
    check("read: offset 0 still counts as ranged", big.read_target({"file_path": str(big_file), "offset": 0}) is None)
    check("read: image left to Read", big.read_target({"file_path": str(image)}) is None)
    check("read: missing file allowed", big.read_target({"file_path": str(root / "nope.py")}) is None)
    check("read: directory allowed", big.read_target({"file_path": str(root)}) is None)
    check("read: non-dict input allowed", big.read_target("x") is None)
    check("read: non-str path allowed", big.read_target({"file_path": 5}) is None)
    prose = PLUGIN_ROOT / "skills" / "some-skill" / "notes.md"
    check("read: a file under the plugin's own skills dir is not capped", big._own_skill_file(str(prose)))
    check("read: a file outside it still is", not big._own_skill_file(str(PLUGIN_ROOT / "scripts" / "notes.md")))
    check("read: a sibling dir named like skills is not exempt", not big._own_skill_file(str(PLUGIN_ROOT / "skills-extra" / "n.md")))


def test_bash_target(root: Path) -> None:
    make_files(root)
    cwd = str(root)
    deny = [
        ("cat big.py", "cat"),
        ("cat -n big.py", "cat"),
        ("/bin/cat big.py", "cat"),
        (f"cat {root / 'big.py'}", "cat"),
        ("cat 'big.py'", "cat"),
        ("tail -n +1 big.py", "tail"),
        ("tail -n+1 big.py", "tail"),
        ("tail +1 big.py", "tail"),
        ("tail --lines=+5 big.py", "tail"),
    ]
    for cmd, verb in deny:
        hit = big.bash_target(cmd, cwd)
        check(f"bash deny: {cmd}", hit is not None and hit[2] == verb and hit[1] == 24000, repr(hit))
    allow = [
        "cat small.py",
        "cat edge.txt",
        "cat big.py | head -50",
        "cat big.py > copy.py",
        "cat big.py small.py",
        "cat big.py; echo done",
        "cat big.py && echo ok",
        "cat $(echo big.py)",
        "cat",
        "cat -",
        "tail big.py",
        "tail -n 50 big.py",
        "tail -f big.py",
        "head -n 100000 big.py",
        "sed -n '1,50p' big.py",
        "less big.py",
        "cat 'unterminated",
        "cat missing.py",
        "cat big.py\necho hi",
    ]
    for cmd in allow:
        check(f"bash allow: {cmd!r}", big.bash_target(cmd, cwd) is None)
    check("bash: non-str command allowed", big.bash_target(5, cwd) is None)


def test_message() -> None:
    msg = big.deny_message("/x/big.py", 24000, "Read")
    check("message names ranged alternatives", all(s in msg for s in ("offset/limit", "sed -n", "Grep", "repeat the same call once")), msg)
    check("message names the size and cap", "23 KB" in msg and "16 KB" in msg, msg)


def run_guard(payload: dict, project: Path, plugin: Path = PLUGIN_ROOT) -> tuple:
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project), HOME=str(project), CLAUDE_PLUGIN_ROOT=str(plugin))
    r = subprocess.run(
        [sys.executable, str(plugin / "scripts" / "craftflow_pretooluse_guard.py")],
        input=json.dumps(payload), capture_output=True, text=True, cwd=str(project), env=env, timeout=60,
    )
    return r.returncode, r.stdout, r.stderr


def plugin_copy(tmp: Path, mode_value: str) -> Path:
    dst = tmp / f"plugin-{mode_value}"
    shutil.copytree(PLUGIN_ROOT / "scripts", dst / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(PLUGIN_ROOT / "config", dst / "config")
    modes = json.loads((dst / "config" / "hook-mode.json").read_text())
    modes["bigOutputGuard"] = mode_value
    (dst / "config" / "hook-mode.json").write_text(json.dumps(modes))
    return dst


def test_end_to_end(tmp: Path) -> None:
    project = tmp / "project"
    project.mkdir()
    big_file, small_file, _, _ = make_files(project)

    def read(path: Path, session: str, **extra) -> dict:
        return {"tool_name": "Read", "session_id": session, "cwd": str(project), "tool_input": {"file_path": str(path), **extra}}

    def bash(cmd: str, session: str) -> dict:
        return {"tool_name": "Bash", "session_id": session, "cwd": str(project), "tool_input": {"command": cmd}}

    rc, out, _ = run_guard(read(big_file, "s1"), project)
    check("e2e: big Read denied", rc == 0 and '"deny"' in out and "big-output guard" in out, out)
    rc, out, _ = run_guard(read(big_file, "s1"), project)
    check("e2e: the same Read repeated once is allowed", rc == 0 and out.strip() == "", out)
    rc, out, _ = run_guard(read(big_file, "s1"), project)
    check("e2e: and stays allowed afterwards", rc == 0 and out.strip() == "", out)
    rc, out, _ = run_guard(read(big_file, "s2"), project)
    check("e2e: another session is denied again", '"deny"' in out, out)
    rc, out, _ = run_guard(read(big_file, "s3", limit=100), project)
    check("e2e: ranged Read allowed", rc == 0 and out.strip() == "", out)
    rc, out, _ = run_guard(read(small_file, "s3"), project)
    check("e2e: small Read allowed", rc == 0 and out.strip() == "", out)
    rc, out, _ = run_guard(bash("cat big.py", "s4"), project)
    check("e2e: bare cat denied", '"deny"' in out and "bare `cat`" in out, out)
    rc, out, _ = run_guard(bash("cat big.py | head -20", "s4"), project)
    check("e2e: piped cat allowed", rc == 0 and out.strip() == "", out)
    log = project / ".craftflow" / "state" / "craftflow-hook-events.log"
    text = log.read_text() if log.exists() else ""
    check("e2e: denials and the repeat-allow are logged", '"big-output"' in text and "allow-repeat" in text, text[-400:])

    audit = plugin_copy(tmp, "audit")
    rc, out, _ = run_guard(read(big_file, "s5"), project, audit)
    check("e2e: audit mode allows", rc == 0 and out.strip() == "", out)
    off = plugin_copy(tmp, "off")
    rc, out, _ = run_guard(read(big_file, "s6"), project, off)
    check("e2e: off mode allows", rc == 0 and out.strip() == "", out)

    broken = plugin_copy(tmp, "block")
    (broken / "scripts" / "craftflow_big_output_guard.py").write_text("raise RuntimeError('broken')\n")
    rc, out, _ = run_guard(read(big_file, "s7"), project, broken)
    check("e2e: internal error fails open", rc == 0 and out.strip() == "", out)


def test_config() -> None:
    modes = json.loads((PLUGIN_ROOT / "config" / "hook-mode.json").read_text())
    check("hook-mode.json sets bigOutputGuard to block", modes.get("bigOutputGuard") == "block", repr(modes))


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        unit = tmp / "unit"
        unit.mkdir()
        test_read_target(unit)
        test_bash_target(unit)
        test_message()
        test_end_to_end(tmp)
    test_config()
    print(f"\nResults: {_passes} passed, {len(_failures)} failed")
    return 1 if _failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
