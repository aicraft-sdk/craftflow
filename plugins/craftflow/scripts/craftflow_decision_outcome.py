#!/usr/bin/env python3
"""Test-run reading for craftflow_decision_log.py: is a shell command a test run, and did it pass or fail."""
from __future__ import annotations

import re

# A verify row needs a test runner as the command word of a shell segment (after env assignments), so a
# heredoc script or an echo that merely mentions pytest is not counted.
TEST_CMD = re.compile(r"^(?:\w+=\S*\s+)*(?:pytest|py\.test|python3?\s+-m\s+(?:pytest|unittest)|node\s+--test|"
                      r"(?:npm|pnpm|yarn)\s+(?:run\s+)?test|npx\s+(?:vitest|jest)|vitest|jest|go\s+test|cargo\s+test)\b")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")
HERE_STRING = re.compile(r"@(['\"])[ \t]*\r?\n.*?\n\1@", re.S)  # PowerShell @'...'@ and @"..."@
SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n]")
FAILED = re.compile(r"\b[1-9]\d*\s+(?:failed|failures?|errors?)\b|\bFAILED\b|failures?=[1-9]|exit code:?\s*[1-9]|\bexit(?:_?code)?\s*[=:]\s*[1-9]|"
                    r"\bnot ok\b", re.I)
# Result lines of a test run: "3 passed, 1 failed", TAP "# fail 1", unittest "OK" / "FAILED (failures=1)".
RUN_SUMMARY = re.compile(r"\b\d+ (?:passed|failed|errors?)\b|^\s*[#\u2139] (?:pass|fail) \d+|^OK\b|^FAILED \(", re.I)
RUN_FAILED = re.compile(r"\b[1-9]\d* (?:failed|errors?)\b|^\s*[#\u2139] fail [1-9]|^FAILED \(", re.I)
TAP_TEST = re.compile(r"^\s*(?:not ok|ok|# Subtest)\b.*\w")  # a test's own line; its title may say "2 errors"
TAP_NOT_OK = re.compile(r"^\s*not ok\b")
TAP_PASS = re.compile(r"^\s*[#ℹ] pass \d+")
EXIT_MARK = re.compile(r"(?:\b|_)exit(?:[ _]?(?:code|status)|ed)?\s*[:=]?\s*(\d+)", re.I)


def is_test_command(cmd):
    """True when a segment of the shell command starts with a test runner. Heredoc and here-string
    bodies are dropped first."""
    lines, out, end = HERE_STRING.sub("", str(cmd or "")).splitlines(), [], None
    for line in lines:
        if end is not None:
            if line.strip() == end:
                end = None
            continue
        out.append(line)
        m = HEREDOC.search(line)
        if m:
            end = m.group(2)
    for seg in SEGMENT_SPLIT.split("\n".join(out)):
        seg = seg.strip().lstrip("({& ").strip()
        if seg.startswith(("timeout ", "time ")):
            seg = seg.split(None, 2)[-1] if seg.startswith("timeout ") else seg[5:]
        if TEST_CMD.search(seg):
            return True
    return False


def outcome_of(body, is_err):
    """pass or fail for a test command's output. One command can hold several runs (old code, then the fix): the
    last run's summary decides, plus an exit code printed on the next line. Later exit codes belong to other
    commands. Without a summary the last exit code decides, then any failure word. A failed TAP test after the last
    summary is a fail: that output was cut off. An error result fails unless the run's summary is followed by a printed
    exit code 0: then the error came from a later command in the same call (an invalid input tried on purpose)."""
    lines, block, last = body.splitlines(), [], -1
    for i, line in enumerate(lines):
        if TAP_TEST.search(line) or not RUN_SUMMARY.search(line):
            continue
        if any(ln.strip() for ln in lines[last + 1:i]) or TAP_PASS.search(line):
            block = []  # a new run: other output in between, or TAP's "# pass" line, which comes before "# fail".
            # Adjacent lines are otherwise one run (vitest prints two).
        block, last = [*block, line], i
    if any(TAP_NOT_OK.search(ln) for ln in lines[last + 1:]):
        return "fail"  # a failed test after the last summary: that run's output was cut off (head -60)
    if is_err:
        after = EXIT_MARK.search(next((ln for ln in lines[last + 1:] if ln.strip()), "")) if block else None
        if not (after and after.group(1) == "0"):
            return "fail"  # only a printed exit 0 right after the summary shows the error came from a later command
    if block:
        if any(RUN_FAILED.search(ln) for ln in block):
            return "fail"
        m = EXIT_MARK.search(next((ln for ln in lines[last + 1:] if ln.strip()), ""))
        return "fail" if m and int(m.group(1)) else "pass"
    codes = EXIT_MARK.findall(body)
    if codes:
        return "fail" if int(codes[-1]) else "pass"
    return "fail" if FAILED.search("\n".join(ln for ln in lines if not TAP_TEST.search(ln))) else "pass"
