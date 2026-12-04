#!/usr/bin/env python3
"""PP-3 (static): advisory routes never write product code, and ORIENT dispatches nothing. H5: the handoff matrix.

Run: python3 tests/fixtures/test_route_law_static.py   (non-zero exit on any FAIL)
Reads the dispatcher table of `_shared/router-protocol.md` and the advisory route files. The checks are
functions of the text so each has a control that proves it can fail.
"""
from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple, Union

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
_table = importlib.import_module("craftflow_dispatch_table")
split_row, dispatcher_rows = _table.split_row, _table.dispatcher_rows
PROTOCOL = PLUGIN_ROOT / "skills" / "_shared" / "router-protocol.md"
WRITE_AGENTS = ("component-builder", "bug-investigator")
ADVISORY_FILES = (
    "skills/_shared/route-orient.md",
    "skills/_shared/route-advisory.md",
    "skills/_shared/route-triage.md",
    "skills/_shared/route-codebase-health.md",
    "skills/_shared/route-qa.md",
    "skills/craftflow-router/references/triage-workflow.md",
    "skills/craftflow-router/references/codebase-health-workflow.md",
)
ADVISORY_GLOBS = ("skills/craftflow-router/references/qa-*.md",)
NEGATION_RE = re.compile(r"\b(?:no|not|never|without|refuse[sd]?|refusing|cannot)\b", re.IGNORECASE)
TOKEN_RE = re.compile(r"`([a-z][a-z0-9]*(?:-[a-z0-9]+)*|kind:[a-z]+|origin:[a-z-]+)`")

_passes = 0
_errors: List[str] = []


