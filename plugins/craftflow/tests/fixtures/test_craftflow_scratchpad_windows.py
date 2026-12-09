#!/usr/bin/env python3
"""Windows layout of the session scratchpad grant (hooklib.session_scratchpad_dir).

On Windows Claude Code's scratchpad is %TEMP%\\claude\\<slug>\\<session_id>\\scratchpad,
where the slug turns ':', '\\', '/' and '.' into '-'. The 2026-12-09 benchmark on Windows
showed the write guard denying it (16 of 46 guard denials). The POSIX layout is covered
by craftflow_hook_unit_tests.py.

Run: python3 tests/fixtures/test_craftflow_scratchpad_windows.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import craftflow_hooklib as hooklib

SID = "8690997f-048c-4c14-9a2f-57d48a848933"
CWD = PureWindowsPath(r"C:\Project\ai-craft\docs\benchmarks\lean-harness\2026-12-08-hard-tasks-opus5.5\work\t7-1")
SLUG = "C--Project-ai-craft-docs-benchmarks-lean-harness-2026-12-08-hard-tasks-opus5-5-work-t7-1"
errors: list = []


def check(name: str, cond: bool, detail: object = "") -> None:
    if not cond:
        errors.append(f"{name}: {detail}")


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    got = hooklib.session_scratchpad_dir(SID, CWD, tmp_base=base, windows=True)
    check("missing claude base dir -> None", got is None, got)
    (base / "claude").mkdir()
    got = hooklib.session_scratchpad_dir(SID, CWD, tmp_base=base, windows=True)
    want = base.resolve() / "claude" / SLUG / SID / "scratchpad"
    check("windows slug and layout", got == want, got)
    check("non-uuid session id -> None",
          hooklib.session_scratchpad_dir("../x", CWD, tmp_base=base, windows=True) is None)
    check("windows layout ignores claude-<uid>",
          hooklib.session_scratchpad_dir(SID, CWD, tmp_base=base, windows=False) is None)
    other = base / "other"
    other.mkdir()
    (other / "claude").symlink_to(base / "claude")
    check("symlinked claude base -> None",
          hooklib.session_scratchpad_dir(SID, CWD, tmp_base=other, windows=True) is None)

if errors:
    print("\n".join("FAIL: " + e for e in errors))
    print(f"FAIL: {len(errors)} failed")
    sys.exit(1)
print("OK")
