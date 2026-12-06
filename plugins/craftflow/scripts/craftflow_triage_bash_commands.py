#!/usr/bin/env python3
"""Triage-agent Bash scope, part 2: the per-command grammars (redirects, find, sort, uniq, rg, date, mkdir, sed, gh) and
the check context (H7, ADR 0075 DEC-3). Split out of craftflow_triage_bash_scope.py by the file-size ratchet; behaviour
unchanged. Public surface is craftflow_triage_bash_scope.py's."""
from __future__ import annotations

from pathlib import Path

from craftflow_triage_bash_lexer import _Word

_NULL_TARGETS = frozenset({"/dev/null", "/dev/stderr", "/dev/stdout"})
TRIAGE_GH_READ_VERBS = {
    "issue": frozenset({"view", "list"}),
    "pr": frozenset({"view", "list", "diff", "checks", "status"}),
}


class _Ctx:
    def __init__(self, cwd: "Path | None", bases: list, path_in_scope):
        self.cwd, self.bases, self.path_in_scope = cwd, bases, path_in_scope

    def resolve(self, token: str):
        return (self.cwd / token).resolve()

    def inside_project(self, token: str) -> "str | None":
        if self.cwd is None:
            return f"git -C {token} cannot be resolved without a working directory"
        try:
            resolved = self.resolve(token)
        except (OSError, RuntimeError, ValueError):
            return f"git -C {token} could not be resolved"
        for base in self.bases:
            try:
                resolved.relative_to(base.resolve())
                return None
            except (ValueError, OSError, RuntimeError):
                continue
        return f"git -C {token} points outside the project"

    def target_violation(self, word: _Word, dir_ok: bool = False) -> "str | None":
        """None when writing `word` is allowed (a null device or inside `.craftflow/triage/{uuid}/`), else the named reason."""
        token = word.v
        if token in _NULL_TARGETS and not word.dyn:
            return None
        if not token or word.dyn or any(ch in word.unq for ch in "*?["):
            return f"write target {token!r} is dynamic, empty or a glob, so it cannot be checked"
        if self.cwd is None:
            return f"write target {token!r} cannot be resolved without a working directory"
        try:
            resolved = self.resolve(token)
        except (OSError, RuntimeError, ValueError):
            return f"write target {token!r} could not be resolved"
        if self.path_in_scope(resolved, self.bases, dir_ok):
            return None
        return f"write target {token} is outside .craftflow/triage/{{uuid}}/"


def _redirect_violation(op: str, target: _Word, ctx: _Ctx) -> "str | None":
    if op in ("<", "<&"):
        return None  # reads (and input fd duplication) write nothing
    if op in (">&",) and (target.v.isdigit() or target.v == "-") and not target.dyn:
        return None  # fd duplication (`2>&1`), not a file
    violation = ctx.target_violation(target)
    return f"redirect {op}: {violation}" if violation else None


def _find_violation(vals: list) -> "str | None":
    for token in vals:
        if token in ("-exec", "-execdir", "-ok", "-okdir", "-delete") or token.startswith(("-fprint", "-fls")):
            return f"find {token} writes or runs commands"
    return None


_SORT_SHORT = set("bcCdfghiMnrRsuVzm")
_SORT_LONG = frozenset({
    "--reverse", "--numeric-sort", "--unique", "--ignore-case", "--version-sort", "--human-numeric-sort", "--general-numeric-sort",
    "--month-sort", "--stable", "--dictionary-order", "--ignore-nonprinting", "--ignore-leading-blanks", "--check", "--merge",
    "--zero-terminated", "--key", "--field-separator",
})


def _sort_violation(vals: list) -> "str | None":
    skip = False
    for token in vals:
        if skip:
            skip = False
        elif token == "--":
            return None
        elif token.startswith("--"):
            name, eq, _ = token.partition("=")
            if name not in _SORT_LONG:
                return f"sort option {token} is not allow-listed (it may write or run a program; --output, -o and --compress-program deny)"
            skip = name in ("--key", "--field-separator") and not eq
        elif token.startswith("-") and len(token) > 1:
            for idx, ch in enumerate(token[1:], 1):
                if ch in "kt":
                    skip = idx == len(token) - 1
                    break
                if ch not in _SORT_SHORT:
                    return f"sort option -{ch} is not allow-listed (-o writes a file)"
    return None


