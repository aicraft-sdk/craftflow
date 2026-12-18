#!/usr/bin/env python3
"""Big-output guard: keep whole-file dumps out of the context window.

Called from craftflow_pretooluse_guard.py (Read and Bash matchers, no hook
entry of its own). It denies two shapes, both only for a regular file over
``BIG_OUTPUT_BYTES``:

- a Read with no ``offset``, ``limit`` or ``pages`` (images, PDFs and
  notebooks are left alone: Read already handles them specially);
- a bare one-file dump in Bash: ``cat FILE`` or ``tail -n +N FILE`` /
  ``tail +N FILE`` with no pipe, redirect, chain or substitution.

The deny names the ranged alternatives. Repeating the exact same call once
is allowed, so an agent that really needs the whole file is never stuck:
the guard costs one turn, at most once per file per session.

Pure helpers only; the caller owns mode (``bigOutputGuard`` in
config/hook-mode.json), logging and the deny. Concept borrowed from
context-mode's PreToolUse output guard (ELv2; idea only, no code copied).
"""
from __future__ import annotations

import os

BIG_OUTPUT_BYTES = 16 * 1024

# Read renders these itself (images, PDF pages, notebook cells).
_READ_SPECIAL_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".svg",
    ".pdf", ".ipynb",
)

# Any of these means the command is not a bare one-file dump (its output is
# piped, redirected, chained or built dynamically), so it is left alone.
_SHELL_META = ("|", ";", "&", "<", ">", "`", "$(", "\n", "\r")


def _file_size(path: str) -> int:
    """Size of a regular file, or -1 when it is missing, not a regular file,
    or unreadable. Never raises."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return -1
    import stat as _stat

    return st.st_size if _stat.S_ISREG(st.st_mode) else -1


_SKILLS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills") + os.sep


def _own_skill_file(path: str) -> bool:
    """The plugin's own skill and reference prose: the router must load it whole (router-protocol.md is 17 KB), so
    capping it only costs a wasted deny per run (2026-12-17 bench: 5 of 5 runs)."""
    return os.path.abspath(path).startswith(_SKILLS_DIR)


def _ranged(value) -> bool:
    return value is not None and value != ""


def read_target(tool_input: dict) -> "tuple[str, int] | None":
    """(path, size) when a Read would load a whole big text file, else None."""
    if not isinstance(tool_input, dict):
        return None
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str) or not file_path:
        return None
    if any(_ranged(tool_input.get(k)) for k in ("offset", "limit", "pages")):
        return None
    if file_path.lower().endswith(_READ_SPECIAL_SUFFIXES) or _own_skill_file(file_path):
        return None
    size = _file_size(file_path)
    if size <= BIG_OUTPUT_BYTES:
        return None
    return file_path, size


def _tail_from_start(args: list) -> "tuple[bool, list]":
    """(dumps_from_a_line_number, operands) for tail's arguments."""
    from_start = False
    operands = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-n", "--lines") and i + 1 < len(args):
            from_start = from_start or args[i + 1].startswith("+")
            i += 2
            continue
        if a.startswith("--lines="):
            from_start = from_start or a[len("--lines="):].startswith("+")
        elif a.startswith("-n") and len(a) > 2:
            from_start = from_start or a[2:].startswith("+")
        elif a.startswith("+") and a[1:].isdigit():
            from_start = True
        elif a.startswith("-"):
            pass
        else:
            operands.append(a)
        i += 1
    return from_start, operands


def bash_target(command, cwd) -> "tuple[str, int, str] | None":
    """(path, size, verb) when a Bash command is a bare dump of one big file."""
    if not isinstance(command, str):
        return None
    text = command.strip()
    if not text or len(text) > 4096 or any(m in text for m in _SHELL_META):
        return None
    import shlex

    try:
        tokens = shlex.split(text)
    except ValueError:
        return None
    if not tokens:
        return None
    verb = os.path.basename(tokens[0])
    args = tokens[1:]
    if verb == "cat":
        operands = [a for a in args if a == "-" or not a.startswith("-")]
    elif verb == "tail":
        from_start, operands = _tail_from_start(args)
        if not from_start:
            return None
    else:
        return None
    if len(operands) != 1 or operands[0] == "-":
        return None
    path = operands[0]
    if not os.path.isabs(path) and isinstance(cwd, str) and cwd:
        path = os.path.join(cwd, path)
    size = _file_size(path)
    if size <= BIG_OUTPUT_BYTES:
        return None
    return operands[0], size, verb


def deny_message(path: str, size: int, verb: str = "Read") -> str:
    kib = size // 1024
    how = "a full Read" if verb == "Read" else f"a bare `{verb}` of the whole file"
    return (
        f"CRAFTFLOW big-output guard: {path} is {kib} KB, over the "
        f"{BIG_OUTPUT_BYTES // 1024} KB cap for {how}. Load only what you need: "
        "Read with offset/limit (for example limit 200), `sed -n 'A,Bp' FILE`, "
        "`head -n 200 FILE`, or Grep for the symbol or text first. If you really "
        "need the whole file, repeat the same call once and it will be allowed."
    )


def guard(data: dict, mode: dict, tool_name: str, tool_input: dict) -> bool:
    """Hook entry used by craftflow_pretooluse_guard.py. Denies (prints the
    PreToolUse deny JSON) and returns True for a whole-file dump of a big
    file. Fail-open: any error allows the call and logs one event. The same
    call repeated once is allowed, using the shared per-session denial
    tracker under a `big-output:` key; it is not cleared afterwards, so the
    file stays readable in full for the tracker's TTL instead of alternating
    deny/allow."""
    from craftflow_hooklib import log_event, pretool_deny, record_denial, resolve_toggle_decision

    try:
        mode_value = mode.get("bigOutputGuard", "block")
        if mode_value == "off":
            return False
        if tool_name == "Read":
            hit = read_target(tool_input)
            if hit is None:
                return False
            path, size = hit
            verb = "Read"
        else:
            hit = bash_target(tool_input.get("command"), data.get("cwd"))
            if hit is None:
                return False
            path, size, verb = hit
        session_id = data.get("session_id") if isinstance(data.get("session_id"), str) else None
        should_block, decision = resolve_toggle_decision(mode_value)
        if should_block:
            count, _escalated = record_denial(session_id, f"big-output:{verb}:{path}")
            if count >= 2:
                should_block, decision = False, "allow-repeat"
        log_event(
            "plugin_pretooluse_guard",
            {"event": "pretool_guard", "tool_name": tool_name, "path": path, "size": size,
             "decision": decision, "reason": "big-output"},
        )
        if should_block:
            pretool_deny(deny_message(path, size, verb))
        return should_block
    except Exception as exc:
        log_event(
            "plugin_pretooluse_guard",
            {"event": "pretool_guard_parse_error", "command_name": "big_output_guard",
             "error": repr(exc), "reason": "skipped_big_output_check"},
        )
        return False
