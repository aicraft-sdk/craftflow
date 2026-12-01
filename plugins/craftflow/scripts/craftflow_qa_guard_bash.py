#!/usr/bin/env python3
"""Pure Bash command reading for the QA isolation guard (ADR-0075 AD-8). No file reads, no logging, no env access.

`bash_scan(command)` returns `(reads, writes, words)`: the raw path tokens a shell command visibly reads and writes, and
every word token as `(cd_prefix, text)` for the guard's last-resort check. It raises ValueError on a command it cannot read
(unbalanced quote, unterminated heredoc, nesting too deep); the core turns that into a `qa-unresolved-path` deny.

The lexer is hand-written so that an operator is told from a quoted word: shlex hands back `;\\n`, `)|` or `&&(` as one
token and loses the difference between `;` and `';'`. Operators are split into atoms, `<<`/`<<-` open a heredoc only when
unquoted (its body is dropped, but `$(..)` and backticks in an unquoted body are scanned), and `$(..)` or backticks inside
double quotes are scanned as commands. Interpreter bodies (`python -c`) stay a documented blind spot.
"""
import os
import re

_REDIRECT_WRITE = frozenset((">", ">>", ">|", "&>", "&>>"))
_SEGMENT_END = frozenset((";", "&&", "||", "|", "&", "\n", "(", ")", "<(", ">(", "|&", ";;", "`"))
_OPS = ("<<<", "<<-", "&>>", "<<", "&>", ">>", ">|", ">&", "<&", "&&", "||", "|&", ";;", "<(", ">(",
        ";", "&", "|", "<", ">", "(", ")", "\n", "`")
_KEYWORDS = frozenset(("if", "then", "else", "elif", "while", "until", "do", "{", "}", "!"))
_WRAPPERS = frozenset(("sudo", "env", "command", "time", "nice", "nohup", "exec", "builtin", "timeout", "xargs", "stdbuf",
                       "setsid", "ionice", "watch"))
