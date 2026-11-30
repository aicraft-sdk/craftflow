#!/usr/bin/env python3
"""QA plan gates: mandatory sections and the amendment sweep gate.

<!-- Adapted from cc10x (MIT) @36c7b06 -->

Two subcommands, each printing one JSON line:

    sections --dir .craftflow/qa/{wf}
        Exit 2 when a mandatory heading of test-plan.md or env-plan.md is missing or has
        an empty body. A section marked `N/A — <reason>` passes; a bare `N/A` does not.
    sweep --report FILE
        Exit 2 unless the `qa-re-plan` report carries a non-empty AMENDED_FILES (all three
        plan artifacts, each with an `rN` revision marker), a STALE_SWEEP (every entry states
        a hit count, and every non-zero count is justified) and a non-empty
        RECONCILIATION_RERUN. The router creates the pass-2 review only on exit 0.

`sweep` is an attestation gate: it checks that the report states every field, every hit count and a
real justification, not that the sweep itself was run. A justification of no, false, n/a, none,
tbd, todo, a dash or "not applicable" does not count.

Exit codes: 0 gate passed, 2 gate failed or unusable input (missing, unreadable or non-UTF-8 files
included). No other exit code is defined; the router treats any other as a block.
Python 3.9, standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

# (file, heading regex, label) for every mandatory section. Labels are what the router shows.
MANDATORY = (
    ("test-plan.md", re.compile(r"^## 2\. "), "## 2. Coverage plan"),
    ("test-plan.md", re.compile(r"^## 7\. "), "## 7. Known gaps"),
    ("env-plan.md", re.compile(r"^## 9\. "), "## 9. Teardown"),
    ("env-plan.md", re.compile(r"^## 10\. "), "## 10. Re-runnability"),
)
PLAN_FILES = ("feature-map.md", "test-plan.md", "env-plan.md")
SWEEP_KEYS = ("AMENDED_FILES", "STALE_SWEEP", "RECONCILIATION_RERUN")

_NA_WITH_REASON = re.compile(r"N/A\s*[—–-]\s*\S")
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_KEY_LINE = re.compile(r"^(\s*)([A-Z][A-Z0-9_]+):\s*(.*)$")
_MARKER = re.compile(r"\br\d+\b")
_COUNT_AFTER = re.compile(r"\b(?:hits?|count|remaining)\b[\"']?\s*[:=]\s*(\d+)", re.I)
_COUNT_BEFORE = re.compile(r"\b(\d+)\s+(?:hits?|remaining|restatements?)\b", re.I)
_JUSTIFIED = re.compile(r"\bjustif\w*\b[\"']?\s*[:=]\s*([^\n]*)", re.I)
_NOT_A_REASON = {"", "no", "false", "n/a", "na", "not applicable", "none", "null", "~", "[]", "-", "tbd", "todo"}
_EMPTY_VALUES = {"", "[]", '""', "''", "none", "n/a", "null", "~"}


def is_justified(entry: str) -> bool:
    """True when the entry carries a `justified:` value that is a real reason, not no/false/n/a/none."""
    for value in _JUSTIFIED.findall(entry):
        if value.strip().strip(",;").strip().strip("\"'").strip().lower() not in _NOT_A_REASON:
            return True
    return False


def section_body(text: str, heading: "re.Pattern[str]") -> Optional[str]:
    """The body under the first line matching `heading`, up to the next `## ` heading; None when absent."""
    lines = _COMMENT.sub("", text).split("\n")
    for i, line in enumerate(lines):
        if heading.match(line):
            body: List[str] = []
            for nxt in lines[i + 1:]:
                if nxt.startswith("## "):
                    break
                body.append(nxt)
            return "\n".join(b for b in body if b.strip() and b.strip() != "---").strip()
    return None


def missing_sections(directory: Path) -> List[str]:
    """Labels of every mandatory section that is absent, empty, or a reasonless N/A."""
    missing: List[str] = []
    texts: Dict[str, Optional[str]] = {}
    for name in ("test-plan.md", "env-plan.md"):
        path = directory / name
        try:
            texts[name] = path.read_text(encoding="utf-8") if path.is_file() else None
        except (OSError, UnicodeDecodeError) as exc:
            texts[name] = None
            missing.append(f"{name}: unreadable ({type(exc).__name__})")
            continue
        if texts[name] is None:
            missing.append(f"{name}: file missing")
    for name, heading, label in MANDATORY:
        text = texts[name]
        if text is None:
            continue
        body = section_body(text, heading)
        if body is None or body == "":
            missing.append(f"{name}: {label}")
        elif body.startswith("N/A") and not _NA_WITH_REASON.match(body):
            missing.append(f"{name}: {label}")
    return missing


def report_fields(text: str) -> Dict[str, str]:
    """Value block of each sweep key: the inline value plus every following line that is deeper or a list item."""
    lines = text.split("\n")
    out: Dict[str, str] = {}
    for i, line in enumerate(lines):
        match = _KEY_LINE.match(line)
        if not match or match.group(2) not in SWEEP_KEYS:
            continue
        indent, key, inline = len(match.group(1)), match.group(2), match.group(3)
        block = [inline]
        for nxt in lines[i + 1:]:
            if not nxt.strip():
                continue
            nxt_indent = len(nxt) - len(nxt.lstrip(" "))
            if _KEY_LINE.match(nxt) and nxt_indent <= indent:
                break
            if nxt_indent > indent or nxt.strip().startswith("- "):
                block.append(nxt)
            else:
                break
        out[key] = "\n".join(block)
    return out


def is_empty(block: Optional[str]) -> bool:
    if block is None:
        return True
    return block.strip().strip("[]").strip().lower().strip("\"'") in _EMPTY_VALUES and "\n" not in block.strip()


def _segments(block: str) -> List[str]:
    parts = re.split(r"[\n,;]", block)
    return [p.strip().lstrip("-").strip().strip("[]\"' ") for p in parts if p.strip()]


def _entries(block: str) -> List[str]:
    """STALE_SWEEP entries: one per `- ` list item; the whole block when it has no list items."""
    entries: List[List[str]] = []
    for line in block.split("\n"):
        if line.strip().startswith("- "):
            entries.append([line])
        elif entries:
            entries[-1].append(line)
        elif line.strip():
            entries.append([line])
    return ["\n".join(e) for e in entries]


def sweep_problems(text: str) -> List[str]:
    fields = report_fields(text)
    problems: List[str] = []
    amended = fields.get("AMENDED_FILES")
    if is_empty(amended):
        problems.append("AMENDED_FILES is missing or empty")
    else:
        segments = _segments(amended or "")
        for name in PLAN_FILES:
            if not any(name in s and _MARKER.search(s) for s in segments):
                problems.append(f"AMENDED_FILES does not list {name} with an rN revision marker")
    stale = fields.get("STALE_SWEEP")
    if is_empty(stale):
        problems.append("STALE_SWEEP is missing or empty")
    else:
        for index, entry in enumerate(_entries(stale or ""), start=1):
            counts = [int(n) for n in _COUNT_AFTER.findall(entry) + _COUNT_BEFORE.findall(entry)]
            if not counts:
                problems.append(f"STALE_SWEEP entry {index} states no hit count")
            elif any(counts) and not is_justified(entry):
                problems.append(f"STALE_SWEEP entry {index} has a non-zero count without a justification")
    if is_empty(fields.get("RECONCILIATION_RERUN")):
        problems.append("RECONCILIATION_RERUN is missing or empty")
    return problems


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, sort_keys=True) + "\n")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="QA plan section and amendment sweep gates.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_sections = sub.add_parser("sections", help="mandatory headings of test-plan.md and env-plan.md")
    p_sections.add_argument("--dir", required=True)
    p_sweep = sub.add_parser("sweep", help="amendment sweep gate on a qa-re-plan report")
    p_sweep.add_argument("--report", required=True)
    args = parser.parse_args(argv)
    if args.command == "sections":
        missing = missing_sections(Path(args.dir))
        _emit({"ok": not missing, "missing": missing})
        return 0 if not missing else 2
    path = Path(args.report)
    if not path.is_file():
        _emit({"ok": False, "problems": [f"report file not found: {args.report}"]})
        return 2
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        _emit({"ok": False, "problems": [f"report unreadable: {type(exc).__name__}"]})
        return 2
    problems = sweep_problems(text)
    _emit({"ok": not problems, "problems": problems})
    return 0 if not problems else 2


if __name__ == "__main__":
    raise SystemExit(main())
