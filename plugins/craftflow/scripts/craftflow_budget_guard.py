#!/usr/bin/env python3
"""craftflow_budget_guard.py -- PreToolUse and Stop hook that enforces the opt-in hard budget.

Inert without a budget.json (see craftflow_budget.py): the hook then exits before touching the
transcript or the events log. With limits it measures the session (throttled to one measurement per
USAGE_TTL_S seconds, cached in the session state file) and acts on the tier:

  warn      one systemMessage per session (on the first tool call at or past `warn_at`)
  exceeded  PreToolUse denies everything except what saves the work: read-only tools, writes under
            <project>/.craftflow/, a plain `git status|diff|log|show|add|commit|stash`, and the budget CLI
            itself. Agent dispatches and MCP tools are denied. Stop then ends the run with the reason.

Mode (config/hook-mode.json `budget`): enforce (default) | audit (tell, never deny) | off.
Fail-open: any problem means exit 0 with no stdout. A bad config line is reported as a warning on the
first tool call of the session. Cost lags the transcript by about one model call, so a cap can be
overshot by that much.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import craftflow_budget as cb

USAGE_TTL_S = 10
READ_ONLY_TOOLS = frozenset({"Read", "Grep", "Glob", "LSP", "ToolSearch", "WebFetch", "WebSearch",
                             "TaskList", "TaskGet", "TaskOutput", "ListMcpResourcesTool", "ReadMcpResourceTool"})
WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
GIT_SAFE = frozenset({"status", "diff", "log", "show", "add", "commit", "stash", "branch", "rev-parse"})
SHELL_META = frozenset("$`<>|&;\n\r()\\")
BUDGET_CLI = "craftflow_budget.py"


def _under(path, base):
    try:
        resolved = Path(os.path.realpath(path))
        return base == resolved or base in resolved.parents
    except (OSError, ValueError):
        return False


def bash_allowed(command):
    """True for a single plain git command from GIT_SAFE, or this budget CLI. No shell metacharacters."""
    import shlex
    if not isinstance(command, str) or not command.strip() or SHELL_META & set(command):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if not words:
        return False
    if words[0] == "git":
        rest = [w for w in words[1:] if not w.startswith("-")]
        return bool(rest) and rest[0] in GIT_SAFE and "push" not in words and "reset" not in words
    return os.path.basename(words[0]) in ("python", "python3", "py") and len(words) > 1 \
        and os.path.basename(words[1]) == BUDGET_CLI


def tool_allowed(tool_name, tool_input, root):
    """(allowed, why). Applies only once the budget is exceeded."""
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if tool_name in READ_ONLY_TOOLS:
        return True, ""
    if tool_name in WRITE_TOOLS:
        target = tool_input.get("file_path") or tool_input.get("notebook_path")
        if isinstance(target, str) and _under(target, Path(os.path.realpath(root / ".craftflow"))):
            return True, ""
        return False, "writes are limited to .craftflow/ once the budget is spent"
    if tool_name in ("Bash", "PowerShell"):
        if bash_allowed(tool_input.get("command")):
            return True, ""
        return False, "only plain git status/diff/log/show/add/commit/stash and the budget command run now"
    if tool_name in ("Agent", "Task"):
        return False, "no new subagents once the budget is spent"
    return False, "tool " + str(tool_name) + " is not allowed once the budget is spent"


def _extend_hint(session_id, items):
    script = Path(__file__).resolve().parent / BUDGET_CLI
    hit = next((i for i in items if i["level"] == "exceeded"), None)
    key = hit["limit"] if hit else "max_cost_usd"
    amount = {"max_cost_usd": "5", "max_turns": "20", "max_subagents": "5", "max_wall_minutes": "30"}[key]
    return ("To continue, raise it for this session only: python3 \"" + str(script) + "\" --session-id "
            + str(session_id) + " --extend " + key + " " + amount)


def _measure(root, data, now):
    """Cached usage for this session (throttled). Returns (usage, state)."""
    sid = data.get("session_id")
    state = cb.read_state(root, sid)
    cached = state.get("usage")
    if isinstance(cached, dict) and isinstance(state.get("at"), (int, float)) and 0 <= now - state["at"] < USAGE_TTL_S:
        return cached, state
    import craftflow_hooklib as hooklib
    prices = None
    try:
        with open(str(hooklib.plugin_config_dir() / "model-prices.json"), "r", encoding="utf-8") as fh:
            prices = json.load(fh)
    except (OSError, ValueError):
        pass
    log = str(hooklib.state_root(root) / "craftflow-hook-events.log")
    usage = cb.gather_usage(data, log, prices)
    state["usage"], state["at"] = usage, now
    return usage, state


def decide(data, event, environ, now):
    """The hook output dict for one payload, or None. Writes the session state when it changes."""
    limits, warnings, root = cb.load_limits(data, environ)
    if not cb.has_limits(limits):
        return None
    import craftflow_hooklib as hooklib
    mode = cb.resolve_mode(hooklib.load_mode().get("budget"))
    sid = data.get("session_id")
    if mode == "off" or not cb._safe_session(sid):
        return None
    limits = cb.apply_extension(limits, cb.read_extension(root, sid))
    usage, state = _measure(root, data, now)
    result = cb.evaluate(limits, usage)
    level = result["level"]
    notes = []
    if warnings and not state.get("warned_config"):
        notes += ["craftflow budget config: " + w for w in warnings]
        state["warned_config"] = True
    line = cb.describe(result)
    out = None
    if level == "exceeded" and event == "Stop":
        reason = "craftflow budget reached (" + line + "). " + _extend_hint(sid, result["items"])
        if mode == "enforce":
            out = {"continue": False, "stopReason": reason, "systemMessage": reason}
        else:
            notes.append("craftflow budget (audit, not enforced): " + reason)
    elif level == "exceeded" and event == "PreToolUse":
        allowed, why = tool_allowed(data.get("tool_name"), data.get("tool_input"), root)
        if mode == "audit":
            if state.get("notified") != "exceeded":
                notes.append("craftflow budget (audit, not enforced): reached (" + line + ")")
        elif not allowed:
            reason = ("craftflow budget reached (" + line + "): " + why + ". "
                      + _extend_hint(sid, result["items"]))
            out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": reason}}
    elif level == "warn" and state.get("notified") not in ("warn", "exceeded"):
        notes.append("craftflow budget warning: " + line + ". " + _extend_hint(sid, result["items"]))
    if level != "none" and LEVELS_RANK[level] > LEVELS_RANK.get(state.get("notified"), 0):
        state["notified"] = level
    if notes:
        out = dict(out or {})
        joined = "\n".join(notes)
        out["systemMessage"] = (out["systemMessage"] + "\n" + joined) if out.get("systemMessage") else joined
    cb.write_state(root, sid, state)
    return out


LEVELS_RANK = {"none": 0, "warn": 1, "exceeded": 2}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    event = "Stop" if "--stop" in argv else "PreToolUse"
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            return 0
        out = decide(data, event, os.environ, time.time())
        if out:
            sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
    except (OSError, ValueError, TypeError, LookupError, AttributeError, ArithmeticError,
            RuntimeError, RecursionError, ImportError) as exc:  # fail-open: a broken meter must never block a session
        try:
            print("craftflow_budget_guard: skipped (" + type(exc).__name__ + ")", file=sys.stderr)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
