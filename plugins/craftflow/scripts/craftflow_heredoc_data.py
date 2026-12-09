#!/usr/bin/env python3
r"""Data-sink heredocs for the safe-shell guard (lean-harness step 3).

`strip_data_sink_heredocs(command)` returns `(scan_text, bodies)` when every
heredoc in the command is a QUOTED-delimiter heredoc fed to a pure data sink,
and None otherwise (the guard then tokenizes the whole command, as before).
Bodies of `cat <<'EOF'`, `cat > PATH <<'EOF'`, `tee [-a] PATH <<'EOF'` and
`git commit [flags] -F - <<'EOF'` are bytes copied to a file or a commit
message: bash never runs them. Tokenizing them as shell denied ordinary file
writes (JS template literals, markdown fences, commit messages with
apostrophes): 12 of 50 denies across 705 benchmark Bash commands.

The scan text keeps every line outside the bodies, so commands there are
still checked as usual. A later line that runs a written file (`bash x.sh`)
is no different from a Write call followed by that Bash call, which this
guard also allows; it only ever matched catastrophic commands written inline.

`python`/`python3 [-] <<'EOF'` bodies are python, not shell: the guard still
scans them for shell-outs (os.system, subprocess, ...), as its own strict rule
does, but this rule also accepts commands after the terminator (2026-12-09
benchmark: edit scripts followed by `git diff` or a test run were denied).

Fail closed on anything else. Text after the last body is kept and scanned by
the guard as usual (bash has read every body by then). Every line before it must:
  - use only `[A-Za-z0-9_./:@%+,=-]`, spaces/tabs, `&|;>`, `$NAME` or
    `${NAME}`, and one-line quoted words bash does not expand (`'...'` with
    no `\`, `"..."` with no `$`, backtick, `\` or `!`; never `$'...'`, never
    a command name): no `$(`, bare backticks, `#`, `\`, parens, braces,
    globs or `<`, so bash cannot read a `<<` as word text, a comment or
    arithmetic;
  - not start a segment with a command that changes how a later `cat`,
    `tee` or `git` resolves or parses (`RESOLUTION_COMMANDS`: alias, hash,
    eval, source, shopt, ...), nor assign a resolution variable (`PATH`, ...).
Each header line holds exactly one `<<`, ends at the delimiter, and the body
ends at the first line equal to the delimiter (tabs stripped for `<<-`), as
in bash. A missing terminator returns None. The guard tries its own strict
python rule (craftflow_safe_shell_guard.py) first.
"""
from __future__ import annotations

import re

_VAR = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Za-z_][A-Za-z0-9_]*")
_SAFE = re.compile(r"[A-Za-z0-9_./:@%+,=\- \t&|;>]*")
_WORD = r"[A-Za-z0-9_./$][A-Za-z0-9_./${}:@%+,=-]*"
_HEADER = re.compile(
    r"(?P<pre>.*?)(?P<consumer>"
    r"cat(?:[ \t]*>>?[ \t]*" + _WORD + r")?"
    r"|tee(?:[ \t]+-a)?[ \t]+" + _WORD + r"(?:[ \t]*>[ \t]*/dev/null)?"
    r"|git[ \t]+commit(?:[ \t]+(?:-q|-s|--quiet|--signoff|--no-verify|--allow-empty))*[ \t]+(?:-F|--file)[ \t]+-"
    r"|python3?(?:[ \t]+-)?"
    r")[ \t]+<<(?P<dash>-)?[ \t]*(?P<q>['\"])(?P<word>[A-Za-z_][A-Za-z0-9_]*)(?P=q)[ \t]*"
)
RESOLUTION_COMMANDS = frozenset({
    "alias", "unalias", "hash", "enable", "builtin", "command", "eval", "exec", "source", ".",
    "shopt", "set", "declare", "typeset", "readonly", "local", "trap", "function", "env",
    "sudo", "doas", "su",
})
RESOLUTION_VARS = frozenset({
    "PATH", "BASH_ENV", "ENV", "IFS", "SHELLOPTS", "BASHOPTS", "PS4", "PROMPT_COMMAND",
    "LD_PRELOAD", "LD_LIBRARY_PATH", "HOME", "GIT_DIR", "GIT_EXEC_PATH", "GIT_CONFIG",
    "GIT_CONFIG_GLOBAL", "GIT_CONFIG_PARAMETERS", "GIT_WORK_TREE",
})
_SEGMENT_SPLIT = re.compile(r"\|\||&&|[;|&]")
# One-line quoted words with nothing bash expands: '...' (no ' or \) and "..." (no $ ` \ " !).
_QUOTED = re.compile(r"'[^'\\\n]*'|\"[^\"$`\\!\n]*\"")


def _is_assignment(token: str) -> bool:
    name, sep, _ = token.partition("=")
    return bool(sep) and name.isidentifier()


def _safe_text(text: str) -> bool:
    if "<<" in text or "$'" in text or '$"' in text:
        return False
    text = _QUOTED.sub("_q_", text)
    if not _SAFE.fullmatch(_VAR.sub("v", text)):
        return False
    for segment in _SEGMENT_SPLIT.split(text.replace("2>&1", " ")):
        tokens = segment.split()
        if tokens and tokens[0] == "export":
            tokens = tokens[1:]
            if any(t.startswith("-") for t in tokens):
                return False
        for token in tokens:
            if _is_assignment(token) and token.partition("=")[0] in RESOLUTION_VARS:
                return False
        while tokens and _is_assignment(tokens[0]):
            tokens.pop(0)
        if tokens and (tokens[0] in RESOLUTION_COMMANDS or "_q_" in tokens[0]):
            return False
    return True


def strip_data_sink_heredocs(command: str) -> tuple | None:
    if "<<" not in command:
        return command, []
    lines = command.split("\n")
    kept: list = []
    bodies: list = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if "<<" not in line:
            if not _safe_text(line):
                # The tail after the last body: bash has read every body before it reads this
                # text, so it cannot turn a body into shell. Keep it; the guard scans it as usual.
                if bodies and not any("<<" in rest for rest in lines[i:]):
                    kept.extend(lines[i:])
                    break
                return None
            kept.append(line)
            i += 1
            continue
        match = _HEADER.fullmatch(line)
        if match is None or line.count("<<") != 1:
            return None
        pre = match.group("pre").rstrip(" \t")
        if pre and not pre.endswith(("&&", ";", "||")):
            return None
        if not _safe_text(pre) or not _safe_text(match.group("consumer")):
            return None
        dash, word = match.group("dash") is not None, match.group("word")
        end = i + 1
        while end < len(lines) and (lines[end].lstrip("\t") if dash else lines[end]) != word:
            end += 1
        if end >= len(lines):
            return None
        kept.append(line)
        bodies.append("".join(body_line + "\n" for body_line in lines[i + 1 : end]))
        i = end + 1
    if not bodies:
        return None
    return "\n".join(kept) + "\n", bodies