def check(name: str, cond: bool, reason: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {reason}")
        print(f"  FAIL: {name}: {reason}")


ORIGIN_SPAN_RE = re.compile(r"`origin:([a-z|-]+)`")
ORIGIN_TOKEN_RE = re.compile(r"`origin:([a-z-]+)`")
KIND_RE = re.compile(r"`(kind:[a-z]+)`")
Key = Union[str, Tuple[str, str]]


def cell_keys(cell: str) -> List[Key]:
    """Keys of a first-column cell: `(kind, origin:X)` per listed origin for a composite cell, else the tokens."""
    kinds, origins = KIND_RE.findall(cell), ORIGIN_SPAN_RE.findall(cell)
    if kinds and origins:
        return [(kinds[0], "origin:" + o) for span in origins for o in span.split("|") if o]
    return list(TOKEN_RE.findall(cell) or [cell])


def parse_dispatcher(text: str) -> Dict[Key, str]:
    """{phase token or (kind, origin) pair: agent cell} from the Explicit Dispatcher table."""
    rows: Dict[Key, str] = {}
    for cells in dispatcher_rows(text):
        if len(cells) >= 2:
            for key in cell_keys(cells[0]):
                rows[key] = cells[1]
    return rows


def duplicate_problems(text: str) -> List[str]:
    """Keys the dispatcher table defines more than once: a later row must not silently replace an earlier one."""
    seen: Dict[Key, int] = {}
    for cells in dispatcher_rows(text):
        if len(cells) >= 2:
            for key in cell_keys(cells[0]):
                seen[key] = seen.get(key, 0) + 1
    return [f"dispatcher key {k!r} appears {n} times" for k, n in seen.items() if n > 1]


HARNESS_KEY: Key = ("kind:remfix", "origin:qa-harness-builder")
HARNESS_AGENT = "`craftflow:qa-harness-builder`"
EXECUTOR_AGENT = "`craftflow:qa-executor`"


def required_row_problems(table: Dict[Key, str]) -> List[str]:
    """The QA harness-builder routes must exist and map to the harness builder; the execute phases map to the executor."""
    problems = []
    if table.get(HARNESS_KEY) != HARNESS_AGENT:
        problems.append(f"{HARNESS_KEY!r} must map to {HARNESS_AGENT}, got {table.get(HARNESS_KEY)!r}")
    for phase in ("qa-preflight", "qa-build", "re-qa-build"):
        if table.get(phase) != HARNESS_AGENT:
            problems.append(f"{phase!r} must map to {HARNESS_AGENT}, got {table.get(phase)!r}")
    for phase in ("qa-execute", "re-qa-execute"):
        if table.get(phase) != EXECUTOR_AGENT:
            problems.append(f"{phase!r} must map to {EXECUTOR_AGENT}, got {table.get(phase)!r}")
    return problems


def orient_dispatch_problems(table: Dict[Key, str]) -> List[str]:
    return [f"dispatcher row {k!r} routes ORIENT work to {v!r}" for k, v in table.items()
            if "orient" in str(k).lower()]


def advisory_write_problems(table: Dict[Key, str], name: str, text: str) -> List[str]:
    """Tokens an advisory file schedules (outside negations) that the dispatcher maps to a write agent."""
    problems = []
    for line in text.splitlines():
        for match in TOKEN_RE.finditer(line):
            token = match.group(1)
            if NEGATION_RE.search(line[:match.start()]):  # a whole-word negation earlier in the line exempts the mention
                continue
            if token.startswith("kind:"):  # a kind resolves only together with the origin on the same line
                origins = ["origin:" + o for o in ORIGIN_TOKEN_RE.findall(line)]
                if not origins:
                    problems.append(f"{name}: `{token}` names no origin on its line (ambiguous)")
                for origin in origins:
                    agent = table.get((token, origin), "")
                    if any(w in agent for w in WRITE_AGENTS):
                        problems.append(f"{name}: `{token}` + `{origin}` maps to {agent}")
                continue
            agent = table.get(token, "")
            if any(w in agent for w in WRITE_AGENTS):
                problems.append(f"{name}: `{token}` maps to {agent}")
    return problems


def harness_builder_problems(table: Dict[Key, str]) -> List[str]:
    return [f"{k!r} -> {v!r}" for k, v in table.items()
            if "qa-harness-builder" in str(k) and "component-builder" in v]


PAIR_TABLE = """## Explicit Dispatcher
| Task Phase / Kind | Agent |
|---|---|
| `kind:remfix` + `origin:bug-investigator` | `craftflow:bug-investigator` |
| `kind:remfix` + `origin:qa-harness-builder` | `craftflow:qa-harness-builder` |
| `kind:remfix` + `origin:code-reviewer|silent-failure-hunter|router` | `craftflow:component-builder` |
"""
ADVISORY = PLUGIN_ROOT / "skills" / "_shared" / "route-advisory.md"
KERNEL = PLUGIN_ROOT / "skills" / "craftflow-router" / "SKILL.md"
DETAIL_VALUES = ("tool_unavailable", "tool_error", "no_answer")


def matrix_rows(text: str) -> Dict[str, List[str]]:
    """{source cell: [target, mode, JUST_GO]} from the `### Handoff targets and modes` table."""
    start = text.find("### Handoff targets and modes")
    end = text.find("\n### ", start + 1)
    rows: Dict[str, List[str]] = {}
    for line in text[start:end if end != -1 else len(text)].splitlines() if start != -1 else []:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) == 4 and cells[0] != "Source" and not cells[0].startswith("-"):
            rows[cells[0]] = cells[1:]
    return rows


def matrix_problems(text: str) -> List[str]:
    """PLAN and the QA re-run are automatic (also under JUST_GO); BUILD/DEBUG are asked once and asked under JUST_GO."""
    rows, problems = matrix_rows(text), []
    want = (("CODEBASE-HEALTH", "PLAN", "auto", "auto"), ("TRIAGE", "BUILD / DEBUG", "ask", "asked"),
            ("QA bug candidate", "DEBUG", "ask", "asked"), ("QA-seeded DEBUG", "QA re-run", "auto", "auto"))
    for source, target, mode, jg in want:
        row = next((v for k, v in rows.items() if k.startswith(source)), None)
        if row is None or target not in row[0]:
            problems.append(f"no matrix row {source} -> {target}")
        elif not row[1].startswith(mode) or not row[2].startswith(jg):
            problems.append(f"{source} -> {target}: mode {row[1]!r} / JUST_GO {row[2]!r}, want {mode}/{jg}")
    return problems