def _uniq_violation(vals: list) -> "str | None":
    positional = 0
    skip = False
    for token in vals:
        if skip:
            skip = False
        elif token.startswith("-") and len(token) > 1:
            skip = token in ("-f", "-s", "-w")
        else:
            positional += 1
    if positional > 1:
        return "uniq with a second operand writes that file"
    return None


def _rg_violation(vals: list) -> "str | None":
    for token in vals:
        if token.startswith(("--pre", "--hostname-bin")):
            return f"rg {token} runs a program"
    return None


def _date_violation(vals: list) -> "str | None":
    for token in vals:
        if token.startswith("+") or token in ("-u", "--utc", "--universal", "-R", "--rfc-email") or token.startswith(("-I", "--iso-8601", "--rfc-3339")):
            continue
        return f"date {token} is not allow-listed (setting the clock is denied)"
    return None


def _mkdir_violation(vals: list, ctx: _Ctx, words: list) -> "str | None":
    if not vals or vals[0] != "-p" or len(vals) < 2:
        return "mkdir is allow-listed only as `mkdir -p .craftflow/state` or `mkdir -p .craftflow/triage/{uuid}`"
    for word in words[1:]:
        if word.v.startswith("-"):
            return f"mkdir option {word.v} is not allow-listed"
        if ctx.cwd is None:
            return f"mkdir {word.v} cannot be resolved without a working directory"
        try:
            resolved = ctx.resolve(word.v)
        except (OSError, RuntimeError, ValueError):
            return f"mkdir {word.v} could not be resolved"
        if any(resolved == base.resolve() / ".craftflow" / "state" for base in ctx.bases):
            continue
        if not ctx.path_in_scope(resolved, ctx.bases, True):
            return f"mkdir {word.v} is outside .craftflow/state and .craftflow/triage/{{uuid}}/"
    return None


# -- sed: a script is allowed only when it parses with a small safe grammar --------------------------------------------------
_SED_SIMPLE = set("pdqQ=nNDPgGhHxl")


