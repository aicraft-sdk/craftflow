#!/usr/bin/env python3
"""PowerShell lexer for craftflow_powershell.py: a command string -> separators, redirections and words.

Pure and stdlib-only (re). `lex(text, sub)` returns a list of tokens and raises ValueError on input it cannot read
(unbalanced quote, bracket or comment). Tokens are ("sep", op), ("redir", op), ("assign", name, op) and ("word", Word).
`sub(inner)` translates the text of a `(..)`, `$(..)`, `@(..)`, `{..}` or `@{..}` group into POSIX command text; a word
holding a group carries it as `$(<translation>)`, so the guards scan every command a group can run.

A Word carries `posix` (the word as a POSIX shell reads it; its top-level comma pieces are `segs`), `text` (the
decoded source text, variables left as written), `raw`, `lit` (no variable or group in it) and `kinds` (which of
bare/sq/dq/var/group its parts are). Windows paths become POSIX ones: `\\` between path characters is `/`, a leading
drive letter is dropped (`C:\\` is `/`), `$HOME` / `$env:USERPROFILE` at the start of a word is `~`.
"""
import re

SEPS = ("&&", "||", ";", "|", "&", "\n")
REDIR = re.compile(r"[1-6*]?>>?(?:&[1-6])?")
ASSIGN = re.compile(r"\$((?:(?:env|global|script|local|private):)?\w+)[ \t]*(\+?=)(?!=)", re.I)
VAR = re.compile(r"\$(?:\{([^}\n]*)\}|((?:(?:env|global|script|local|private):)?\w+|[?$^]))", re.I)
SCOPE = re.compile(r"^(?:env|global|script|local|private):", re.I)
HOME_NAMES = ("home", "userprofile", "homepath")
SAFE_QUOTE = re.compile(r"[\w@%+=:,./~-]+")
_PATH_SEP = re.compile(r"(?<=[\w.~:)\-])\\+(?=[\w.~$*\-]|$)")
_DQ_ESC = {"\\": "\\\\", '"': '\\"', "$": "\\$", "`": "\\`"}
_BRACKETS = {"(": ")", "[": "]", "{": "}"}
_STOP = set(" \t\r\n;|&>")


def quote(text):
    """`text` as one POSIX word."""
    if text and SAFE_QUOTE.fullmatch(text):
        return text
    return "'" + text.replace("'", "'\"'\"'") + "'"


def pathfix(text, at_start=False, after_var=False):
    text = _PATH_SEP.sub("/", text)
    if after_var:
        text = re.sub(r"^\\+(?=[\w.~*$\-])", "/", text)
    if at_start:
        text = re.sub(r"^[A-Za-z]:(?=/|$)", "", text) or "/"
        text = re.sub(r"^\\(?=[\w.*]|$)", "/", text)
    return text


class Word:
    __slots__ = ("raw", "segs", "text", "lit", "kinds")

    def __init__(self, raw, segs, text, lit, kinds):
        self.raw, self.segs, self.text, self.lit, self.kinds = raw, segs, text, lit, kinds

    @property
    def posix(self):
        return ",".join(self.segs)

    @property
    def bare(self):
        return self.kinds == {"bare"}

    @classmethod
    def of(cls, text):
        return cls(text, [quote(text)], text, True, {"bare"})


def _skip_string(s, i):
    """Index after the quoted string that starts at s[i] (a quote)."""
    q = s[i]
    j = i + 1
    while j < len(s):
        if q == '"' and s[j] == "`":
            j += 2
        elif q == '"' and s.startswith("$(", j):
            j = _match(s, j + 2, ")")
        elif s[j] == q:
            if s[j + 1:j + 2] == q:  # '' and "" are an escaped quote
                j += 2
                continue
            return j + 1
        else:
            j += 1
    raise ValueError("unterminated string")


BLOCK_KEYWORDS = frozenset("if elseif foreach for while switch until catch".split())
HERE_START = re.compile(r"@(['\"])\r?\n")


