#!/usr/bin/env python3
"""Triage-agent Bash scope, part 1: the shell lexer (H7, ADR 0075 DEC-3). Split out of craftflow_triage_bash_scope.py by
the file-size ratchet; behaviour unchanged. Public surface is craftflow_triage_bash_scope.py's."""
from __future__ import annotations

import re

_MAX_DEPTH = 6
_BRACE_EXPANSION_RE = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
_NAME_START = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_0123456789@*#?$!-")


class _Unparsable(Exception):
    """The lexer cannot classify the text: the command is denied (fail closed)."""


class _Word:
    __slots__ = ("v", "dyn", "quoted", "unq")

    def __init__(self, v: str, dyn: bool, quoted: bool, unq: str):
        self.v, self.dyn, self.quoted, self.unq = v, dyn, quoted, unq


class _Seg:
    def __init__(self):
        self.words: list = []
        self.redirs: list = []  # (operator, target _Word)


def _find_close_paren(text: str, start: int) -> int:
    """Index of the `)` that closes a `(` opened just before `start`; quote, backtick and nesting aware."""
    depth, i, n = 1, start, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                raise _Unparsable("unterminated single quote inside a substitution")
            i = j + 1
            continue
        if c == '"':
            i = _skip_double_quote(text, i + 1)
            continue
        if c == "`":
            i = _find_backtick_close(text, i + 1) + 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise _Unparsable("unbalanced $( )")


def _skip_double_quote(text: str, start: int) -> int:
    i, n = start, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
        elif c == '"':
            return i + 1
        elif c == "$" and text[i + 1:i + 2] == "(":
            i = _find_close_paren(text, i + 2) + 1
        elif c == "`":
            i = _find_backtick_close(text, i + 1) + 1
        else:
            i += 1
    raise _Unparsable("unterminated double quote")


def _find_backtick_close(text: str, start: int) -> int:
    i, n = start, len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "`":
            return i
        i += 1
    raise _Unparsable("unterminated backtick")


