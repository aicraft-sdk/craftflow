#!/usr/bin/env python3
"""Every plugin Python file must compile with warnings as errors.

Hooks run on every tool call, so a SyntaxWarning (for example an invalid
escape like a backslash before ';' in a docstring) is printed to stderr on
each call and lands in every hook response. Lean-harness step 3 found 621
such warnings in 40 benchmark runs from one guard.

Run: python3 tests/fixtures/test_craftflow_no_syntax_warnings.py
"""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = {"__pycache__", "node_modules", ".git"}


def python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if not SKIP_DIRS.intersection(p.parts))


def compile_errors(paths: list[Path]) -> list[str]:
    errors = []
    for path in paths:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            try:
                compile(path.read_text(encoding="utf-8"), str(path), "exec")
            except (SyntaxError, SyntaxWarning, DeprecationWarning) as exc:
                errors.append(str(path.relative_to(PLUGIN_ROOT)) + ": " + str(exc))
    return errors


def main() -> int:
    paths = python_files(PLUGIN_ROOT)
    if len(paths) < 50:
        print("FAIL: found only " + str(len(paths)) + " Python files; wrong root?", file=sys.stderr)
        return 1
    errors = compile_errors(paths)
    if errors:
        for err in errors:
            print(err, file=sys.stderr)
        print("FAIL (" + str(len(errors)) + " of " + str(len(paths)) + " files warn)", file=sys.stderr)
        return 1
    print("OK (" + str(len(paths)) + " files compile cleanly)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
