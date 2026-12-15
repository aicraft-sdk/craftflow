#!/usr/bin/env python3
"""H9: pins for agents/qa-harness-builder.md (frontmatter, two modes, cost ladder, mutation floor, grants, contract) with a mutated-copy control per pin.

Run: python3 tests/fixtures/test_qa_harness_builder_agent.py   (non-zero exit on any FAIL)
The structural model pin lives in agent-model-pins.json (read by test_agent_structure.py); this file pins what is specific to the builder.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
AGENT = PLUGIN_ROOT / "agents" / "qa-harness-builder.md"
SCHEMA = PLUGIN_ROOT / "scripts" / "schemas" / "qa-harness-builder.json"
ATTRIBUTION = "<!-- Adapted from " + "cc" + "10x (MIT) @36c7b06 -->"
MAX_BYTES = 22_000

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
    "`Confirmed with user` and the topology are never a human prerequisite",  # the headless LV-QA run ended on a topology item
    "MODE: preflight | harness", "| `T0` |", "| `T4` |", "There is no T5", "SERVICES_PROVISIONED: []",
    "branch currency", "No unasked pull", "`PRODUCT_CODE_TOUCHED=true` is an automatic `STATUS: FAIL`",
    "missing-input", "wrong-guess", "defect", "CHECKS", "classification",
    "MUTATION_CHECKS", "assertion_falsified", "survived", "RERUN_CLEAN", "TEARDOWN_VERIFIED",
    "TESTABILITY_BLOCKERS", "SCOPE_INCREASES", "one `assertion_falsified` per provable property",
    "per tier and per wave", "A floor of zero is not a floor", "## Grants", "Denied reads:", "GRANT_NEEDED",
    "NEXT_ACTION: gate", "HUMAN_PREREQUISITES", "CURRENCY_GATE", "REPO_CURRENCY", "acquisition",
    ".craftflow/qa/env/{env_key}/setup.md", "templates/qa-setup.template.md", "Memory First",
    "CONTRACT {", "### Router Contract (MACHINE-READABLE)", "verdict:", "rationale:", "scripts/schemas/qa-harness-builder.json",
    "Completion is router-owned", "Do NOT call `TaskUpdate`", "do NOT attempt to write directly to the workflow artifact JSON",
    "unconfirmed", "measured_on", "`commits_behind > 0` or `null` is capped", "and sets `PROOF_STATUS: passed`", "has no mutation floor",
)


def problems(text: str) -> List[str]:
    """Every rule this file pins, as a function of the agent text so each can be mutated."""
    out: List[str] = []
    lines = text.splitlines()
    fm = frontmatter(text)
    tools = [t.strip() for t in str(fm.get("tools", "")).split(",")]
    if fm.get("name") != "qa-harness-builder" or fm.get("model") != "sonnet" or fm.get("color") != "pink":
        out.append("name/model/color is not qa-harness-builder/sonnet/pink")
    if fm.get("description") != '"Internal agent. Use craftflow-router for all development tasks."':
        out.append(f"description is {fm.get('description')!r}")
    if tools != ["Read", "Edit", "Write", "Bash", "PowerShell", "Grep", "Glob", "Skill", "LSP", "WebFetch"]:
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
    if "TaskUpdate" in tools:
        out.append("grants TaskUpdate")
    return out


def schema_matches_contract(text: str) -> List[str]:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    return [f"agent contract lacks schema field {k}" for k in schema if k not in text]


def main() -> int:
    if not AGENT.is_file():
        check("agents/qa-harness-builder.md exists", False, str(AGENT))
    elif not SCHEMA.is_file():
        check("scripts/schemas/qa-harness-builder.json exists", False, str(SCHEMA))
    else:
        text = AGENT.read_text(encoding="utf-8")
        check("agent file satisfies every builder pin", problems(text) == [], str(problems(text)))
        check("every schema field appears in the agent's contract template", schema_matches_contract(text) == [], str(schema_matches_contract(text)))
        mutations: Dict[str, Callable[[str], str]] = {
            "model changed": lambda t: t.replace("model: sonnet", "model: inherit", 1),
            "TaskUpdate granted": lambda t: t.replace("WebFetch", "WebFetch, TaskUpdate", 1),
            "verification skill dropped": lambda t: t.replace("  - craftflow:verification-before-completion\n", "", 1),
            "strategy skill dropped": lambda t: t.replace("  - craftflow:qa-strategy\n", "", 1),
            "attribution removed": lambda t: t.replace(ATTRIBUTION + "\n", "", 1),
            "description changed": lambda t: t.replace("Internal agent.", "Build the harness.", 1),
            "oversize": lambda t: t + ("x" * MAX_BYTES),
            "topology-is-no-prerequisite rule dropped": lambda t: t.replace("and the topology are never a human prerequisite", "x", 1),
            "grants block lost": lambda t: t.replace("## Grants", "## Permissions"),
            "T5 ceiling lost": lambda t: t.replace("There is no T5", "There may be a T5"),
            "boot rule lost": lambda t: t.replace("SERVICES_PROVISIONED: []", "SERVICES_PROVISIONED: [x]"),
            "no-unasked-pull lost": lambda t: t.replace("No unasked pull", "Pulling is fine"),
            "product-code rule lost": lambda t: t.replace("`PRODUCT_CODE_TOUCHED=true` is an automatic `STATUS: FAIL`", "`PRODUCT_CODE_TOUCHED` is advisory"),
            "mutation floor branch 1 lost": lambda t: t.replace("one `assertion_falsified` per provable property", "any mutation"),
            "mutation floor branch 3 lost": lambda t: t.replace("per tier and per wave", "per suite"),
            "zero floor rule lost": lambda t: t.replace("A floor of zero is not a floor", "A floor of zero is a floor"),
            "classification vocabulary lost": lambda t: t.replace("wrong-guess", "oops"),
            "completion rule lost": lambda t: t.replace("Completion is router-owned", "Completion is yours"),
            "contract heading lost": lambda t: t.replace("### Router Contract (MACHINE-READABLE)", "### Contract"),
            "severity cap lost": lambda t: t.replace("unconfirmed", "critical"),
            "null-baseline severity cap lost": lambda t: t.replace("`commits_behind > 0` or `null` is capped", "`commits_behind > 0` is capped"),
            "preflight PROOF_STATUS rule lost": lambda t: t.replace("and sets `PROOF_STATUS: passed`", ""),
            "denied reads lost": lambda t: t.replace("Denied reads:", "Reads:"),
        }
        for label, fn in mutations.items():
            mutated = fn(text)
            check(f"control: {label} is caught", mutated != text and (problems(mutated) != [] or schema_matches_contract(mutated) != []), label)
    guard = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_contract_validate_pilot.py"), "--agent",
                            "qa-harness-builder", "--file", str(PLUGIN_ROOT / "scripts" / "schemas" / "qa-researcher.json")],
                           capture_output=True, text=True)
    check("the pilot CLI accepts the agent name (and rejects a schema file as a contract)", guard.returncode == 1 and '"valid": false' in guard.stdout,
          guard.stdout + guard.stderr)
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
