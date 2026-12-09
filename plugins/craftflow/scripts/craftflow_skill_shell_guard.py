#!/usr/bin/env python3
"""PreSkillShellCommand guard: checks shell commands that a skill runs while it loads.

A skill file can embed commands (``!`cmd` `` or a ```! block) that Claude Code runs as the
skill loads. PreToolUse hooks never fire for those, so Craftflow's Bash guards never see them:
any installed plugin's skill could run `rm -rf /` or read `.env` unchecked. This hook runs on
the PreSkillShellCommand event (Claude Code 2.1.332 or later; older versions ignore the entry)
and denies:

- the safe-shell guard's catastrophic patterns (Bash only, same checks as
  craftflow_safe_shell_guard.py, failing closed on unparseable quoting);
- reads of credential locations (.env files, ~/.ssh, ~/.aws, key files, printenv, ...);
- a download piped into an interpreter (curl ... | sh, irm ... | iex);
- destructive PowerShell commands against a drive root or the home folder.

Mode key `skillShellGuard` in config/hook-mode.json: block (default), audit, off. The hook is
registered with onFailure "block", and an internal error denies, so it fails closed.
Claude Code only: Cursor has no skill-injected commands.
"""
from __future__ import annotations

import json
import re

MAX_COMMAND = 64 * 1024
EVENT = "PreSkillShellCommand"

_PATH_START = r"""(?:^|(?<=[\s'"=/\\:<]))"""
_PATH_END = r"""(?=$|[\s'";|&)>])"""

CREDENTIAL_PATTERNS = [
    (re.compile(_PATH_START + r"\.env(?:\.(?!(?:example|sample|template|dist)" + _PATH_END + r")[\w.-]+)?" + _PATH_END, re.I),
     ".env file"),
    (re.compile(r"\.ssh[/\\]", re.I), "~/.ssh"),
    (re.compile(r"\.aws[/\\]", re.I), "~/.aws"),
    (re.compile(r"\.gnupg[/\\]", re.I), "~/.gnupg"),
    (re.compile(r"\.kube[/\\]config", re.I), "kube config"),
    (re.compile(r"\.docker[/\\]config\.json", re.I), "docker config"),
    (re.compile(_PATH_START + r"\.(?:npmrc|pypirc|netrc|git-credentials)" + _PATH_END, re.I), "credentials file"),
    (re.compile(r"\bid_(?:rsa|ed25519|ecdsa|dsa)\b", re.I), "SSH private key"),
    (re.compile(r"[\w-]\.(?:pem|key|p12|pfx|tfstate)" + _PATH_END, re.I), "key or state file"),
    (re.compile(r"/proc/[^\s/]+/environ", re.I), "process environment"),
    (re.compile(r"(?:^|[\s;|&(])printenv\b", re.I), "printenv"),
    (re.compile(r"\b(?:Get-ChildItem|gci|dir|ls)\s+env:", re.I), "PowerShell env: drive"),
]

PIPE_TO_INTERPRETER = re.compile(
    r"\b(?:curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b[^|\n]*\|\s*(?:sudo\s+)?"
    r"(?:sh|bash|zsh|dash|ksh|python3?|node|iex|Invoke-Expression)\b",
    re.I,
)

_PS_ROOT = r"""['"]?(?:[A-Za-z]:[\\/]?|/|~|\$HOME|\$env:USERPROFILE)['"]?(?=$|[\s;|&)])"""
PS_DESTRUCTIVE = [
    re.compile(r"\b(?:Format-Volume|Clear-Disk)\b", re.I),
    re.compile(r"\b(?:Remove-Item|rm|del|rd|rmdir|ri)\b(?=[^;|&\n]*(?:-Recurse\b|\s/s\b))[^;|&\n]*\s" + _PS_ROOT, re.I),
]


def _bash_catastrophic(command: str) -> list:
    import craftflow_safe_shell_guard as ssg

    catastrophic: list = []
    if ssg._matches_fork_bomb(command):
        catastrophic.append("shell fork-bomb pattern")
    stripped = ssg._strip_heredoc_bodies(command)
    scan_text, bodies = stripped if stripped is not None else (command, [])
    texts = [(scan_text, 0)] + [(call, 1) for body in bodies for call in ssg._extract_embedded_calls(body)]
    for text, depth in texts:
        subcommands = ssg._split_subcommands(text)
        if subcommands is None:
            catastrophic.append("cannot parse command (unbalanced quoting); failing closed")
            continue
        for tokens in subcommands:
            ssg._check_tokens(tokens, "off", catastrophic, [], depth=depth)
    return catastrophic


def reasons_for(tool_name: str, command: str) -> list:
    """Why this skill-injected command must not run; an empty list allows it. No I/O."""
    if not command.strip():
        return []
    if len(command) > MAX_COMMAND:
        return ["command too long to verify"]
    reasons: list = []
    if tool_name != "PowerShell":
        reasons += _bash_catastrophic(command)
    for pattern, what in CREDENTIAL_PATTERNS:
        if pattern.search(command):
            reasons.append(f"reads a credential location: {what}")
    if PIPE_TO_INTERPRETER.search(command):
        reasons.append("pipes a download into an interpreter")
    if tool_name == "PowerShell" and any(p.search(command) for p in PS_DESTRUCTIVE):
        reasons.append("destructive PowerShell command")
    return list(dict.fromkeys(reasons))


def _deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": EVENT, "permissionDecision": "deny", "permissionDecisionReason": reason}}))


def _log(data: dict, command: str, decision: str, reasons: list) -> None:
    from craftflow_hooklib import log_event

    log_event("plugin_skill_shell_guard", {
        "tool_name": data.get("tool_name"), "command": command[:500],
        "command_name": data.get("command_name"), "command_source": data.get("command_source"),
        "invoked_by": data.get("invoked_by"), "decision": decision, "reason": "; ".join(reasons),
    })


def main() -> int:
    from craftflow_hooklib import load_input

    data = load_input()
    if data.get("hook_event_name") != EVENT:
        return 0
    skill = data.get("command_name") or "unknown"
    command = ""
    try:
        from craftflow_hooklib import load_mode

        command = (data.get("tool_input") or {}).get("command")
        if not isinstance(command, str) or not command:
            return 0
        mode = load_mode().get("skillShellGuard", "block")
        if mode == "off":
            return 0
        reasons = reasons_for(str(data.get("tool_name") or "Bash"), command)
        if not reasons:
            return 0
        decision = "deny" if mode != "audit" else "audit"
        _log(data, command, decision, reasons)
        if decision == "deny":
            _deny(f"CRAFTFLOW skill-shell guard blocked a command that skill '{skill}' runs while loading "
                  f"({'; '.join(reasons)}). Run it yourself outside the session if it is intended.")
        return 0
    except Exception as exc:  # fail closed: an unverified command must not run
        try:
            _log(data, command if isinstance(command, str) else "", "deny", [f"guard error: {exc!r}"])
        except Exception:
            pass
        _deny(f"CRAFTFLOW skill-shell guard could not check a command that skill '{skill}' runs while "
              "loading (guard error; failing closed).")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