class _Lexer:
    def __init__(self, text: str, depth: int):
        if depth > _MAX_DEPTH:
            raise _Unparsable("substitutions are nested too deeply")
        self.t, self.n, self.i, self.depth = text, len(text), 0, depth
        self.segs: list = []
        self.cur = _Seg()
        self.pending = None  # ("redir", op) | ("heredoc", strip_tabs) | ("herestr",)
        self.heredocs: list = []  # (delimiter, quoted, strip_tabs)
        self._reset_word()

    # -- word assembly -------------------------------------------------------------------------------------------------
    def _reset_word(self) -> None:
        self.chars, self.unq = [], []
        self.dyn = self.quoted = self.has = False

    def _add(self, ch: str, quoted: bool) -> None:
        self.chars.append(ch)
        self.unq.append("\0" if quoted else ch)
        self.has = True
        if quoted:
            self.quoted = True

    def _end_word(self) -> None:
        if not self.has:
            return
        unq = "".join(self.unq)
        word = _Word("".join(self.chars), self.dyn or _BRACE_EXPANSION_RE.search(unq) is not None, self.quoted, unq)
        self._reset_word()
        pending, self.pending = self.pending, None
        if pending is None:
            self.cur.words.append(word)
        elif pending[0] == "redir":
            self.cur.redirs.append((pending[1], word))
        elif pending[0] == "heredoc":
            self.heredocs.append((word.v, word.quoted, pending[1]))
        # "herestr": the word is data; its substitutions were already extracted

    def _end_segment(self) -> None:
        self._end_word()
        if self.pending is not None:
            raise _Unparsable("a redirection has no target")
        if self.cur.words or self.cur.redirs:
            self.segs.append(self.cur)
        self.cur = _Seg()

    def _sub(self, inner: str, mark: bool = True) -> None:
        nested = _Lexer(inner, self.depth + 1)
        nested.run()
        self.segs.extend(nested.segs)
        if mark:  # a substitution inside a word makes the word dynamic; a heredoc body is not a word
            self.dyn = self.has = True

    def _scan_expansions(self, body: str) -> None:
        """Substitutions inside an unquoted-delimiter heredoc body still run."""
        i, n = 0, len(body)
        while i < n:
            c = body[i]
            if c == "\\":
                i += 2
            elif c == "$" and body[i + 1:i + 2] == "(":
                close = _find_close_paren(body, i + 2)
                self._sub(body[i + 2:close], mark=False)
                i = close + 1
            elif c == "`":
                close = _find_backtick_close(body, i + 1)
                self._sub(re.sub(r"\\([`$\\])", r"\1", body[i + 1:close]), mark=False)
                i = close + 1
            else:
                i += 1

    def _read_heredoc_bodies(self) -> None:
        for delim, quoted, strip in self.heredocs:
            lines = []
            while self.i < self.n:
                j = self.t.find("\n", self.i)
                line = self.t[self.i:] if j < 0 else self.t[self.i:j]
                self.i = self.n if j < 0 else j + 1
                if (line.lstrip("\t") if strip else line) == delim:
                    break
                lines.append(line)
            if not quoted:
                self._scan_expansions("\n".join(lines))
        self.heredocs = []

    # -- quoting and expansion -----------------------------------------------------------------------------------------
    def _double_quote(self) -> None:
        t, n = self.t, self.n
        self.i += 1
        self.has = self.quoted = True
        while True:
            if self.i >= n:
                raise _Unparsable("unterminated double quote")
            c = t[self.i]
            if c == '"':
                self.i += 1
                return
            if c == "\\":
                nxt = t[self.i + 1:self.i + 2]
                if not nxt:
                    raise _Unparsable("unterminated double quote")
                if nxt == "\n":
                    pass
                elif nxt in '$`"\\':
                    self._add(nxt, True)
                else:
                    self._add("\\", True)
                    self._add(nxt, True)
                self.i += 2
            elif c == "`":
                close = _find_backtick_close(t, self.i + 1)
                self._sub(re.sub(r"\\([`$\\])", r"\1", t[self.i + 1:close]))
                self.i = close + 1
            elif c == "$":
                nxt = t[self.i + 1:self.i + 2]
                if nxt == "(":
                    close = _find_close_paren(t, self.i + 2)
                    self._sub(t[self.i + 2:close])
                    self.i = close + 1
                else:
                    if nxt == "{" or (nxt != "" and nxt in _NAME_START):
                        self.dyn = True
                    self._add("$", True)
                    self.i += 1
            else:
                self._add(c, True)
                self.i += 1

    def _dollar(self) -> None:
        t = self.t
        nxt = t[self.i + 1:self.i + 2]
        if nxt == "(":
            close = _find_close_paren(t, self.i + 2)
            self._sub(t[self.i + 2:close])
            self.i = close + 1
        elif nxt == "'":  # ANSI-C quoting: the decoded text is unknown
            j = self.i + 2
            while j < self.n and t[j] != "'":
                j += 2 if t[j] == "\\" else 1
            if j >= self.n:
                raise _Unparsable("unterminated $'...' quote")
            for ch in t[self.i + 2:j]:
                self._add(ch, True)
            self.has = self.dyn = True
            self.i = j + 1
        elif nxt == '"':
            self.dyn = self.has = True
            self.i += 1  # the quote itself is read next
        elif nxt == "{" or (nxt and nxt in _NAME_START):
            self.dyn = True
            self._add("$", False)
            self.i += 1
        else:
            self._add("$", False)
            self.i += 1

    def _redirect(self, op: str) -> None:
        if self.has and "".join(self.unq).isdigit():
            self._reset_word()  # the fd number of `2>`
        else:
            self._end_word()
        if self.pending is not None:
            raise _Unparsable("a redirection has no target")
        if op == "<<<":
            self.pending = ("herestr",)
        elif op in ("<<", "<<-"):
            self.pending = ("heredoc", op == "<<-")
        else:
            self.pending = ("redir", op)
        self.i += len(op)

    # -- main loop -----------------------------------------------------------------------------------------------------
    def run(self) -> list:
        t, n = self.t, self.n
        while self.i < n:
            c = t[self.i]
            nxt = t[self.i + 1:self.i + 2]
            if c in " \t":
                self._end_word()
                self.i += 1
            elif c == "\n":
                self._end_segment()
                self.i += 1
                self._read_heredoc_bodies()
            elif c == "\\":
                if nxt == "\n":
                    self.i += 2
                elif nxt:
                    self._add(nxt, True)
                    self.i += 2
                else:
                    self._add("\\", True)
                    self.i += 1
            elif c == "'":
                j = t.find("'", self.i + 1)
                if j < 0:
                    raise _Unparsable("unterminated single quote")
                self.has = self.quoted = True
                for ch in t[self.i + 1:j]:
                    self._add(ch, True)
                self.i = j + 1
            elif c == '"':
                self._double_quote()
            elif c == "`":
                close = _find_backtick_close(t, self.i + 1)
                self._sub(re.sub(r"\\([`$\\])", r"\1", t[self.i + 1:close]))
                self.i = close + 1
            elif c == "$":
                self._dollar()
            elif c == "#" and not self.has:
                # bash and zsh honor a word-start `#` comment (non-interactive), an interactive zsh does not, and a comment hides
                # quotes and `<<` from the shell but not from a lexer that ignores it: a differential fuzz found a hidden command.
                raise _Unparsable("a # comment is not allowed: shells disagree about it, so its text cannot be classified")
            elif c in "<>" and nxt == "(":
                close = _find_close_paren(t, self.i + 2)
                self._sub(t[self.i + 2:close])
                self.i = close + 1
            elif c == "=" and nxt == "(" and not self.has:
                close = _find_close_paren(t, self.i + 2)
                self._sub(t[self.i + 2:close])
                self.i = close + 1
            elif c == ";":
                self._end_segment()
                self.i += 1
                while self.i < n and t[self.i] in ";&":
                    self.i += 1
            elif c == "&":
                if nxt == ">":
                    self._redirect("&>>" if t[self.i + 2:self.i + 3] == ">" else "&>")
                else:
                    self._end_segment()
                    self.i += 2 if nxt == "&" else 1
            elif c == "|":
                self._end_segment()
                self.i += 2 if nxt in ("|", "&") else 1
            elif c in "()":
                self._end_segment()
                self.i += 1
            elif c == "}" and not self.has and (nxt == "" or nxt in " \t\n;&|()<>"):
                # zsh closes a group at a standalone `}` even mid-line (`{ ls } always { git push }` runs both); bash does not.
                # Treating it as a boundary can only over-split, never hide a command.
                self._end_segment()
                self.i += 1
            elif c in "<>":
                rest3 = t[self.i:self.i + 3]
                if rest3 == "<<<":
                    op = "<<<"
                elif rest3 == "<<-":
                    op = "<<-"
                elif t[self.i:self.i + 2] in ("<<", ">>", ">|", ">&", "<&", "<>"):
                    op = t[self.i:self.i + 2]
                else:
                    op = c
                self._redirect(op)
            else:
                self._add(c, False)
                self.i += 1
        self._end_segment()
        self._read_heredoc_bodies()
        return self.segs
