#!/usr/bin/env python3
"""H8: pins for agents/qa-researcher.md (frontmatter, scope, grants, quarantine, contract, attribution) with a mutated-copy control per pin.

Run: python3 tests/fixtures/test_qa_researcher_agent.py   (non-zero exit on any FAIL)
The structural model pin lives in agent-model-pins.json (read by test_agent_structure.py); this file pins what is specific to the researcher.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
AGENT = PLUGIN_ROOT / "agents" / "qa-researcher.md"
SCHEMA = PLUGIN_ROOT / "scripts" / "schemas" / "qa-researcher.json"
ATTRIBUTION = "<!-- Adapted from " + "cc" + "10x (MIT) @36c7b06 -->"
MAX_BYTES = 12_000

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


def problems(text: str) -> List[str]:
    """Every rule this file pins, as a function of the agent text so each can be mutated."""
    out: List[str] = []
    lines = text.splitlines()
    fm = frontmatter(text)
    tools = [t.strip() for t in str(fm.get("tools", "")).split(",")]
    if fm.get("name") != "qa-researcher" or fm.get("model") != "sonnet" or fm.get("color") != "cyan":
        out.append("name/model/color is not qa-researcher/sonnet/cyan")
    if fm.get("description") != '"Internal agent. Use craftflow-router for all development tasks."':
        out.append(f"description is {fm.get('description')!r}")
    if tools != ["Read", "Grep", "Glob", "Bash", "PowerShell", "Skill", "LSP", "WebFetch"]:
        out.append(f"tools are {tools}")
    if fm.get("skills") != ["craftflow:qa-strategy"]:
        out.append(f"skills are {fm.get('skills')}")
    end = int(fm["_end"])
    if lines[end + 1:end + 4].count(ATTRIBUTION) != 1 or text.count(ATTRIBUTION) != 1:
        out.append("the attribution comment is not exactly once, right after the frontmatter")
    if len(text.encode("utf-8")) > MAX_BYTES:
        out.append(f"{len(text.encode('utf-8'))} bytes > {MAX_BYTES}")
    for needle in ("ONE source", "scope:code:{repo}", "BEHAVIOUR_SURFACE", "enumerated_from", "complete",
                   "DENIED_READ_INCIDENTS", "## Grants", "BLOCKED", "GRANT_NEEDED", 'NEXT_ACTION: gate',
                   "CONTRACT {", "### Router Contract (MACHINE-READABLE)", "verdict:", "rationale:",
                   "READ-ONLY", "Memory First", "Completion is router-owned", "Do NOT call `TaskUpdate`",
                   "do NOT attempt to write directly to the workflow artifact JSON",
                   "scripts/schemas/qa-researcher.json", "`BLOCKING` is `true` with `BLOCKED` and `false` with `PASS`",
                   "needs a `SOURCE_COVERAGE_REASON` or a `GAPS` entry", "`complete: false` needs a `GAPS` entry",
                   "BLOCKING: false    # true only with BLOCKED"):
        if needle not in text:
            out.append(f"lacks {needle!r}")
    if "model: inherit" in text or "agent-common" in text:
        out.append("carries an upstream-only model or skill reference")
    if "TaskUpdate" in tools:
        out.append("grants TaskUpdate")
    return out


def schema_matches_contract(text: str) -> List[str]:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    return [f"agent contract lacks schema field {k}" for k in schema if k not in text]


def main() -> int:
    if not AGENT.is_file():
        check("agents/qa-researcher.md exists", False, str(AGENT))
    elif not SCHEMA.is_file():
        check("scripts/schemas/qa-researcher.json exists", False, str(SCHEMA))
    else:
        text = AGENT.read_text(encoding="utf-8")
        check("agent file satisfies every researcher pin", problems(text) == [], str(problems(text)))
        check("every schema field appears in the agent's contract template", schema_matches_contract(text) == [], str(schema_matches_contract(text)))
        mutations: Dict[str, Callable[[str], str]] = {
            "model changed": lambda t: t.replace("model: sonnet", "model: inherit", 1),
            "TaskUpdate granted": lambda t: t.replace("WebFetch", "WebFetch, TaskUpdate", 1),
            "skill dropped": lambda t: t.replace("  - craftflow:qa-strategy\n", "", 1),
            "attribution removed": lambda t: t.replace(ATTRIBUTION + "\n", "", 1),
            "attribution twice": lambda t: t.replace(ATTRIBUTION + "\n", ATTRIBUTION + "\n" + ATTRIBUTION + "\n", 1),
            "description changed": lambda t: t.replace("Internal agent.", "Scan ONE source.", 1),
            "oversize": lambda t: t + ("x" * MAX_BYTES),
            "grants block lost": lambda t: t.replace("## Grants", "## Permissions"),
            "incident field dropped": lambda t: t.replace("DENIED_READ_INCIDENTS", "INCIDENTS"),
            "contract heading lost": lambda t: t.replace("### Router Contract (MACHINE-READABLE)", "### Contract"),
            "completion rule lost": lambda t: t.replace("Completion is router-owned", "Completion is yours"),
            "BLOCKING tie lost": lambda t: t.replace("`BLOCKING` is `true` with `BLOCKED`", "`BLOCKING` is free with `BLOCKED`", 1),
            "partial-coverage rule lost": lambda t: t.replace("needs a `SOURCE_COVERAGE_REASON` or a `GAPS` entry", "needs nothing", 1),
            "incomplete-surface rule lost": lambda t: t.replace("`complete: false` needs a `GAPS` entry", "`complete: false` is fine", 1),
            "template BLOCKING line unfixed": lambda t: t.replace("BLOCKING: false    # true only with BLOCKED", "BLOCKING: false", 1),
            "single-source rule lost": lambda t: t.replace("ONE source", "any source"),
        }
        for label, fn in mutations.items():
            mutated = fn(text)
            check(f"control: {label} is caught", mutated != text and (problems(mutated) != [] or schema_matches_contract(mutated) != []), label)
    guard = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_contract_validate_pilot.py"), "--agent",
                            "qa-researcher", "--file", str(SCHEMA)], capture_output=True, text=True)
    check("the pilot CLI accepts the agent name (and rejects a schema file as a contract)", guard.returncode == 1 and '"valid": false' in guard.stdout,
          guard.stdout + guard.stderr)
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
