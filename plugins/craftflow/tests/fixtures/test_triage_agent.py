#!/usr/bin/env python3
"""H7: pins for agents/triage-agent.md (frontmatter, write scope, contract, autonomous-transform table, attribution) with a
mutated-copy control per pin.

Run: python3 tests/fixtures/test_triage_agent.py   (non-zero exit on any FAIL)
The structural model pin lives in test_agent_structure.py (EXPECTED_AGENT_MODELS); this file pins what is specific to triage.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Dict, List

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
AGENT = PLUGIN_ROOT / "agents" / "triage-agent.md"
SCHEMA = PLUGIN_ROOT / "scripts" / "schemas" / "triage-agent.json"
ATTRIBUTION = "<!-- Adapted from " + "cc" + "10x (MIT) @36c7b06 -->"
BRIEF = ".craftflow/triage/{workflow_uuid}/brief.md"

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


def frontmatter(text: str) -> Dict[str, object]:
    lines = text.splitlines()
    end = lines.index("---", 1)
    fm: Dict[str, object] = {}
    key = None
    for line in lines[1:end]:
        if line.startswith("  - ") and key:
            fm.setdefault(key, []).append(line[4:].strip())  # type: ignore[union-attr]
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
    if fm.get("name") != "triage-agent" or fm.get("model") != "sonnet":
        out.append("name/model is not triage-agent/sonnet")
    if tools != ["Read", "Bash", "Grep", "Glob", "Skill", "LSP", "WebFetch", "Write"]:
        out.append(f"tools are {tools}")
    if fm.get("skills") != ["craftflow:verification-before-completion"]:
        out.append(f"skills are {fm.get('skills')}")
    end = int(fm["_end"])  # type: ignore[arg-type]
    if lines[end + 1:end + 4].count(ATTRIBUTION) != 1 or text.count(ATTRIBUTION) != 1:
        out.append("the attribution comment is not exactly once, right after the frontmatter")
    if len(lines) > 200:
        out.append(f"{len(lines)} lines > 200")
    for needle in (BRIEF, ".out-of-scope", "never write `.out-of-scope/`", "never post", "AI disclaimer", "gh issue view", "gh pr view",
                   "git checkout", "### Router Contract (MACHINE-READABLE)", "verdict:", "rationale:",
                   "STATUS: TRIAGED | NEEDS_INFO | WONTFIX", "CATEGORY: bug | enhancement | N/A",
                   "STATE: needs-info | ready-for-agent | ready-for-human | wontfix",
                   "VERIFICATION_RESULT: confirmed | failed | insufficient-detail", "NEEDS_GRILLING", "NEXT_ACTION: present | pause | grill",
                   "BRIEF_PATH", "NEEDS_INFO_QUESTIONS", "WONTFIX_REASON", "DRAFT_COMMENT", "REDUNDANCY_CHECK", "PRIOR_REJECTION_CHECK",
                   "ISSUE_REF", "Memory First", ".craftflow/state/project/activeContext.md", "Autonomous transforms",
                   "wontfix is a STOP", "domain ambiguity", "## Requirements", "No more grilling", "Completion is router-owned",
                   "Do NOT call `TaskUpdate`", "do NOT attempt to write directly to the workflow artifact JSON",
                   "craftflow:verification-before-completion", "### Brief structure", "## Acceptance criteria",
                   "the router reads that prefix to decide whether to write `.out-of-scope/`", "denied by the plugin write guard",
                   "a non-empty regular file with an `## Acceptance criteria` heading",
                   "The guard applies the same scope to your Bash calls", "a tracker mutation", "a branch or repository change",
                   "a runtime payload without it is treated as the router",
                   "as an allow-list of read-only commands", "Every other command is denied by name", "an unknown wrapper (`env`, `timeout`, `xargs`)",
                   "an interpreter (`python`, `node`, `perl`)", "`gh api` with a body, a non-GET method or `graphql`", "`stash` other than `stash list`",
                   "an allowed read command can still read a secret file", "the `{workflow_uuid}` folder name is not pinned",
                   "you cannot run the existing tests or the command from a report",
                   "it runs no test runner, interpreter or script",
                   "not inside a code fence or an HTML comment", "no folder from `.craftflow/triage/` down may be a symlink"):
        if needle not in text:
            out.append(f"lacks {needle!r}")
    if re.search(r"\$[A-Za-z_{(]", text):
        out.append("contains a literal shell variable")
    if "TaskUpdate" in tools or "Edit" in tools:
        out.append("grants TaskUpdate or Edit")
    return out


def schema_matches_contract(text: str) -> List[str]:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    return [f"agent contract lacks schema field {k}" for k in schema if k not in text]


def main() -> int:
    if not AGENT.is_file():
        check("agents/triage-agent.md exists", False, str(AGENT))
    else:
        text = AGENT.read_text(encoding="utf-8")
        check("agent file satisfies every triage pin", problems(text) == [], str(problems(text)))
        check("every schema field appears in the agent's contract template", schema_matches_contract(text) == [], str(schema_matches_contract(text)))
        mutations: Dict[str, Callable[[str], str]] = {
            "model changed": lambda t: t.replace("model: sonnet", "model: opus", 1),
            "TaskUpdate granted": lambda t: t.replace("WebFetch, Write", "WebFetch, Write, TaskUpdate", 1),
            "Edit granted": lambda t: t.replace("WebFetch, Write", "WebFetch, Edit, Write", 1),
            "WebFetch dropped": lambda t: t.replace("WebFetch, ", "", 1),
            "the skill dropped": lambda t: t.replace("  - craftflow:verification-before-completion\n", "", 1),
            "attribution removed": lambda t: t.replace(ATTRIBUTION + "\n", "", 1),
            "attribution twice": lambda t: t.replace(ATTRIBUTION + "\n", ATTRIBUTION + "\n" + ATTRIBUTION + "\n", 1),
            "brief path changed": lambda t: t.replace(BRIEF, "brief.md"),
            "the .out-of-scope ban lost": lambda t: t.replace("never write `.out-of-scope/`", "may write `.out-of-scope/`"),
            "the tracker-posting ban lost": lambda t: t.replace("never post", "may post"),
            "the disclaimer rule lost": lambda t: t.replace("AI disclaimer", "note"),
            "branch switching allowed": lambda t: t.replace("git checkout", "git fetch"),
            "the wontfix STOP lost": lambda t: t.replace("wontfix is a STOP", "wontfix is fine"),
            "a shell variable": lambda t: t + "\nWrite to $TMPDIR.\n",
            "contract heading lost": lambda t: t.replace("### Router Contract (MACHINE-READABLE)", "### Contract"),
            "BRIEF_PATH dropped from the template": lambda t: t.replace("BRIEF_PATH", "BRIEF"),
            "the final-pass rule lost": lambda t: t.replace("No more grilling", "More grilling"),
            "completion rule lost": lambda t: t.replace("Completion is router-owned", "Completion is yours"),
            "the prefix-drives-routing statement lost": lambda t: t.replace("the router reads that prefix", "the router ignores that prefix"),
            "the write-guard statement lost": lambda t: t.replace("denied by the plugin write guard", "denied by nobody"),
            "the Bash-scope statement lost": lambda t: t.replace("The guard applies the same scope to your Bash calls", "Bash is unrestricted"),
            "the tracker-mutation clause lost": lambda t: t.replace("a tracker mutation", "a comment"),
            "the branch-change clause lost": lambda t: t.replace("a branch or repository change", "a rebase"),
            "the agent_type residual lost": lambda t: t.replace("a runtime payload without it is treated as the router", "the guard is airtight"),
            "the heading-structure rule lost": lambda t: t.replace("not inside a code fence or an HTML comment", "anywhere"),
            "the symlinked-folder rule lost": lambda t: t.replace("no folder from `.craftflow/triage/` down may be a symlink", "folders are free"),
            "the allow-list statement lost": lambda t: t.replace("as an allow-list of read-only commands", "as a deny-list"),
            "the deny-by-name statement lost": lambda t: t.replace("Every other command is denied by name", "Other commands are fine"),
            "the wrapper clause lost": lambda t: t.replace("an unknown wrapper (`env`, `timeout`, `xargs`)", "a wrapper"),
            "the interpreter clause lost": lambda t: t.replace("an interpreter (`python`, `node`, `perl`)", "a script"),
            "the gh api clause lost": lambda t: t.replace("`gh api` with a body, a non-GET method or `graphql`", "`gh api` with a body"),
            "the stash clause lost": lambda t: t.replace("`stash` other than `stash list`", "`stash`"),
            "the secrets residual lost": lambda t: t.replace("an allowed read command can still read a secret file", "reads are safe"),
            "the uuid residual lost": lambda t: t.replace("the `{workflow_uuid}` folder name is not pinned", "the folder is pinned"),
            "the no-tests residual lost": lambda t: t.replace("you cannot run the existing tests or the command from a report", "run the tests"),
            "the read-only reproduction rule lost": lambda t: t.replace("it runs no test runner, interpreter or script", "it runs the tests"),
            "the brief file rule lost": lambda t: t.replace("a non-empty regular file with an `## Acceptance criteria` heading", "a file"),
        }
        for label, fn in mutations.items():
            mutated = fn(text)
            check(f"control: {label} is caught", mutated != text and (problems(mutated) != [] or schema_matches_contract(mutated) != []), label)
    guard = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_contract_validate_pilot.py"), "--agent",
                            "triage-agent", "--file", str(SCHEMA)], capture_output=True, text=True)
    check("the pilot CLI accepts the agent name (and rejects a schema file as a contract)", guard.returncode == 1 and '"valid": false' in guard.stdout,
          guard.stdout + guard.stderr)
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