def detection_problems(text: str) -> List[str]:
    """Non-interactive detection: three triggers (a)-(c) and the three `detail` values, recorded with --record-decline."""
    start = text.find("### Asking about a write handoff")
    body = text[start:text.find("\n### ", start + 1) if text.find("\n### ", start + 1) != -1 else len(text)] if start != -1 else ""
    problems = [f"detection lacks {n!r}" for n in ("(a)", "(b)", "(c)", "tool_unavailable|tool_error|no_answer",
                                                    "--record-decline --reason non_interactive --detail") if n not in body]
    return problems + [f"detection lacks the detail {d!r}" for d in DETAIL_VALUES if d not in body]


def advisory_files() -> List[Path]:
    paths = [PLUGIN_ROOT / rel for rel in ADVISORY_FILES]
    for pattern in ADVISORY_GLOBS:
        paths += sorted(PLUGIN_ROOT.glob(pattern))
    return [p for p in paths if p.is_file()]


def main() -> int:
    table = parse_dispatcher(PROTOCOL.read_text(encoding="utf-8"))
    check("dispatcher table parsed", len(table) >= 15 and "component-builder" in table.get("build-implement", ""),
          f"rows={len(table)}")
    check("no dispatcher row serves ORIENT", orient_dispatch_problems(table) == [], str(orient_dispatch_problems(table)))
    check("origin:qa-harness-builder never reaches component-builder", harness_builder_problems(table) == [],
          str(harness_builder_problems(table)))

    orient = (PLUGIN_ROOT / "skills" / "_shared" / "route-orient.md").read_text(encoding="utf-8")
    check("route-orient.md names no agent, Task or TaskCreate call",
          not any(bad in orient for bad in ("craftflow:", "subagent_type", "TaskCreate(", "Task(")), "dispatch syntax found")
    check("route-orient.md schedules no write-agent phase", advisory_write_problems(table, "route-orient.md", orient) == [], "")

    files = advisory_files()
    check("advisory route files found", len(files) >= 5, str(len(files)))
    for path in files:
        problems = advisory_write_problems(table, path.name, path.read_text(encoding="utf-8"))
        check(f"{path.name}: no phase reaches component-builder or bug-investigator", problems == [], str(problems))

    # Controls: each check must be able to fail.
    remfix_line = next(l for l in PROTOCOL.read_text(encoding="utf-8").splitlines() if "origin:code-reviewer|" in l)
    cells = split_row(remfix_line)
    check("composite remfix row keeps one cell per column and maps to its agent",
          len(cells) == 2 and cells[1] == "`craftflow:component-builder`", str(cells))
    bad = dict(table, orient="`craftflow:component-builder`")
    check("control: an orient dispatcher row is caught", orient_dispatch_problems(bad) != [], "")
    check("control: a scheduled build-implement is caught",
          advisory_write_problems(table, "x", "Then dispatch `build-implement` for the fix.") != [], "")
    check("control: a negated mention is allowed",
          advisory_write_problems(table, "x", "Never dispatch `build-implement` here.") == [], "")
    check("control: 'piano' is not a negation, so a scheduled build-implement is caught",
          advisory_write_problems(table, "x", "Use the piano then dispatch `build-implement`.") != [], "")
    check("control: 'cannot dispatch' is a negation",
          advisory_write_problems(table, "x", "The route cannot dispatch `build-implement`.") == [], "")
    check("control: a negation after the token does not exempt it",
          advisory_write_problems(table, "x", "Dispatch `build-implement` now, not later.") != [], "")
    pair_table = parse_dispatcher(PAIR_TABLE)
    check("pair keys: each origin of a composite cell is its own (kind, origin) key",
          pair_table.get(("kind:remfix", "origin:router")) == "`craftflow:component-builder`"
          and pair_table.get(("kind:remfix", "origin:qa-harness-builder")) == "`craftflow:qa-harness-builder`", str(pair_table))
    check("control: a QA line pairing remfix with origin:qa-harness-builder passes",
          advisory_write_problems(pair_table, "x", "Dispatch `kind:remfix` `origin:qa-harness-builder` again.") == [], "")
    check("control: the same line with origin:router is caught",
          advisory_write_problems(pair_table, "x", "Dispatch `kind:remfix` `origin:router` again.") != [], "")
    check("control: a bare kind:remfix with no origin on the line is ambiguous and caught",
          advisory_write_problems(pair_table, "x", "Dispatch `kind:remfix` again.") != [], "")
    check("control: a negated kind:remfix is allowed",
          advisory_write_problems(pair_table, "x", "Never dispatch `kind:remfix` here.") == [], "")
    protocol_text = PROTOCOL.read_text(encoding="utf-8")
    check("dispatcher keys are unique (no duplicate phase or (kind, origin) row)", duplicate_problems(protocol_text) == [],
          str(duplicate_problems(protocol_text)))
    check("dispatcher table carries the QA harness-builder routes", required_row_problems(table) == [], str(required_row_problems(table)))
    dup = PAIR_TABLE + "| `kind:remfix` + `origin:qa-harness-builder` | `craftflow:component-builder` |\n| `qa-build` | `a` |\n| `qa-build` | `b` |\n"
    check("control: a duplicate (kind, origin) row is caught", any("origin:qa-harness-builder" in p for p in duplicate_problems(dup)), str(duplicate_problems(dup)))
    check("control: a duplicate phase row is caught", any("qa-build" in p for p in duplicate_problems(dup)), str(duplicate_problems(dup)))
    check("control: a composite cell repeating one origin of another row is caught",
          duplicate_problems(PAIR_TABLE + "| `kind:remfix` + `origin:router` | `craftflow:planner` |\n") != [], "")
    check("control: a table without the harness-builder remfix row is caught",
          required_row_problems({k: v for k, v in table.items() if k != ("kind:remfix", "origin:qa-harness-builder")}) != [], "")
    check("control: a table without the qa-preflight/qa-build/re-qa-build row is caught",
          required_row_problems({k: v for k, v in table.items() if k not in ("qa-preflight", "qa-build", "re-qa-build")}) != [], "")
    check("control: a table without the qa-execute/re-qa-execute row is caught",
          required_row_problems({k: v for k, v in table.items() if k not in ("qa-execute", "re-qa-execute")}) != [], "")
    check("control: qa-execute mapped to a write agent is caught",
          required_row_problems({**table, "qa-execute": "`craftflow:component-builder`"}) != [], "")
    check("control: a harness remfix row mapped to the component builder is caught",
          required_row_problems({**table, ("kind:remfix", "origin:qa-harness-builder"): "`craftflow:component-builder`"}) != [], "")
    check("control: harness-builder to component-builder is caught",
          harness_builder_problems({"`origin:qa-harness-builder`": "craftflow:component-builder"}) != [], "")

    # H5: the handoff matrix and the non-interactive detection, read from the live files.
    advisory = ADVISORY.read_text(encoding="utf-8")
    check("route-advisory.md matrix: PLAN and the QA re-run automatic, BUILD/DEBUG ask-first", matrix_problems(advisory) == [],
          str(matrix_problems(advisory)))
    check("route-advisory.md defines non-interactive detection with the three detail values", detection_problems(advisory) == [],
          str(detection_problems(advisory)))
    check("route-advisory.md has ### Adopting the handoff child", "\n### Adopting the handoff child\n" in "\n" + advisory, "")
    kernel = KERNEL.read_text(encoding="utf-8")
    carve = next((l for l in kernel.splitlines() if "handoff question" in l and "JUST_GO" in l), "")
    check("kernel JUST_GO carve-out names BUILD and DEBUG", "BUILD or DEBUG handoff question" in carve and "never auto-accepted" in carve, carve)
    check("control: BUILD marked automatic is caught",
          matrix_problems(advisory.replace("| ask once | asked; non-interactive = declined |", "| auto | auto |", 1)) != [], "")
    check("control: PLAN marked ask-first is caught",
          matrix_problems(advisory.replace("| PLAN | auto, announce", "| PLAN | ask once, announce", 1)) != [], "")
    check("control: an empty file has no matrix", matrix_problems("") != [], "")
    check("control: a detection missing no_answer is caught", detection_problems(advisory.replace("no_answer", "x")) != [], "")

    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
