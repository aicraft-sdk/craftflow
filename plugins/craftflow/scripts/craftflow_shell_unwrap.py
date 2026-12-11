"""Find the commands bash runs that sit inside another command's argument text.

The Bash guards split a command on control operators and read each piece's
argv, so `echo $(rm -rf /)`, `bash -lc "rm -rf /"` or `(rm -rf /)` showed
them only an argument or a grouping token, never the inner `rm`. `expand()`
appends each inner command as its own line, so every existing check sees it.
`craftflow_host_payload.normalize` calls it for every Bash payload, which
covers all guards that read their input through `hooklib.load_input`.

Found (recursively, depth 3, at most 32 strings):
- text level: `$(...)`, backticks, `<(...)`, `>(...)`; single-quoted text,
  `$'...'`, `$((...))` and quoted-delimiter heredoc bodies are literal;
  unquoted heredoc bodies keep `$(...)` and backticks active.
- token level: subshell/group/`!`/function-body prefixes, leading
  `NAME=value` words and wrappers (sudo, env, timeout, ...), a shell's
  `-c`/`-lc`/... script, and `eval`'s arguments.
Not covered (see the red-team corpus's known_gap rows): encoded payloads
piped to a shell, xargs, aliases, and anything only known at run time.
Never raises: on any internal error it returns what it found so far.
"""

from __future__ import annotations

import io
import re
import shlex

MAX_INPUT = 200_000
MAX_DEPTH = 3
MAX_RESULTS = 32

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash", "mksh"}
WRAPPERS = {"sudo", "env", "command", "builtin", "exec", "nohup", "time", "timeout", "nice", "stdbuf"}
_C_FLAG = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:-]*$")
_SEPARATORS = {";", "&&", "||", "|", "&", ";;", "|&", "\n", ";&", ";;&"}
_PUNCT_CHARS = "();<>|&\n"


def is_control_token(token: str) -> bool:
    """True for a shlex token (punctuation_chars "();<>|&\\n") that separates commands.

    shlex glues a run of punctuation into one token, so `a;\\nrm -rf .`, `(a);rm -rf .`,
    `a &\\nrm` and `true&&(rm -rf .)` gave `;\\n`, `);`, `&\\n` and `&&(`, none of which
    equals a plain operator: the next command was read as more arguments of the first.
    Redirections such as `>&` or `&>` stay non-separators."""
    if token in _SEPARATORS:
        return True
    if not token or token.strip(_PUNCT_CHARS):
        return False
    return token.lstrip(")").rstrip("(") in _SEPARATORS or "\n" in token or ";" in token
_PUNCT = set("();<>|&")
_WORD_END = set(" \t\n;&|()<>")
_MASK = "__cf_subst__"


def _match_paren(text: str, j: int) -> int:
    """Index of the `)` closing a `(` opened just before j, or len(text)."""
    depth = 1
    n = len(text)
    while j < n:
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if c == "'":
            end = text.find("'", j + 1)
            j = n if end < 0 else end + 1
            continue
        if c == '"':
            j = _skip_dquote(text, j + 1)
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return n


def _skip_dquote(text: str, j: int) -> int:
    n = len(text)
    while j < n:
        if text[j] == "\\":
            j += 2
            continue
        if text[j] == '"':
            return j + 1
        j += 1
    return n


def _backtick_end(text: str, j: int) -> int:
    n = len(text)
    while j < n:
        if text[j] == "\\":
            j += 2
            continue
        if text[j] == "`":
            return j
        j += 1
    return n


def _dollar_or_backtick(text: str, i: int, out: list) -> int:
    """If text[i] opens `$((`, `$(` or a backtick, record it and return the
    index after it; otherwise return -1."""
    if text.startswith("$((", i):
        return _match_paren(text, _match_paren(text, i + 3) + 1) + 1
    if text.startswith("$(", i):
        end = _match_paren(text, i + 2)
        out.append(text[i + 2 : end])
        return end + 1
    if text[i] == "`":
        end = _backtick_end(text, i + 1)
        out.append(text[i + 1 : end])
        return end + 1
    return -1