def _sed_script_violation(script: str) -> "str | None":
    s, n = script, len(script)
    i = 0

    def regex_end(pos: int, delim: str):
        """Index of the closing `delim` of a regex starting at `pos`; None when absent or the delimiter sits inside a bracket."""
        while pos < n:
            ch = s[pos]
            if ch == "\\":
                pos += 2
            elif ch == delim:
                return pos
            elif ch == "[":
                pos += 1
                if pos < n and s[pos] == "^":
                    pos += 1
                if pos < n and s[pos] == "]":
                    pos += 1
                while pos < n and s[pos] != "]":
                    if s[pos] == delim:
                        return None
                    if s[pos] == "[" and pos + 1 < n and s[pos + 1] in ":.=":
                        end = s.find(s[pos + 1] + "]", pos + 2)
                        if end < 0:
                            return None
                        pos = end + 2
                    else:
                        pos += 1
                pos += 1
            else:
                pos += 1
        return None

    def part_end(pos: int, delim: str):
        while pos < n:
            if s[pos] == "\\":
                pos += 2
            elif s[pos] == delim:
                return pos
            else:
                pos += 1
        return None

    def address(pos: int):
        if pos >= n:
            return None
        ch = s[pos]
        if ch.isdigit():
            while pos < n and s[pos].isdigit():
                pos += 1
            if pos < n and s[pos] == "~":
                pos += 1
                while pos < n and s[pos].isdigit():
                    pos += 1
            return pos
        if ch == "$":
            return pos + 1
        if ch in "+~" and pos + 1 < n and s[pos + 1].isdigit():
            pos += 1
            while pos < n and s[pos].isdigit():
                pos += 1
            return pos
        if ch == "/" or ch == "\\":
            delim = "/" if ch == "/" else s[pos + 1:pos + 2]
            if not delim or delim in "\n\\":
                return None
            end = regex_end(pos + (1 if ch == "/" else 2), delim)
            if end is None:
                return None
            pos = end + 1
            while pos < n and s[pos] in "IM":
                pos += 1
            return pos
        return None

    while True:
        while i < n and s[i] in " \t\n;":
            i += 1
        if i >= n:
            return None
        nxt = address(i)
        if nxt is not None:
            i = nxt
            while i < n and s[i] in " \t":
                i += 1
            if i < n and s[i] == ",":
                i += 1
                while i < n and s[i] in " \t":
                    i += 1
                nxt = address(i)
                if nxt is None:
                    return "a sed address range is not in the allow-listed grammar"
                i = nxt
        while i < n and s[i] in " \t":
            i += 1
        while i < n and s[i] == "!":
            i += 1
            while i < n and s[i] in " \t":
                i += 1
        if i >= n:
            return "a sed address with no command"
        cmd = s[i]
        i += 1
        if cmd in _SED_SIMPLE:
            if cmd in "qQl":
                while i < n and s[i].isdigit():
                    i += 1
        elif cmd in "{}":
            continue
        elif cmd in "sy":
            delim = s[i:i + 1]
            if not delim or delim in "\n\\ \t;":
                return f"a sed {cmd} command with an unusable delimiter"
            first = (regex_end(i + 1, delim) if cmd == "s" else part_end(i + 1, delim))
            if first is None:
                return f"a sed {cmd} command is not in the allow-listed grammar (delimiter inside a bracket, or unterminated)"
            second = part_end(first + 1, delim)
            if second is None:
                return f"a sed {cmd} command is unterminated"
            i = second + 1
            if cmd == "s":
                while i < n and (s[i] in "gpiImM" or s[i].isdigit()):
                    i += 1
        else:
            return f"sed command {cmd!r} is not allow-listed (w, W, e, r, R, a, i, c and f write or run things)"
        if i < n and s[i] not in " \t\n;}":
            return f"sed script text {s[i:i + 12]!r} after a command is not allow-listed (an s flag such as w or e writes or runs)"


_SED_NOARG = set("nErszu")
_SED_LONG = ("--quiet", "--silent", "--regexp-extended", "--separate", "--null-data", "--unbuffered", "--posix", "--sandbox")


def _sed_violation(vals: list) -> "str | None":
    scripts: list = []
    positionals: list = []
    only_files = False
    i = 0
    while i < len(vals):
        token = vals[i]
        i += 1
        if only_files or token == "-" or not token.startswith("-"):
            positionals.append(token)
            continue
        if token == "--":
            only_files = True
            continue
        if token.startswith("--"):
            name, eq, val = token.partition("=")
            if name in _SED_LONG:
                continue
            if name == "--expression":
                if eq:
                    scripts.append(val)
                elif i < len(vals):
                    scripts.append(vals[i])
                    i += 1
                else:
                    return "sed --expression has no script"
                continue
            return f"sed option {token} is not allow-listed (--in-place and -f write or run things)"
        for idx, ch in enumerate(token[1:], 1):
            if ch == "e":
                rest = token[idx + 1:]
                if rest:
                    scripts.append(rest)
                elif i < len(vals):
                    scripts.append(vals[i])
                    i += 1
                else:
                    return "sed -e has no script"
                break
            if ch not in _SED_NOARG:
                return f"sed option -{ch} is not allow-listed (-i edits in place; -f runs a script file)"
    if not scripts:
        if not positionals:
            return "sed has no script to check"
        scripts.append(positionals[0])
    for script in scripts:
        problem = _sed_script_violation(script)
        if problem:
            return problem
    return None


# -- gh -------------------------------------------------------------------------------------------------------------------
_GH_VALUE_LETTERS = "RLslAaSBHmqtpi"
_GH_API_VALUE_LETTERS = "XHqtp"


