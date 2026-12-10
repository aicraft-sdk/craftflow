"""Agent CLI discovery and the ~/.cursor install check for tests/live/cursor_agent_smoke.py (split out for size)."""

import json
import shutil
import subprocess
from pathlib import Path


def router_install(home):
    skill = home / ".cursor" / "skills" / "cursor-router"
    rule = home / ".cursor" / "rules" / "core" / "craftflow-router.mdc"
    info = {
        "router_skill_target": None,
        "router_rule": rule.exists(),
        "installed_version": None,
    }
    if skill.exists():
        real = skill.resolve()
        info["router_skill_target"] = str(real)
        for manifest in (
            real.parents[1] / ".cursor-plugin" / "plugin.json",
            real.parents[1] / ".claude-plugin" / "plugin.json",
        ):
            try:
                info["installed_version"] = json.loads(
                    manifest.read_text(encoding="utf-8")
                ).get("version")
                break
            except (OSError, ValueError):
                continue
    info["ok"] = skill.exists() and info["router_rule"]
    return info


def agent_command(agent_bin, flavor, prompt, model=""):
    """Headless command line. `grok` (Grok Build, formerly Cursor, since 2026-11-30) has no --trust or --force."""
    if flavor == "grok":
        cmd = [
            agent_bin,
            "-p",
            prompt,
            "--always-approve",
            "--output-format",
            "stream-json",
        ]
    else:
        cmd = [agent_bin, "-p", "--force", "--trust", "--output-format", "stream-json"]
    if model:
        cmd += ["--model", model]
    if flavor != "grok":
        cmd.append(prompt)
    return cmd


def find_agent(explicit):
    """The CLI to drive: --agent-bin / $CURSOR_AGENT_BIN, else grok, then the legacy agent and cursor-agent."""
    for name in [explicit] if explicit else ["grok", "agent", "cursor-agent"]:
        found = shutil.which(name)
        if found:
            return found, name
    if not explicit:
        # The grok installer puts it in ~/.grok/bin, which Git Bash's PATH may not include on Windows.
        for candidate in (
            Path.home() / ".grok" / "bin" / "grok.exe",
            Path.home() / ".grok" / "bin" / "grok",
        ):
            if candidate.is_file():
                return str(candidate), "grok"
    return None, explicit or "grok, agent or cursor-agent"


def agent_flavor(agent_bin):
    """`grok` when the CLI's help lists --always-approve (Grok Build 2.x), else `legacy` (cursor-agent)."""
    try:
        proc = subprocess.run(
            [agent_bin, "--help"],
            capture_output=True,
            text=True,
            timeout=60,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return "legacy"
    return (
        "grok"
        if "--always-approve" in (proc.stdout or "") + (proc.stderr or "")
        else "legacy"
    )


def login_problem(agent_bin, flavor):
    """A reason the CLI cannot run headless (Grok Build: `whoami` says not logged in), else None."""
    if flavor != "grok":
        return None
    try:
        proc = subprocess.run(
            [agent_bin, "whoami"],
            capture_output=True,
            text=True,
            timeout=60,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "whoami failed: %r" % exc
    text = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0 or "not logged in" in text.lower():
        return "not logged in (run `grok login`): %s" % text.strip()[:200]
    return None


def agent_version(agent_bin):
    try:
        proc = subprocess.run(
            [agent_bin, "--version"], capture_output=True, text=True, timeout=60
        )
        return (proc.stdout or proc.stderr).strip()[:200]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "error: %r" % exc
