#!/usr/bin/env python3
"""Tests for craftflow_direct_lane.py (DIRECT lane log, scope check and report) and the lane's router wiring.

Run: python3 tests/fixtures/test_craftflow_direct_lane.py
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

dl = importlib.import_module("craftflow_direct_lane")

_passes = 0
_errors: list = []


def ok(name: str) -> None:
    global _passes
    _passes += 1


def fail(name: str, msg: str) -> None:
    _errors.append(name + ": " + msg)


def run(args: list, cwd: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(cwd)}
    return subprocess.run([sys.executable, str(SCRIPTS / "craftflow_direct_lane.py"), *args], cwd=str(cwd), env=env,
                          capture_output=True, text=True, timeout=30)


def git_repo() -> Path:
    root = Path(tempfile.mkdtemp())
    for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True)
    return root


def test_is_source() -> None:
    source = ["src/a.py", "lib/b.js", "app/c.ts", "Makefile"]
    not_source = ["tests/test_a.py", "test/a.test.js", "src/a_test.go", "src/b.spec.ts", "README.md", "docs/x.py",
                  "package-lock.json", "pnpm-lock.yaml", ".craftflow/state/x.log", "pkg/__tests__/a.js", "test_b.py"]
    for path in source:
        if not dl.is_source(path):
            fail("is_source", path + " should count")
    for path in not_source:
        if dl.is_source(path):
            fail("is_source", path + " should not count")
    ok("is_source")


def test_scope_counts_tracked_and_untracked() -> None:
    root = git_repo()
    (root / "src" / "a.py").write_text("x = 2\n")
    (root / "src" / "b.py").write_text("y = 1\n")
    (root / "tests").mkdir()
    (root / "tests" / "test_b.py").write_text("def test(): pass\n")
    got = dl.scope_result(dl.changed_paths(root), 3)
    if got["source_files"] != ["src/a.py", "src/b.py"] or not got["within"]:
        fail("scope", repr(got))
    result = run(["scope", "--max-files", "1"], root)
    if result.returncode != 1 or "outgrew" not in result.stdout:
        fail("scope-cli", "want exit 1 over the limit: " + repr((result.returncode, result.stdout)))
    result = run(["scope", "--json"], root)
    if result.returncode != 0 or json.loads(result.stdout)["count"] != 2:
        fail("scope-cli", "want exit 0 within the limit: " + repr((result.returncode, result.stdout)))
    ok("scope")


def test_scope_outside_git_is_a_usage_error() -> None:
    result = run(["scope"], Path(tempfile.mkdtemp()))
    if result.returncode != 2:
        fail("scope-nogit", "want exit 2, got " + repr((result.returncode, result.stderr)))
    ok("scope-nogit")


def test_log_and_report_round_trip() -> None:
    root = Path(tempfile.mkdtemp())
    for args in (["--workflow", "BUILD", "--outcome", "start"], ["--workflow", "BUILD", "--outcome", "done"],
                 ["--workflow", "DEBUG", "--outcome", "start"],
                 ["--workflow", "DEBUG", "--outcome", "escalated", "--reason", "scope grew to 5 files"]):
        result = run(["log", *args], root)
        if result.returncode != 0 or "not logged" in result.stdout:
            fail("log", repr((result.returncode, result.stdout, result.stderr)))
    log = root / ".craftflow" / "state" / "craftflow-hook-events.log"
    rows = dl.read_rows(log)
    if len(rows) != 5 or rows[0].get("event") != "route_lane" or rows[0].get("lane") != "direct":
        fail("log", "rows: " + repr(rows[:1]))
    report = json.loads(run(["report", "--json", "--log", str(log)], root).stdout)
    want = {"BUILD/done": 1, "BUILD/start": 1, "DEBUG/escalated": 1, "DEBUG/start": 1}
    if report["by_workflow_outcome"] != want or report["escalation_rate"] != 0.5:
        fail("report", repr(report))
    if report["escalation_reasons"] != {"scope grew to 5 files": 1}:
        fail("report", repr(report["escalation_reasons"]))
    ok("log-report")


def test_done_logs_a_stage_b_shadow_row() -> None:
    root = git_repo()
    run(["log", "--workflow", "BUILD", "--outcome", "start"], root)
    run(["log", "--workflow", "BUILD", "--outcome", "done"], root)
    log = root / ".craftflow" / "state" / "craftflow-hook-events.log"
    shadow = [r for r in dl.read_rows(log) if r.get("event") == "machine_shadow"]
    if len(shadow) != 1 or shadow[0].get("agree") is not True or not str(shadow[0].get("workflow")).startswith("direct:"):
        fail("shadow-done", repr(shadow))
    for n in range(5):  # the change outgrew the lane yet was reported done
        (root / "src" / f"f{n}.py").write_text("y = 2\n")
    run(["log", "--workflow", "BUILD", "--outcome", "done"], root)
    shadow = [r for r in dl.read_rows(log) if r.get("event") == "machine_shadow"]
    if [r.get("agree") for r in shadow] != [True, False] or shadow[0]["workflow"] == shadow[1]["workflow"]:
        fail("shadow-done", repr(shadow))
    run(["log", "--workflow", "BUILD", "--outcome", "escalated", "--reason", "x"], root)
    if len([r for r in dl.read_rows(log) if r.get("event") == "machine_shadow"]) != 2:
        fail("shadow-done", "escalated must not log a shadow row")
    ok("shadow-done")


def test_bad_arguments_are_rejected() -> None:
    root = Path(tempfile.mkdtemp())
    for args in (["log", "--workflow", "PLAN", "--outcome", "start"], ["log", "--workflow", "BUILD", "--outcome", "x"]):
        if run(args, root).returncode != 2:
            fail("args", "accepted " + repr(args))
    ok("args")


def test_router_wiring() -> None:
    protocol = (PLUGIN_ROOT / "skills" / "_shared" / "router-protocol.md").read_text(encoding="utf-8")
    route = (PLUGIN_ROOT / "skills" / "_shared" / "route-direct.md").read_text(encoding="utf-8")
    readmap = json.loads((PLUGIN_ROOT / "config" / "router-readmap.json").read_text(encoding="utf-8"))
    if "skills/_shared/route-direct.md" not in protocol:
        fail("wiring", "router-protocol.md does not point at route-direct.md")
    for needle in ("craftflow_direct_lane.py log", "craftflow_direct_lane.py scope", "craftflow_staged_files_check.py",
                   "-> DIRECT lane", "escalated"):
        if needle not in route:
            fail("wiring", "route-direct.md lacks " + repr(needle))
    entries = [e for e in readmap["files"] if e["file"] == "skills/_shared/route-direct.md"]
    if len(entries) != 1 or set(entries[0]["workflows"]) != {"BUILD", "DEBUG"}:
        fail("wiring", "readmap entry: " + repr(entries))
    ok("wiring")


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
