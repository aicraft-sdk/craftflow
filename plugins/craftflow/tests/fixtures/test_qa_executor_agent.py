#!/usr/bin/env python3
"""H11: pins for agents/qa-executor.md (frontmatter, hard boundary, teardown, stubs, failure classes, contract) with a mutated-copy control per pin.

Run: python3 tests/fixtures/test_qa_executor_agent.py   (non-zero exit on any FAIL)
The structural model pin lives in agent-model-pins.json (read by test_agent_structure.py); this file pins what is specific to the executor.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
AGENT = PLUGIN_ROOT / "agents" / "qa-executor.md"
SCHEMA = PLUGIN_ROOT / "scripts" / "schemas" / "qa-executor.json"
ATTRIBUTION = "<!-- Adapted from " + "cc" + "10x (MIT) @36c7b06 -->"
MAX_BYTES = 16_000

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


def frontmatter(text: str) -> Dict[str, Any]:
    lines = text.splitlines()
    end = lines.index("---", 1)
    fm: Dict[str, Any] = {}
    key = None
    for line in lines[1:end]:
        if line.startswith("  - ") and key:
            fm.setdefault(key, []).append(line[4:].strip())
        elif ":" in line and not line.startswith(" "):
            key, _, val = line.partition(":")
            fm[key.strip()] = val.strip() or []
    fm["_end"] = end
    return fm


NEEDLES = (
    "`**Verdict:**` line is the STATUS word and nothing else",  # a run annotated it and the validator rejected the report
    "You are a witness, not a participant", "No proof, no PASS", "## Grants", "Denied reads:", "GRANT_NEEDED", "NEXT_ACTION: gate",
    "## HARD BOUNDARY: you do not fix anything", "`TEST_CODE_TOUCHED=true` or `PRODUCT_CODE_TOUCHED=true` is an automatic `STATUS: FAIL`",
    "re-qa-build", "environment operation", "Teardown is a scenario", "verify teardown", "`TEARDOWN_STATUS=leaked` forces `STATUS: FAIL`",
    "`TEARDOWN_STATUS=not_run` forces `STATUS: FAIL`", "unproven by stub", "`stub_reach`", "is never `PASS`", "failure_class", "missing-input",
    "wrong-guess", "defect", "Only a `defect` becomes a `BUG_CANDIDATES` entry", "FAILURE_CLASS_COUNTS", "## 1. Failure classes",
    "templates/qa-report.template.md", "REPORT_FILE", "must exist on disk", "Coverage gaps", "measured_on", "commits_behind > 0",
    "unconfirmed", "git rev-list --count", "siblings_swept", "Enumerate first, compare second", "suspicion_basis", "boundary_observations",
    "first_failing_boundary", "baseline", "repro_command", "env_setup_command", "Re-run a failing scenario once", "flaky: true",
    "`SCENARIOS_BLOCKED > 0` forces `STATUS: BLOCKED`", "denied grant: <name>", ".craftflow/qa/env/{env_key}/setup.md",
    "regression runner", "CONTRACT {", "### Router Contract (MACHINE-READABLE)", "verdict:", "rationale:", "scripts/schemas/qa-executor.json",
    "PASS completed, FAIL partial, BLOCKED blocked", "complete only on PASS", "empty on PASS", "Block-style YAML only", "no flow mappings", "## Report (verbatim)", "Subagents should return findings as text",
    "Completion is router-owned", "Do NOT call `TaskUpdate`", "do NOT attempt to write directly to the workflow artifact JSON",
)


def problems(text: str) -> List[str]:
    """Every rule this file pins, as a function of the agent text so each can be mutated."""
    out: List[str] = []
    lines = text.splitlines()
    fm = frontmatter(text)
    tools = [t.strip() for t in str(fm.get("tools", "")).split(",")]
    if fm.get("name") != "qa-executor" or fm.get("model") != "sonnet" or fm.get("color") != "orange":
        out.append("name/model/color is not qa-executor/sonnet/orange")
    if fm.get("description") != '"Internal agent. Use craftflow-router for all development tasks."':
        out.append(f"description is {fm.get('description')!r}")
    if tools != ["Read", "Write", "Bash", "PowerShell", "Grep", "Glob", "Skill", "WebFetch"]:
        out.append(f"tools are {tools}")
    if fm.get("skills") != ["craftflow:qa-strategy", "craftflow:verification-before-completion"]:
        out.append(f"skills are {fm.get('skills')}")
    end = int(fm["_end"])
    if lines[end + 1:end + 4].count(ATTRIBUTION) != 1 or text.count(ATTRIBUTION) != 1:
        out.append("the attribution comment is not exactly once, right after the frontmatter")
    size = len(text.encode("utf-8"))
    if size > MAX_BYTES:
        out.append(f"{size} bytes > {MAX_BYTES}")
    out += [f"lacks {n!r}" for n in NEEDLES if n not in text]
    if "model: inherit" in text or "agent-common" in text or ".cc" + "10x" in text:
        out.append("carries an upstream-only model, skill or path reference")
    if "Edit" in tools or "TaskUpdate" in tools or "LSP" in tools:
        out.append("grants Edit, LSP or TaskUpdate: the executor never edits and has no task tools")
    return out


def schema_matches_contract(text: str) -> List[str]:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    return [f"agent contract lacks schema field {k}" for k in schema if k not in text]


def main() -> int:
    if not AGENT.is_file():
        check("agents/qa-executor.md exists", False, str(AGENT))
    elif not SCHEMA.is_file():
        check("scripts/schemas/qa-executor.json exists", False, str(SCHEMA))
    else:
        text = AGENT.read_text(encoding="utf-8")
        check("agent file satisfies every executor pin", problems(text) == [], str(problems(text)))
        check("every schema field appears in the agent's contract template", schema_matches_contract(text) == [], str(schema_matches_contract(text)))
        mutations: Dict[str, Callable[[str], str]] = {
            "verdict-line rule dropped": lambda t: t.replace("is the STATUS word and nothing else", "x", 1),
            "model changed": lambda t: t.replace("model: sonnet", "model: inherit", 1),
            "Edit granted": lambda t: t.replace("tools: Read, Write", "tools: Read, Edit, Write", 1),
            "TaskUpdate granted": lambda t: t.replace("WebFetch", "WebFetch, TaskUpdate", 1),
            "verification skill dropped": lambda t: t.replace("  - craftflow:verification-before-completion\n", "", 1),
            "strategy skill dropped": lambda t: t.replace("  - craftflow:qa-strategy\n", "", 1),
            "attribution removed": lambda t: t.replace(ATTRIBUTION + "\n", "", 1),
            "description changed": lambda t: t.replace("Internal agent.", "Run the tests.", 1),
            "oversize": lambda t: t + ("x" * MAX_BYTES),
            "grants block lost": lambda t: t.replace("## Grants", "## Permissions"),
            "hard boundary lost": lambda t: t.replace("## HARD BOUNDARY: you do not fix anything", "## Scope"),
            "touched-forces-fail lost": lambda t: t.replace("is an automatic `STATUS: FAIL`", "is advisory"),
            "teardown scenario rule lost": lambda t: t.replace("Teardown is a scenario", "Teardown is optional"),
            "leaked rule lost": lambda t: t.replace("`TEARDOWN_STATUS=leaked` forces `STATUS: FAIL`", "`TEARDOWN_STATUS=leaked` is a note"),
            "not_run rule lost": lambda t: t.replace("`TEARDOWN_STATUS=not_run` forces `STATUS: FAIL`", "`TEARDOWN_STATUS=not_run` is clean"),
            "stub rule lost": lambda t: t.replace("unproven by stub", "proven"),
            "stub never PASS lost": lambda t: t.replace("is never `PASS`", "may be `PASS`"),
            "defect-only rule lost": lambda t: t.replace("Only a `defect` becomes a `BUG_CANDIDATES` entry", "Any failure becomes a `BUG_CANDIDATES` entry"),
            "classification vocabulary lost": lambda t: t.replace("wrong-guess", "oops"),
            "report-on-disk rule lost": lambda t: t.replace("must exist on disk", "may be prose"),
            "blocked rule lost": lambda t: t.replace("`SCENARIOS_BLOCKED > 0` forces `STATUS: BLOCKED`", "`SCENARIOS_BLOCKED > 0` is fine"),
            "severity cap lost": lambda t: t.replace("unconfirmed", "critical"),
            "re-measure rule lost": lambda t: t.replace("git rev-list --count", "git log"),
            "sibling sweep lost": lambda t: t.replace("Enumerate first, compare second", "Compare"),
            "flaky rule lost": lambda t: t.replace("Re-run a failing scenario once", "Re-run until green"),
            "completion rule lost": lambda t: t.replace("Completion is router-owned", "Completion is yours"),
            "contract heading lost": lambda t: t.replace("### Router Contract (MACHINE-READABLE)", "### Contract"),
            "denied reads lost": lambda t: t.replace("Denied reads:", "Reads:"),
        }
        for label, fn in mutations.items():
            mutated = fn(text)
            check(f"control: {label} is caught", mutated != text and (problems(mutated) != [] or schema_matches_contract(mutated) != []), label)
    guard = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_contract_validate_pilot.py"), "--agent",
                            "qa-executor", "--file", str(PLUGIN_ROOT / "scripts" / "schemas" / "qa-researcher.json")],
                           capture_output=True, text=True)
    check("the pilot CLI accepts the agent name (and rejects a schema file as a contract)", guard.returncode == 1 and '"valid": false' in guard.stdout,
          guard.stdout + guard.stderr)
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
