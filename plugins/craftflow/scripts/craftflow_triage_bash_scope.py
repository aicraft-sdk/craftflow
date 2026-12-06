#!/usr/bin/env python3
"""Triage-agent Bash scope (H7, ADR 0075 DEC-3): an ALLOW-LIST over a hand-rolled shell lexer.

The triage-agent holds Bash only to read (`gh issue view`, `gh pr diff`, `git log`, `cat`, `grep` ...). Two hunts showed that a
deny-list over shlex tokens fails one new shape at a time, so this module inverts the rule: for a payload whose `agent_type` is the
triage-agent, EVERY command in the Bash text must be on the allow-list below and pass that command's strict option grammar;
anything else (an unknown command or wrapper, a variable assignment prefix, a dynamic command name, a construct the lexer cannot
classify) is DENIED, naming the command and the rule `triage-agent-bash-scope`.

Pure module, imported by `craftflow_triage_guard.py` (a sibling PreToolUse hook, which owns the `.craftflow/triage/{uuid}/` path rule and injects it as
`path_in_scope`, so there is one source of truth for the scope). Public surface: `check_command`, `TRIAGE_BASH_RULE`,
`TRIAGE_BASH_ALLOWLIST`, `TRIAGE_GIT_READ_SUBCOMMANDS`, `TRIAGE_GH_READ_VERBS`.

Lexer (in craftflow_triage_bash_lexer.py; the per-command grammars and the check context are in craftflow_triage_bash_commands.py, split out by the file-size ratchet): own state machine (not shlex). It splits segments on `; ;; & && | || |& newline ( )`, extracts `$(...)`, backticks,
`<(...)`, `>(...)` and `=(...)` (zsh) as nested segments that are checked recursively, reads heredoc bodies as data (an unquoted
delimiter body is still scanned for substitutions), and marks a word dynamic when it holds `$name`, `${...}`, `$'...'`, a
substitution or an unquoted brace expansion. Arithmetic expansion `$((...))` is not modelled and so denies. A word-start `#` comment is
DENIED (bash and zsh disagree about it, and a comment hides quotes and `<<` from the shell but not from the lexer).

Residuals (documented in ADR 0075 DEC-3): the guard keys on the payload `agent_type` (a payload without it is the router); an
allow-listed read command can still read secrets (`cat ~/.ssh/id_rsa`); the `{uuid}` is not pinned; repo-local git configuration
(`diff.external`, `core.pager`, aliases) can still run code when an allow-listed git command is used on a hostile repository
(`-c` and `--exec-path` are denied, repo config is not); `git status` refreshes the index.
"""
from __future__ import annotations

import re
from pathlib import Path

from craftflow_triage_bash_commands import (
    TRIAGE_GH_READ_VERBS, _Ctx, _date_violation, _find_violation, _mkdir_violation, _redirect_violation, _rg_violation,
    _sed_violation, _sort_violation, _uniq_violation, _gh_violation)
from craftflow_triage_bash_lexer import _Lexer, _Seg, _Unparsable

__all__ = ["check_command", "TRIAGE_BASH_RULE", "TRIAGE_BASH_ALLOWLIST", "TRIAGE_GIT_READ_SUBCOMMANDS", "TRIAGE_GH_READ_VERBS"]

TRIAGE_BASH_RULE = "triage-agent-bash-scope"

TRIAGE_GIT_READ_SUBCOMMANDS = frozenset({
    "log", "show", "diff", "status", "rev-parse", "ls-files", "ls-remote", "blame", "grep", "describe", "shortlog", "show-ref",
    "for-each-ref", "cat-file", "rev-list", "merge-base", "diff-tree", "name-rev",
})
# Allowed ONLY in explicit read-only forms (see `_git_form_violation`).
TRIAGE_GIT_FORM_SUBCOMMANDS = frozenset({"branch", "tag", "remote", "config", "stash", "reflog", "notes"})
# Commands whose arguments cannot write or run anything whatever they hold, so a dynamic ($VAR, substitution) argument is fine
# (a substitution's own commands are still checked as nested segments).
_DYNAMIC_OK = frozenset({"cat", "head", "tail", "grep", "ls", "wc", "cut", "tr", "jq", "echo", "printf", "test", "[", "basename",
                         "dirname", "pwd", "true", "false"})
TRIAGE_BASH_ALLOWLIST = frozenset(_DYNAMIC_OK | {"rg", "find", "sort", "uniq", "sed", "date", "mkdir", "git", "gh"})

_RESERVED_HEADS = frozenset({"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}"})
_MAX_COMMAND_CHARS = 20000
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^\]]*\])?\+?=")