# Options of a wrapper that consume the next token; `timeout` also takes a duration positional.
_WRAPPER_VALUE_OPTS = {
    "sudo": ("-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "-r", "-t", "--user", "--group", "--host", "--prompt", "--chdir"),
    "env": ("-u", "-C", "--unset", "--chdir"), "nice": ("-n", "--adjustment"), "exec": ("-a",), "time": ("-f", "-o"),
    "timeout": ("-s", "-k", "--signal", "--kill-after"), "stdbuf": ("-i", "-o", "-e"), "ionice": ("-c", "-n", "-p", "-P", "-u"),
    "watch": ("-n", "-d", "--interval"), "xargs": ("-n", "-I", "-L", "-P", "-s", "-d", "-E", "-a", "-l"),
}
_SHELLS = frozenset(("bash", "sh", "zsh", "dash", "ksh"))
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
NO_WRITE_TARGETS = frozenset(("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/zero"))
MAX_DEPTH = 3

_PLAIN_READ = frozenset(("cat", "head", "tail", "less", "more", "nl", "tac", "wc", "bat", "strings", "xxd", "od", "diff", "cmp", "source", "."))
_PATTERN_READ = frozenset(("grep", "egrep", "fgrep", "rg", "ag", "awk", "gawk", "sed"))
_WRITE_ALL = frozenset(("rm", "rmdir", "mkdir", "touch", "unlink", "tee", "truncate"))
# Options that consume the next token (their value is not a path), per verb; a value-taking option listed in
# _FILE_OPTS names a file that is read.
_VALUE_OPTS = {
    "head": ("-n", "-c"), "tail": ("-n", "-c"), "grep": ("-e", "-f", "-m", "-A", "-B", "-C", "-d", "-D"),
    "egrep": ("-e", "-f", "-m", "-A", "-B", "-C"), "fgrep": ("-e", "-f", "-m", "-A", "-B", "-C"),
    "rg": ("-e", "-f", "-g", "-t", "-T", "-m", "-A", "-B", "-C", "-j", "-r"), "ag": ("-G", "-A", "-B", "-C", "-m"),
    "awk": ("-f", "-v", "-F"), "gawk": ("-f", "-v", "-F"), "sed": ("-e", "-f", "-s"),
    "cp": ("-t", "-S"), "mv": ("-t", "-S"), "mkdir": ("-m",), "touch": ("-t", "-d", "-r"), "truncate": ("-s", "-r"),
    "ln": ("-t",),
}
_FILE_OPTS = frozenset(("-f",))
_SCRIPT_OPTS = frozenset(("-e", "-f", "--regexp", "--file"))


def _balanced(text, start):
    """The text between the parenthesis that opens at `start - 1` and its match; ValueError when it never closes."""
    depth = 1
    for j in range(start, len(text)):
        depth += (text[j] == "(") - (text[j] == ")")
        if depth == 0:
            return text[start:j]
    raise ValueError("unbalanced command substitution")


def _substitutions(text):
    """The command texts inside `$(..)` and backticks of a string."""
    found, i = [], 0
    while i < len(text):
        if text.startswith("$(", i):
            inner = _balanced(text, i + 2)
            found.append(inner)
            i += len(inner) + 3
        elif text[i] == "`":
            end = text.find("`", i + 1)
            if end < 0:
                raise ValueError("unbalanced backtick")
            found.append(text[i + 1:end])
            i = end + 1
        else:
            i += 1
    return found


def _heredoc_bodies(command, pos, pending, subs):
    """Consume the bodies of the pending heredocs from `command[pos:]`; return the position after the last delimiter."""
    for delim, strip, quoted in pending:
        body = []
        while True:
            if pos > len(command):
                raise ValueError("unterminated heredoc <<%s" % delim)
            eol = command.find("\n", pos)
            line = command[pos:len(command) if eol < 0 else eol]
            pos = len(command) + 1 if eol < 0 else eol + 1
            if (line.lstrip("\t") if strip else line) == delim:
                break
            body.append(line)
        if not quoted:
            subs.append("\n".join(body))
    return pos


def _lex(command):
    """([(text, is_op)], substitution-bearing strings). Operators come out as atoms; quoted text is always a word."""
    toks, subs, pending = [], [], []
    buf, started, quoted, want = [], False, False, None
    i, n = 0, len(command)

    def end_word():
        nonlocal started, quoted, want
        if started:
            text = "".join(buf)
            if want is not None:
                pending.append((text, want, quoted))
                want = None
            toks.append((text, False))
        del buf[:]
        started = quoted = False

    while i < n:
        ch = command[i]
        if ch in " \t\r":
            end_word()
        elif ch == "#" and not started:
            while i < n and command[i] != "\n":
                i += 1
            continue
        elif ch == "\\":
            if i + 1 < n and command[i + 1] != "\n":
                buf.append(command[i + 1])
                started = quoted = True
            elif i + 1 >= n:
                buf.append("\\")
                started = quoted = True
            i += 2
            continue
        elif ch == "'":
            end = command.find("'", i + 1)
            if end < 0:
                raise ValueError("No closing quotation")
            buf.append(command[i + 1:end])
            started = quoted = True
            i = end + 1
            continue
        elif ch == '"':
            j, inner = i + 1, []
            while j < n and command[j] != '"':
                if command[j] == "\\" and j + 1 < n and command[j + 1] in '$`"\\\n':
                    inner.append("" if command[j + 1] == "\n" else command[j + 1])
                    j += 2
                    continue
                inner.append(command[j])
                j += 1
            if j >= n:
                raise ValueError("No closing quotation")
            text = "".join(inner)
            if "$(" in text or "`" in text:
                subs.append(text)
            buf.append(text)
            started = quoted = True
            i = j + 1
            continue
        else:
            op = next((o for o in _OPS if command.startswith(o, i)), None)
            if op is None:
                buf.append(ch)
                started = True
            else:
                if op == "`":
                    buf.append(op)  # like the `$` of `$(`: a substitution used as an argument is a word the guard cannot resolve
                    started = True
                end_word()
                toks.append((op, True))
                if op in ("<<", "<<-"):
                    want = op == "<<-"
                i += len(op)
                if op == "\n" and pending:
                    i = _heredoc_bodies(command, i, pending, subs)
                    del pending[:]
                continue
        i += 1
    end_word()
    if pending:
        raise ValueError("unterminated heredoc <<%s" % pending[0][0])
    return toks, subs


def _split_args(args, value_opts):
    """(positionals, flags, option values) for one command. `--` ends options."""
    positional, flags, values, i = [], [], [], 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            positional.extend(args[i + 1:])
            break
        if tok.startswith("-") and len(tok) > 1:
            flags.append(tok)
            if tok in value_opts and i + 1 < len(args):
                values.append((tok, args[i + 1]))
                i += 1
        else:
            positional.append(tok)
        i += 1
    return positional, flags, values


def joined(prefix, tok):
    if not prefix or tok.startswith(("/", "~")):
        return tok
    return prefix.rstrip("/") + "/" + tok


def _verb_paths(verb, args, prefix, out, depth):
    """Add the read and write path tokens of one simple command to `out` = (reads, writes, words)."""
    reads, writes = out[0], out[1]
    value_opts = _VALUE_OPTS.get(verb, ())
    positional, flags, values = _split_args(args, value_opts)
    if verb in _PLAIN_READ:
        reads.extend(joined(prefix, p) for p in positional)
    elif verb in _PATTERN_READ:
        scripted = any(f in _SCRIPT_OPTS or f.startswith("--regexp") or f.startswith("--file") for f in flags)
        files = positional if scripted else positional[1:]
        reads.extend(joined(prefix, p) for p in files)
        reads.extend(joined(prefix, v) for f, v in values if f in _FILE_OPTS)
        if verb == "sed" and any(f.startswith("-i") or f.startswith("--in-place") for f in flags):
            writes.extend(joined(prefix, p) for p in files)
    elif verb in ("cp", "mv"):
        target = dict(values).get("-t")
        if target is not None:
            sources, dest = positional, [target]
        else:
            sources, dest = positional[:-1] or positional, positional[-1:] if len(positional) > 1 else []
        reads.extend(joined(prefix, p) for p in sources)
        writes.extend(joined(prefix, p) for p in (sources + dest if verb == "mv" else dest))
    elif verb == "ln":
        writes.extend(joined(prefix, p) for p in positional[-1:])
    elif verb in _WRITE_ALL:
        writes.extend(joined(prefix, p) for p in positional)
    elif verb == "dd":
        reads.extend(joined(prefix, a[3:]) for a in args if a.startswith("if="))
        writes.extend(joined(prefix, a[3:]) for a in args if a.startswith("of="))
    elif verb in _SHELLS:
        for i, a in enumerate(args[:-1]):
            if a.startswith("-") and "c" in a[1:] and not a.startswith("--"):
                _merge(out, _scan(args[i + 1], prefix, depth + 1))
                break


def _merge(out, sub):
    for mine, theirs in zip(out, sub):
        mine.extend(theirs)


def _strip_leading(words):
    """Drop assignments, shell keywords and wrappers (with their options and option values) from a command's front."""
    while words:
        head = os.path.basename(words[0])
        if _ASSIGN.match(words[0]) or words[0] in _KEYWORDS:
            words.pop(0)
        elif head in _WRAPPERS:
            words.pop(0)
            value_opts = _WRAPPER_VALUE_OPTS.get(head, ())
            while words and words[0].startswith("-") and words[0] != "-":
                opt = words.pop(0)
                if opt == "--":
                    break
                if opt in value_opts and words:
                    words.pop(0)
            if head == "timeout" and words:
                words.pop(0)
        else:
            break


def _scan(command, prefix, depth):
    if depth > MAX_DEPTH:
        raise ValueError("commands nested too deeply")
    out = ([], [], [])
    reads, writes, raw = out
    toks, subs = _lex(command)
    words, i = [], 0

    def flush():
        nonlocal prefix
        _strip_leading(words)
        if words:
            verb, args = os.path.basename(words[0]), words[1:]
            if verb == "cd":
                target = [a for a in args if not a.startswith("-")]
                prefix = joined(prefix, target[0]) if target else prefix
            else:
                _verb_paths(verb, args, prefix, out, depth)
        del words[:]

    while i < len(toks):
        tok, is_op = toks[i]
        nxt = toks[i + 1][0] if i + 1 < len(toks) and not toks[i + 1][1] else None
        if not is_op:
            if not (tok.isdigit() and i + 1 < len(toks) and toks[i + 1][1] and toks[i + 1][0][0] in "<>"):
                words.append(tok)  # a bare number in front of a redirection is a file-descriptor number
                raw.append((prefix, tok))
        elif tok in _SEGMENT_END:
            flush()
        elif tok in _REDIRECT_WRITE and nxt is not None:
            if nxt not in NO_WRITE_TARGETS:
                writes.append(joined(prefix, nxt))
            i += 1
        elif tok == ">&" and nxt is not None:
            if not (nxt.isdigit() or nxt == "-") and nxt not in NO_WRITE_TARGETS:
                writes.append(joined(prefix, nxt))
            i += 1
        elif tok == "<" and nxt is not None:
            reads.append(joined(prefix, nxt))
            i += 1
        elif tok in ("<<", "<<-", "<<<", "<&") and nxt is not None:
            i += 1
        i += 1
    flush()
    for text in subs:
        for inner in _substitutions(text):
            _merge(out, _scan(inner, prefix, depth + 1))
    return out


def bash_scan(command):
    """(reads, writes, words) of a shell command; see the module docstring. Raises ValueError on an unreadable command."""
    return _scan(command, "", 0)


def bash_paths(command):
    """(reads, writes): raw path tokens a shell command visibly reads and writes. Raises ValueError on an unreadable command."""
    return _scan(command, "", 0)[:2]