def _match(s, i, closer):
    """Index after the bracket that closes the group whose body starts at `i`; strings and nested brackets are skipped."""
    stack = [closer]
    while i < len(s):
        c = s[i]
        if s.startswith("<#", i):  # block comment
            end = s.find("#>", i + 2)
            if end < 0:
                raise ValueError("unterminated block comment")
            i = end + 2
            continue
        if c == "#" and (i == 0 or s[i - 1] in " \t\r\n;{(|"):  # line comment: its quotes and brackets are text
            while i < len(s) and s[i] != "\n":
                i += 1
            continue
        here = HERE_START.match(s, i)
        if here:  # here-string: its body may hold unbalanced quotes and brackets
            m = re.compile(r"\r?\n" + here.group(1) + "@").search(s, here.end())
            if not m:
                raise ValueError("unterminated here-string")
            i = m.end()
            continue
        if c in "'\"":
            i = _skip_string(s, i)
            continue
        if c == "`":
            i += 2
            continue
        if c in _BRACKETS:
            stack.append(_BRACKETS[c])
        elif c in ")]}":
            if c != stack.pop():
                raise ValueError("mismatched bracket")
            if not stack:
                return i + 1
        i += 1
    raise ValueError("unterminated group")


class _Builder:
    """Accumulates the parts of one word."""

    def __init__(self):
        self.segs, self.cur, self.text = [], [], []
        self.lit, self.kinds, self.after_var = True, set(), False

    def add(self, posix, text, kind, lit=True):
        self.cur.append(posix)
        self.text.append(text)
        self.kinds.add(kind)
        self.lit = self.lit and lit
        self.after_var = not lit

    def comma(self):
        self.segs.append("".join(self.cur))
        self.cur = []
        self.text.append(",")
        self.kinds.add("bare")

    @property
    def empty(self):
        """True at the start of the word or of one of its comma pieces."""
        return not self.cur


def _name(match):
    return SCOPE.sub("", match.group(1) if match.group(1) is not None else match.group(2))


def _is_home(name, s, j):
    """True for $HOME / $env:USERPROFILE standing for the home directory itself or a path under it."""
    return name.lower() in HOME_NAMES and (j >= len(s) or s[j] in "\\/\"')}" or s[j] in _STOP)


def _var_posix(match):
    name = _name(match)
    if name.lower() in HOME_NAMES:
        name = "HOME"
    elif not re.fullmatch(r"\w+|[?$^]", name):
        name = "PS_VAR"
    return "${%s}" % name if match.group(1) is not None else "$" + name


def _escape(piece):
    return "".join(_DQ_ESC.get(c, c) for c in piece)


def _decode_dq(body, sub, builder):
    """Decode the inside of a double-quoted string -> (POSIX pieces, text, lit, starts_with_home)."""
    out, text, run = [], [], []
    lit, after_var, i, n = True, False, 0, len(body)
    m = VAR.match(body) if builder.empty and body.startswith("$") else None
    tilde = bool(m) and _is_home(_name(m), body, m.end())
    if tilde:
        i, lit, after_var = m.end(), False, True
        text.append(m.group(0))
    at_start = builder.empty and not tilde

    def flush():
        nonlocal at_start, after_var
        if run:
            piece = pathfix("".join(run), at_start=at_start, after_var=after_var)
            out.append(_escape(piece))
            text.append(piece)
            run.clear()
            after_var = False
        at_start = False

    while i < n:
        c = body[i]
        m = VAR.match(body, i) if c == "$" else None
        if c == "`" and i + 1 < n:
            run.append(body[i + 1])
            i += 2
        elif body.startswith('""', i):
            run.append('"')
            i += 2
        elif body.startswith("$(", i):
            end = _match(body, i + 2, ")")
            flush()
            out.append("$(" + sub(body[i + 2:end - 1]) + ")")
            text.append(body[i:end])
            lit, after_var, i = False, True, end
        elif m:
            flush()
            out.append(_var_posix(m))
            text.append(m.group(0))
            lit, after_var, i = False, True, m.end()
        else:
            run.append(c)
            i += 1
    flush()
    return out, "".join(text), lit, tilde


def _group_at(s, i, b, run):
    """(lead length, closer) when a group starts at s[i], else None."""
    if s.startswith(("$(", "@(", "@{"), i):
        return 2, ")" if s[i + 1] == "(" else "}"
    if s[i] == "(":
        return 1, ")"
    if s[i] == "{" and b.empty and not run:
        return 1, "}"
    return None