def _scan_active(text: str, out: list) -> None:
    """Unquoted heredoc body: only `$(...)`, backticks and `\\` matter."""
    i, n = 0, len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        nxt = _dollar_or_backtick(text, i, out)
        i = nxt if nxt >= 0 else i + 1


def _read_heredoc_word(text: str, i: int) -> tuple:
    """Parse the delimiter after `<<`/`<<-` at i. Returns (term, quoted, end)."""
    n = len(text)
    while i < n and text[i] in " \t":
        i += 1
    start = i
    while i < n and text[i] not in _WORD_END:
        if text[i] in "'\"":
            close = text.find(text[i], i + 1)
            i = n if close < 0 else close + 1
            continue
        i += 2 if text[i] == "\\" else 1
    word = text[start:i]
    quoted = any(ch in word for ch in "'\"\\")
    return re.sub(r"['\"\\]", "", word), quoted, i


def _consume_heredocs(text: str, i: int, pending: list, out: list) -> int:
    """Bodies start after the newline at i-1; return the index after the last."""
    n = len(text)
    for term, quoted, dash in pending:
        body_start = i
        while i < n:
            end = text.find("\n", i)
            end = n if end < 0 else end
            line = text[i:end]
            i = end + 1
            if (line.lstrip("\t") if dash else line) == term:
                if not quoted:
                    _scan_active(text[body_start:end - len(line)], out)
                break
        else:
            if not quoted:
                _scan_active(text[body_start:], out)
    pending.clear()
    return i


def _text_level(text: str) -> tuple:
    """Return (inner command strings, text with each construct masked to one
    placeholder word and heredoc bodies dropped) so the token pass never sees
    a lone `$`, a `(` or a data line as a command."""
    out: list = []
    pending: list = []
    masked: list = []
    last = 0
    i, n = 0, len(text)
    word_start = True
    while i < n:
        c = text[i]
        if c == "\n":
            i += 1
            if pending:
                masked.append(text[last:i])
                i = _consume_heredocs(text, i, pending, out)
                last = i
            word_start = True
            continue
        if c == "#" and word_start:
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if c == "\\":
            i += 2
            word_start = False
            continue
        if c == "'":
            end = text.find("'", i + 1)
            i = n if end < 0 else end + 1
            word_start = False
            continue
        if text.startswith("$'", i):
            j = i + 2
            while j < n and text[j] != "'":
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            word_start = False
            continue
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] == "\\":
                    j += 2
                    continue
                nxt = _dollar_or_backtick(text, j, out)
                if nxt >= 0:
                    masked.append(text[last:j] + _MASK)
                    last = nxt
                j = nxt if nxt >= 0 else j + 1
            i = j + 1
            word_start = False
            continue
        nxt = _dollar_or_backtick(text, i, out)
        if nxt >= 0:
            masked.append(text[last:i] + _MASK)
            last = i = nxt
            word_start = False
            continue
        if c in "<>" and text.startswith("(", i + 1):
            end = _match_paren(text, i + 2)
            out.append(text[i + 2 : end])
            masked.append(text[last:i] + _MASK)
            last = i = end + 1
            word_start = False
            continue
        if text.startswith("<<", i) and not text.startswith("<<<", i):
            dash = text.startswith("<<-", i)
            term, quoted, i = _read_heredoc_word(text, i + (3 if dash else 2))
            if term:
                pending.append((term, quoted, dash))
            word_start = True
            continue
        word_start = c in " \t;&|()"
        i += 1
    masked.append(text[last:])
    return out, "".join(masked)


class _KeepNewline(io.StringIO):
    """Same as hooklib.shell_stream: a `#` comment must not eat its newline."""

    def readline(self, size: int = -1) -> str:
        line = super().readline(size)
        if line.endswith("\n"):
            self.seek(self.tell() - 1)
            return line[:-1]
        return line