# -- git ------------------------------------------------------------------------------------------------------------------
_GIT_DANGEROUS_LONG = ("--output", "--ext-diff", "--textconv", "--open-files-in-pager", "--upload-pack", "--exec", "--receive-pack",
                       "--exec-path", "--git-dir", "--work-tree", "--config-env")


def _git_danger(sub: str, rest: list) -> "str | None":
    for token in rest:
        if token.startswith("--"):
            name = token.split("=", 1)[0]
            if len(name) >= 3 and any(d.startswith(name) for d in _GIT_DANGEROUS_LONG):
                return f"git {sub} {token} writes a file or runs a program (abbreviations count)"
        elif sub == "grep" and token.startswith("-O"):
            return "git grep -O runs a pager program"
        if sub == "ls-remote" and "::" in token:
            return "git ls-remote with a remote-helper URL runs a program"
    return None


def _git_branch_tag(sub: str, rest: list) -> "str | None":
    if sub == "branch":
        long_ok = {"--list", "--show-current", "--all", "--remotes", "--verbose", "--contains", "--no-contains", "--merged",
                   "--no-merged", "--points-at", "--format", "--sort", "--color", "--no-color", "--abbrev", "--no-abbrev",
                   "--column", "--no-column", "--ignore-case"}
        short_ok = set("alrvi")
    else:
        long_ok = {"--list", "--points-at", "--contains", "--no-contains", "--merged", "--no-merged", "--sort", "--format",
                   "--color", "--no-color", "--column", "--no-column", "--ignore-case"}
        short_ok = set("lin")
    listish_long = {"--list", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at"}
    listish = False
    positional = False
    for token in rest:
        if token == "--":
            positional = True
        elif token.startswith("--"):
            name = token.split("=", 1)[0]
            if name not in long_ok:
                return f"git {sub} {token} is not an allow-listed read-only form"
            listish = listish or name in listish_long
        elif token.startswith("-") and len(token) > 1:
            for idx, ch in enumerate(token[1:], 1):
                if ch not in short_ok:
                    return f"git {sub} {token} is not an allow-listed read-only form (-{ch} changes the repository)"
                if ch == "l" or (sub == "tag" and ch == "n"):
                    listish = True
                if sub == "tag" and ch == "n":
                    break
        else:
            positional = True
    if positional and not listish:
        return f"git {sub} with a name creates or changes one (only --list/-l/--contains/--points-at forms are allowed)"
    return None


def _git_form_violation(sub: str, rest: list) -> "str | None":
    danger = _git_danger(sub, rest)
    if danger:
        return danger
    if sub in ("branch", "tag"):
        return _git_branch_tag(sub, rest)
    if sub == "remote":
        args = [a for a in rest]
        while args and args[0] in ("-v", "--verbose"):
            args = args[1:]
        if not args:
            return None
        if args[0] not in ("get-url", "show"):
            return f"git remote {args[0]} is not allow-listed (only -v, get-url and show)"
        allowed_flags = ("--push", "--all") if args[0] == "get-url" else ("-n",)
        for token in args[1:]:
            if token.startswith("-") and token not in allowed_flags:
                return f"git remote {args[0]} {token} is not allow-listed"
        return None
    if sub == "config":
        query = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l"}
        other = {"--local", "--global", "--system", "--worktree", "--show-origin", "--show-scope", "--name-only", "-z", "--null",
                 "--bool", "--int", "--bool-or-int", "--path", "--includes", "--no-includes"}
        seen_query = False
        positionals = 0
        for token in rest:
            name = token.split("=", 1)[0]
            if token in query:
                seen_query = True
            elif token in other or name == "--type":
                continue
            elif token.startswith("-"):
                return f"git config {token} is not allow-listed (only --get/--list reads)"
            else:
                positionals += 1
        if not seen_query:
            return "git config without --get/--list writes the repository configuration"
        if positionals > 2:
            return "git config read with too many operands"
        return None
    if sub in ("stash", "notes"):
        if rest and rest[0] in ("list", "show"):
            return None
        shown = f"git {sub} {rest[0]}" if rest else f"git {sub}"
        return f"{shown} is not allow-listed (only `git {sub} list` and `git {sub} show`; the bare form or another verb changes state)"
    if sub == "reflog":
        positionals = []
        skip = False
        for token in rest:
            if skip:
                skip = False
            elif token in ("-n", "--max-count"):
                skip = True
            elif not token.startswith("-"):
                positionals.append(token)
        if positionals and positionals[0] != "show":
            return f"git reflog {positionals[0]} is not allow-listed (only bare and show)"
        return None
    return f"git {sub} is not an allow-listed read-only form"


def _git_violation(words: list, ctx: _Ctx) -> "str | None":
    if any(w.dyn for w in words):
        return "git has a dynamic argument ($VAR, substitution, brace expansion) that cannot be checked"
    vals = [w.v for w in words]
    i = 0
    while i < len(vals):
        token = vals[i]
        if token in ("--no-pager", "--no-optional-locks"):
            i += 1
        elif token == "-C":
            if i + 1 >= len(vals):
                return "git -C has no directory"
            problem = ctx.inside_project(vals[i + 1])
            if problem:
                return problem
            i += 2
        elif token.startswith("-"):
            return f"git global option {token} is not allow-listed (only -C <project dir> and --no-pager; -c, --git-dir, --work-tree and --exec-path deny)"
        else:
            break
    if i >= len(vals):
        return "git with no subcommand is not allow-listed"
    sub, rest = vals[i], vals[i + 1:]
    if sub in TRIAGE_GIT_READ_SUBCOMMANDS:
        return _git_danger(sub, rest)
    if sub in TRIAGE_GIT_FORM_SUBCOMMANDS:
        return _git_form_violation(sub, rest)
    return (f"git {sub} is not an allow-listed read subcommand (allowed: {', '.join(sorted(TRIAGE_GIT_READ_SUBCOMMANDS))} and the "
            f"read-only forms of {', '.join(sorted(TRIAGE_GIT_FORM_SUBCOMMANDS))}); it may change the repository or run a program")


# -- one segment ----------------------------------------------------------------------------------------------------------
def _segment_violation(seg: _Seg, ctx: _Ctx) -> "str | None":
    words = seg.words
    start = 0
    while start < len(words) and not words[start].dyn and not words[start].quoted and words[start].v in _RESERVED_HEADS:
        start += 1
    words = words[start:]
    if not words:
        return None
    head = words[0]
    if head.dyn:
        return f"the command name {head.v!r} is dynamic ($VAR, substitution or brace expansion), so it cannot be checked ({TRIAGE_BASH_RULE} allows only literal allow-listed commands)"
    name = head.v
    if _ASSIGNMENT_RE.match(name):
        return f"the variable assignment {name!r} is not allowed ({TRIAGE_BASH_RULE}: assignments could hide a command name)"
    if name not in TRIAGE_BASH_ALLOWLIST:
        return (f"{name!r} is not on the triage-agent Bash allow-list ({TRIAGE_BASH_RULE}: read-only commands only: "
                f"{', '.join(sorted(TRIAGE_BASH_ALLOWLIST))}); wrappers, shells, interpreters, writers and unknown commands deny")
    args = words[1:]
    vals = [w.v for w in args]
    if name == "git":
        return _git_violation(args, ctx)
    if name == "gh":
        return _gh_violation(args)
    if name not in _DYNAMIC_OK and any(w.dyn for w in args):
        return f"{name} has a dynamic argument ($VAR, substitution, brace expansion) that cannot be checked"
    if name == "printf" and vals and vals[0].startswith("-v"):
        return "printf -v assigns a shell variable (it could replace PATH or another exported variable)"
    if name == "find":
        return _find_violation(vals)
    if name == "sort":
        return _sort_violation(vals)
    if name == "uniq":
        return _uniq_violation(vals)
    if name == "rg":
        return _rg_violation(vals)
    if name == "date":
        return _date_violation(vals)
    if name == "mkdir":
        return _mkdir_violation(vals, ctx, args)
    if name == "sed":
        return _sed_violation(vals)
    return None


def check_command(command: str, cwd: "Path | None", bases: list, path_in_scope) -> "str | None":
    """The named reason a triage-agent Bash `command` is out of scope, or None when every segment is allow-listed."""
    if len(command) > _MAX_COMMAND_CHARS:
        return f"the command is longer than {_MAX_COMMAND_CHARS} characters, so it cannot be checked"
    try:
        segments = _Lexer(command, 0).run()
    except _Unparsable as exc:
        return f"the command could not be parsed ({exc}), so it cannot be checked"
    except RecursionError:
        return "the command could not be parsed (nesting), so it cannot be checked"
    ctx = _Ctx(cwd, bases, path_in_scope)
    for seg in segments:
        violation = _segment_violation(seg, ctx)
        if violation:
            return violation
        for op, target in seg.redirs:
            violation = _redirect_violation(op, target, ctx)
            if violation:
                return violation
    return None