def read_word(s, i, sub):
    """Read one word starting at s[i]; return (Word, end)."""
    b, start, n, run = _Builder(), i, len(s), []

    def flush():
        if run:
            piece = pathfix("".join(run), at_start=b.empty, after_var=b.after_var)
            b.add("".join("\\" + c if c in "\\<$" else c for c in piece), piece, "bare")
            run.clear()

    while i < n:
        c = s[i]
        group = _group_at(s, i, b, run)
        if c in _STOP:
            break
        if c == "(" and not b.cur and "".join(run).lower() in BLOCK_KEYWORDS:
            break  # `foreach(` / `if(`: the keyword is its own word, as with a space
        if c == "{" and not run and b.text and b.text[-1].endswith(")"):
            break  # `){`: the script block after `if(..)` or `function f($a)` starts a new word
        if c == ")" or (c == "}" and b.empty and not run):
            raise ValueError("unbalanced bracket")
        if c == "`":
            if s[i + 1:i + 2] in ("\n", "\r"):
                break  # line continuation ends the word
            run.append(s[i + 1:i + 2])
            i += 2
        elif c == "'":
            flush()
            end = _skip_string(s, i)
            fixed = pathfix(s[i + 1:end - 1].replace("''", "'"), at_start=b.empty)
            b.add(quote(fixed), fixed, "sq")
            i = end
        elif c == '"':
            flush()
            end = _skip_string(s, i)
            pieces, text, lit, tilde = _decode_dq(s[i + 1:end - 1], sub, b)
            rest = "".join(pieces)
            b.add(("~" + ('"%s"' % rest if rest else "")) if tilde else '"%s"' % rest, text, "dq", lit)
            i = end
        elif group:
            flush()
            lead, closer = group
            end = _match(s, i + lead, closer)
            b.add("$(" + sub(s[i + lead:end - 1]) + ")", s[i:end], "group", False)
            i = end
        elif c == "@" and s[i + 1:i + 2] in ("'", '"') and re.match(r"\r?\n", s[i + 2:i + 4]):
            flush()
            m = re.compile(r"\r?\n" + s[i + 1] + "@").search(s, i + 2)
            if not m:
                raise ValueError("unterminated here-string")
            body = s[i + 2:m.start()].lstrip("\r\n")
            if s[i + 1] == "'":
                b.add(quote(body), body, "sq")
            else:
                pieces, text, lit, _ = _decode_dq(body, sub, b)
                b.add('"%s"' % "".join(pieces), text, "dq", lit)
            i = m.end()
        elif c == "$" and VAR.match(s, i):
            m = VAR.match(s, i)
            flush()
            home = b.empty and _is_home(_name(m), s, m.end())
            b.add("~" if home else _var_posix(m), m.group(0), "var", False)
            i = m.end()
        elif c == ",":
            flush()
            b.comma()
            i += 1
        else:
            run.append(c)
            i += 1
    flush()
    if b.cur or not b.segs:
        b.segs.append("".join(b.cur))
    return Word(s[start:i], b.segs, "".join(b.text), b.lit, b.kinds), i


def lex(text, sub):
    tokens, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        at_start = not tokens or tokens[-1][0] == "sep"
        redir = REDIR.match(text, i)
        sep = next((o for o in ("&&", "||", ";", "|", "\n") if text.startswith(o, i)), None)
        if c in " \t\r":
            i += 1
        elif c == "`" and text[i + 1:i + 2] in ("\n", "\r"):
            i += 3 if text[i + 1:i + 3] == "\r\n" else 2
        elif c == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("<#", i):
            end = text.find("#>", i + 2)
            if end < 0:
                raise ValueError("unterminated block comment")
            i = end + 2
        elif sep:
            tokens.append(("sep", sep))
            i += len(sep)
        elif redir:
            tok = redir.group(0)
            stream = tok[0] if tok[0] in "123456*" else ""
            tokens.append(("redir", ("" if stream == "*" else stream) + tok[len(stream):]))
            i = redir.end()
        elif c == "&":
            tokens.append(("sep", "&"))
            i += 1
        else:
            assign = ASSIGN.match(text, i) if at_start else None
            if assign:
                tokens.append(("assign", assign.group(1), assign.group(2)))
                i = assign.end()
            else:
                word, i = read_word(text, i, sub)
                tokens.append(("word", word))
    return tokens