def _subcommands(text: str) -> list:
    try:
        lexer = shlex.shlex(_KeepNewline(text), posix=True, punctuation_chars="();<>|&\n")
        lexer.whitespace_split = True
        lexer.whitespace = lexer.whitespace.replace("\n", "")
        tokens = list(lexer)
    except ValueError:
        return []
    subs, cur = [], []
    for tok in tokens:
        if is_control_token(tok):
            if cur:
                subs.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        subs.append(cur)
    return subs


def _join(tokens: list) -> str:
    return " ".join(t if t and set(t) <= _PUNCT else shlex.quote(t) for t in tokens)


def _strip_grouping(sub: list) -> list:
    i = 0
    while True:
        if i < len(sub) and sub[i] in ("(", "{", "!"):
            i += 1
        elif sub[i:i + 1] == ["function"] and i + 1 < len(sub):
            i += 2
        elif i + 1 < len(sub) and _NAME.match(sub[i]) and sub[i + 1] == "()":
            i += 2
        elif i + 2 < len(sub) and _NAME.match(sub[i]) and sub[i + 1] == "(" and sub[i + 2] == ")":
            i += 3
        elif sub[i:i + 1] == ["()"]:
            i += 1
        else:
            break
    rest = sub[i:]
    while i and rest and rest[-1] in (")", "}"):
        rest = rest[:-1]
    return rest


def _token_level(text: str) -> list:
    out = []
    for sub in _subcommands(text):
        rest = _strip_grouping(sub)
        i = 0
        while i < len(rest):
            tok = rest[i]
            if _ASSIGN.match(tok):
                i += 1
            elif tok in WRAPPERS:
                i += 1
                if tok == "timeout" or (tok == "nice" and rest[i:i + 1] == ["-n"]):
                    while i < len(rest) and rest[i].startswith("-"):
                        i += 1
                    i += 1
                while i < len(rest) and rest[i].startswith("-") and rest[i] != "--":
                    i += 2 if rest[i] in ("-u", "-g", "-n", "-C") else 1
                if rest[i:i + 1] == ["--"]:
                    i += 1
            else:
                break
        rest = rest[i:]
        if not rest:
            continue
        if rest != sub:
            out.append(_join(rest))
        name = rest[0].rsplit("/", 1)[-1]
        if name in SHELLS:
            j = 1
            has_c = False
            while j < len(rest) and rest[j].startswith("-") and rest[j] != "--":
                has_c = has_c or bool(_C_FLAG.match(rest[j]))
                j += 1
            if has_c and j < len(rest):
                out.append(rest[j])
        elif name == "eval" and len(rest) > 1:
            out.append(" ".join(rest[1:]))
    return out


# The token pass (pure-Python shlex) is the slow part. It can only yield something when the text holds an
# assignment, grouping, a quote or backslash (which can spell a wrapper word), or a wrapper/shell/eval word.
_TOKEN_TRIGGER = re.compile(
    r"[=({!'\"\\]|(?:^|[\s/;&|`])(?:" + "|".join(sorted(WRAPPERS | SHELLS | {"eval", "function"})) + r")(?:$|[\s;&|)])"
)


def _needs_token_pass(masked: str) -> bool:
    return bool(_TOKEN_TRIGGER.search(masked))


def _walk(text: str, depth: int, found: list, seen: set) -> None:
    if depth > MAX_DEPTH:
        return
    found_text, masked = _text_level(text)
    for inner in found_text + (_token_level(masked) if _needs_token_pass(masked) else []):
        inner = inner.strip()
        if not inner or inner in seen or inner == text.strip():
            continue
        if len(found) >= MAX_RESULTS:
            return
        seen.add(inner)
        found.append(inner)
        _walk(inner, depth + 1, found, seen)


def inner_commands(command: str) -> list:
    if not isinstance(command, str) or len(command) > MAX_INPUT:
        return []
    found: list = []
    try:
        _walk(command, 1, found, set())
    except Exception:  # never let a parse quirk crash a guard (fail-open exit 1)
        pass
    return found


def expand(command: str) -> str:
    inner = inner_commands(command)
    return command if not inner else command + "\n" + "\n".join(inner)