def _gh_flag_violation(rest: list) -> "str | None":
    for token in rest:
        if token == "--":
            return None
        if token.startswith("--"):
            if token.partition("=")[0] == "--web":
                return "gh -w/--web opens a browser and is not allowed"
        elif token.startswith("-") and len(token) > 1:
            for ch in token[1:]:
                if ch in _GH_VALUE_LETTERS:
                    break
                if ch == "w":
                    return "gh -w/--web opens a browser and is not allowed"
    return None


def _accept_header(value: str) -> bool:
    return value.strip().lower().startswith("accept:") and "\n" not in value and "\r" not in value


def _gh_api_violation(vals: list) -> "str | None":
    endpoints: list = []
    method = None
    i = 0
    while i < len(vals):
        token = vals[i]
        value = None
        if token == "--":
            endpoints.extend(vals[i + 1:])
            break
        if token.startswith("--"):
            name, eq, val = token.partition("=")
            if name in ("--field", "--raw-field", "--input"):
                return f"gh api {name} sends a request body and mutates the tracker"
            if name in ("--paginate", "--slurp", "--include", "--silent", "--verbose"):
                i += 1
                continue
            if name in ("--method", "--jq", "--template", "--hostname", "--cache", "--preview", "--header"):
                if eq:
                    value = val
                elif i + 1 < len(vals):
                    value = vals[i + 1]
                    i += 1
                else:
                    return f"gh api {name} has no value"
                if name == "--method":
                    method = value
                elif name == "--header" and not _accept_header(value):
                    return "gh api --header is allowed only for a one-line Accept header (a method-override header mutates)"
                i += 1
                continue
            return f"gh api option {token} is not allow-listed"
        if token.startswith("-") and len(token) > 1:
            for idx, ch in enumerate(token[1:], 1):
                if ch in "fF":
                    return f"gh api -{ch} sends a request body and mutates the tracker (any spelling, attached or clustered)"
                if ch in _GH_API_VALUE_LETTERS:
                    attached = token[idx + 1:]
                    if attached:
                        value = attached
                    elif i + 1 < len(vals):
                        value = vals[i + 1]
                        i += 1
                    else:
                        return f"gh api -{ch} has no value"
                    if ch == "X":
                        method = value
                    elif ch == "H" and not _accept_header(value):
                        return "gh api -H is allowed only for a one-line Accept header (a method-override header mutates)"
                    break
                if ch not in "i":
                    return f"gh api option -{ch} is not allow-listed"
            i += 1
            continue
        endpoints.append(token)
        i += 1
    if method is not None and method.upper() not in ("GET", "HEAD"):
        return f"gh api -X {method} mutates the tracker (only GET is allowed)"
    if len(endpoints) != 1:
        return "gh api needs exactly one endpoint"
    if "graphql" in endpoints[0].lower():
        return "gh api graphql is denied (a mutation cannot be told from a query)"
    return None


def _gh_violation(words: list) -> "str | None":
    if any(w.dyn for w in words):
        return "gh has a dynamic argument ($VAR, substitution, brace expansion) that cannot be checked"
    vals = [w.v for w in words]
    i = 0
    while i < len(vals):
        if vals[i] in ("-R", "--repo"):
            i += 2
        elif vals[i].startswith("--repo="):
            i += 1
        else:
            break
    if i >= len(vals):
        return "gh with no command is not allow-listed"
    group = vals[i]
    if group == "api":
        return _gh_api_violation(vals[i + 1:])
    verbs = TRIAGE_GH_READ_VERBS.get(group)
    if verbs is None:
        return (f"gh {group} is not allow-listed (only gh issue view|list, gh pr view|list|diff|checks|status and gh api GET); "
                f"gh {group} may mutate the tracker or the machine")
    j = i + 1
    while j < len(vals) and vals[j] in ("-R", "--repo"):
        j += 2
    while j < len(vals) and vals[j].startswith("--repo="):
        j += 1
    verb = vals[j] if j < len(vals) else ""
    if verb not in verbs:
        return f"gh {group} {verb} is not an allow-listed read verb (allowed: {', '.join(sorted(verbs))}); it may mutate the tracker"
    return _gh_flag_violation(vals[j + 1:])
