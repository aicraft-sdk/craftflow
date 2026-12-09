#!/usr/bin/env python3
"""Cursor workflows close after a retry, a denied memory write or a compact (Cursor Cloud Agent report, 2026-12-08).

Run: python3 tests/fixtures/test_cursor_workflow_close.py
(a) the shipped hooks deny a Cursor project/*.md write without the `.memory-finalize` permit and allow it with one,
    and never deny cursor-wf.json; (b) cursor-router § 8 sets and clears that permit in standalone shell calls and
    closes the workflow when a memory write is still denied; (c) § 6 restarts the chain on a failed verifier retry and
    names the router as the only cursor-wf.json writer; (d) the always-on Cursor rule resumes an open workflow after a
    compact, before any commit or PR.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
CURSOR = (PLUGIN_ROOT / "skills" / "cursor-router" / "SKILL.md").read_text(encoding="utf-8")
RULE = (PLUGIN_ROOT / "rules" / "craftflow-router.mdc").read_text(encoding="utf-8")
WF = "wf-20261208-215900-7f2e9a1b"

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


def section(text: str, start: str, end: str) -> str:
    a = text.find(start)
    b = text.find(end, a + 1)
    return text[a:b] if a != -1 and b != -1 else ""


def cursor_write(root: Path, target: Path) -> int:
    """Run the Cursor-wired Edit/Write guard (adapter + pretooluse guard, as hooks.json does) on one Write."""
    payload = {"toolName": "Write", "toolInput": {"file_path": str(target), "content": "# y\n"}, "cwd": str(root)}
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "craftflow_cursor_adapter.py"), str(SCRIPTS / "craftflow_pretooluse_guard.py"),
         "--tool", "Edit,Write", "--event", "PreToolUse"],
        input=json.dumps(payload), capture_output=True, text=True, env=env, cwd=root, timeout=60,
    )
    return r.returncode


def test_hook_permit() -> None:
    mode = json.loads((PLUGIN_ROOT / "config" / "hook-mode.json").read_text(encoding="utf-8"))
    check("shipped memoryWrites is block (why Cursor writes were denied)", mode.get("memoryWrites") == "block",
          f"memoryWrites={mode.get('memoryWrites')!r}")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        state = root / ".craftflow" / "state"
        (state / "project").mkdir(parents=True)
        (state / "workflows").mkdir()
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (state / "project" / "patterns.md").write_text("# x\n", encoding="utf-8")
        check("project/patterns.md denied without permit", cursor_write(root, state / "project" / "patterns.md") == 2)
        check("cursor-wf.json never memory-guarded", cursor_write(root, state / "cursor-wf.json") == 0)
        (state / ".memory-finalize").write_text(WF, encoding="utf-8")
        check("project/patterns.md allowed with permit", cursor_write(root, state / "project" / "patterns.md") == 0)
        (state / "workflows" / WF).mkdir()
        (state / "workflows" / WF / "activeContext.md").write_text("# x\n", encoding="utf-8")
        check("workflow-tier activeContext.md allowed with this workflow's permit",
              cursor_write(root, state / "workflows" / WF / "activeContext.md") == 0)


def test_section8() -> None:
    s8 = section(CURSOR, "\n## 8. Memory Finalization", "\n## 9.")
    check("§ 8 found", bool(s8))
    set_line = "printf '%s' '{wf_id}' > .craftflow/state/.memory-finalize"
    clear_line = "rm -f .craftflow/state/.memory-finalize"
    check("§ 8 sets the permit", set_line in s8)
    check("§ 8 clears the permit", clear_line in s8)
    check("permit set comes before the first memory write", 0 <= s8.find(set_line) < s8.find("project/patterns.md"))
    check("permit clear comes after the workflow_completed event", s8.find("workflow_completed") < s8.find(clear_line))
    check("permit calls are standalone", "own shell call" in s8)
    check("denied write still closes the workflow", '"memory_finalize": "partial: {file} denied"' in s8 and "steps 7 to 9" in s8)
    check("step 7 writes cursor-wf.json too", "{wf_id}.json and cursor-wf.json" in s8)
    stale = "the `.memory-finalize` permit-token guard"
    check("§ 5 v2 list no longer says the permit is skipped", stale not in CURSOR, "stale permit-skip claim still present")


def test_retry() -> None:
    s6 = section(CURSOR, "### Resolution (Step 5", "\n## 7.")
    check("verifier retry restarts the chain", "Retry of a failed `integration-verifier` in BUILD/DEBUG" in s6
          and '"pending"' in s6 and "`cursor = 0`" in s6)
    check("router is the only cursor-wf.json writer", "Only the router writes `cursor-wf.json`" in " ".join(s6.split()))


def test_unattended_retry() -> None:
    """Retry once, then stop (David, 2026-12-09): Cursor under AUTO_PROCEED, Claude Code at the remediation cap."""
    fails = " ".join(section(CURSOR, "### When a phase fails", "### Non-matching reply").split())
    check("Cursor AUTO_PROCEED answers retry itself once", "under `AUTO_PROCEED: true` answer (a) yourself once per phase" in fails)
    check("Cursor never auto-skips", "(never (b))" in fails)
    check("Cursor second failure stops without a PR", "take (c) without asking: end BLOCKED and open no PR" in fails)
    rem = " ".join((PLUGIN_ROOT / "skills" / "craftflow-router" / "references" / "remediation-and-research.md")
                   .read_text(encoding="utf-8").split())
    check("Claude Code cap stops cleanly on a non-interactive host",
          'on a non-interactive host, per `_shared/route-advisory.md` "Non-interactive detection", ask nothing' in rem
          and "open no PR" in rem)


def test_compact() -> None:
    s3 = section(CURSOR, "\n## 3. Workflow Preparation", "\n## 4.")
    check("§ 3 resume covers a compact", "compact" in s3 and "before any commit" in " ".join(s3.split()))
    flat = " ".join(RULE.split())
    check("always-on rule has the Active Workflow section", "## Active Workflow (also after a context summary)" in RULE)
    check("always-on rule reads cursor-wf.json before any action", "Before ANY action" in flat and "cursor-wf.json" in flat)
    check("always-on rule blocks commit/PR until § 8", "commit, push, branch rename or PR" in flat and "§ 8 Memory Finalization" in flat)


if __name__ == "__main__":
    test_hook_permit()
    test_section8()
    test_retry()
    test_unattended_retry()
    test_compact()
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for e in _errors:
        print(e)
    sys.exit(1 if _errors else 0)
