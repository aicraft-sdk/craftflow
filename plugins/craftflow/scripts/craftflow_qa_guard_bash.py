#!/usr/bin/env python3
"""Pure Bash command reading for the QA isolation guard (ADR-0075 AD-8). No file reads, no logging, no env access.

`bash_scan(command)` returns `(reads, writes, words)`: the raw path tokens a shell command visibly reads and writes, and
every word token as `(cd_prefix, text)` for the guard's last-resort checks. It raises ValueError on a command it cannot read
(unbalanced quote, unterminated heredoc, nesting too deep); the core turns that into a `qa-unresolved-path` deny.

The lexer is hand-written so that an operator is told from a quoted word: shlex hands back `;\\n`, `)|` or `&&(` as one
token and loses the difference between `;` and `';'`. Operators are split into atoms, `<<`/`<<-` open a heredoc only when
unquoted and outside arithmetic (`$((..))`, `((..))`, `$[..]`), its body is dropped but `$(..)` and backticks in an unquoted
body are scanned, `${..}` is one word (a `#` in it is not a comment), `$'..'` is decoded, `$".."` is a double-quoted word, and
`$(..)` or backticks inside double quotes are scanned as commands (quote-aware). `eval`, `su -c`, `ssh host cmd`, `env -S`,
`bash -c [--]` and a wrapper that is given a whole command string (`watch 'cmd'`) are scanned as commands. Interpreter
bodies (`python -c`) stay a documented blind spot, as do variables and substitutions in verbs the model does not know.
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
_SSH_VALUE_OPTS = ("-p", "-i", "-l", "-o", "-F", "-J", "-L", "-R", "-D", "-b", "-c", "-e", "-m", "-O", "-S", "-W", "-w", "-E", "-B", "-I", "-Q")
_SHELLS = frozenset(("bash", "sh", "zsh", "dash", "ksh"))
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_BRACE = re.compile(r"\{([^{}]*)\}")
NO_WRITE_TARGETS = frozenset(("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/zero"))
MAX_DEPTH = 3
MAX_BRACE = 256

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
    "ln": ("-t",), "ssh": _SSH_VALUE_OPTS,
}
_FILE_OPTS = frozenset(("-f",))
_SCRIPT_OPTS = frozenset(("-e", "-f", "--regexp", "--file"))


def _end_dq(text, j):
    """Index after the `"` that closes a double-quoted string whose body starts at `j`."""
    while j < len(text):
        if text[j] == "\\":
            j += 2
        elif text[j] == '"':
            return j + 1
        elif text.startswith("$(", j):
            j = _end_subst(text, j + 2)
        else:
            j += 1
    raise ValueError("No closing quotation")


def _end_subst(text, j):
    """Index after the `)` that closes a `$(` whose body starts at `j`; quotes and nested parentheses are respected."""
    depth = 1
    while j < len(text):
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "'":
            j = text.find("'", j + 1)
            if j < 0:
                break
        elif ch == '"':
            j = _end_dq(text, j + 1)
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    raise ValueError("unbalanced command substitution")


def _substitutions(text):
    """The command texts inside `$(..)` and backticks of a string."""
    found, i = [], 0
    while i < len(text):
        if text.startswith("$((", i) and _arith_end(text, i + 3, False):
            i += 3  # arithmetic, not a substitution: look for substitutions inside it
        elif text.startswith("$(", i):
            end = _end_subst(text, i + 2)
            found.append(text[i + 2:end - 1])
            i = end
        elif text[i] == "`":
            end = text.find("`", i + 1)
            if end < 0:
                raise ValueError("unbalanced backtick")
            found.append(text[i + 1:end])
            i = end + 1
        else:
            i += 1
    return found


def _arith_end(text, j, strict):
    """Index after the `))` that closes an arithmetic body starting at `j` (after the opening pair), else None. A body with
    `;` is a command list, and (when `strict`) a body with `(` may be nested subshells: neither is arithmetic."""
    depth = 2
    for k in range(j, len(text)):
        ch = text[k]
        if ch == ";" or (strict and ch == "("):
            return None
        depth += (ch == "(") - (ch == ")")
        if depth == 0:
            return k + 1 if text[k - 1] == ")" else None
    return None


def _group_end(text, j, open_ch, close_ch):
    """Index after the matching `close_ch` of a `${` or `$[` whose body starts at `j`."""
    depth = 1
    for k in range(j, len(text)):
        depth += (text[k] == open_ch) - (text[k] == close_ch)
        if depth == 0:
            return k + 1
    raise ValueError("unbalanced %s%s" % (open_ch, close_ch))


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


def _dq_body(command, i, subs):
    """(text, index after the closing quote) of the double-quoted string opening at `i`; `$(..)` is kept raw and recorded."""
    j, inner = i + 1, []
    while j < len(command) and command[j] != '"':
        if command[j] == "\\" and j + 1 < len(command) and command[j + 1] in '$`"\\\n':
            inner.append("" if command[j + 1] == "\n" else command[j + 1])
            j += 2
        elif command.startswith("$(", j):
            end = _end_subst(command, j + 2)
            inner.append(command[j:end])
            j = end
        else:
            inner.append(command[j])
            j += 1
    if j >= len(command):
        raise ValueError("No closing quotation")
    text = "".join(inner)
    if "$(" in text or "`" in text:
        subs.append(text)
    return text, j + 1


def _lex(command):
    """([(text, is_op)], substitution-bearing strings). Operators come out as atoms; quoted text is always a word."""
    toks, subs, pending = [], [], []
    buf, started, quoted, want, in_bt = [], False, False, None, False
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

    def group(end):
        """Take command[i:end] (arithmetic, `${..}`) into the current word; its substitutions are scanned."""
        nonlocal started
        text = command[i:end]
        buf.append(text)
        started = True
        if "$(" in text or "`" in text:
            subs.append(text)
        return end

    while i < n:
        ch = command[i]
        if ch in " \t\r":
            end_word()
        elif ch == "#" and not started:
            while i < n and command[i] != "\n" and not (in_bt and command[i] == "`"):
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
            text, i = _dq_body(command, i, subs)
            buf.append(text)
            started = quoted = True
            continue
        elif command.startswith("$'", i):
            j = i + 2
            while j < n and command[j] != "'":
                j += 2 if command[j] == "\\" else 1
            if j >= n:
                raise ValueError("No closing quotation")
            try:
                buf.append(command[i + 2:j].encode("utf-8").decode("unicode_escape"))
            except UnicodeDecodeError as exc:
                raise ValueError("bad $'..' escape: %s" % exc)
            started = quoted = True
            i = j + 1
            continue
        elif command.startswith('$"', i):
            i += 1  # a locale-translated string reads as the plain double-quoted string
            continue
        elif command.startswith("${", i):
            i = group(_group_end(command, i + 2, "{", "}"))
            continue
        elif command.startswith("$[", i):
            i = group(_group_end(command, i + 2, "[", "]"))
            continue
        elif command.startswith("$((", i) and _arith_end(command, i + 3, False):
            i = group(_arith_end(command, i + 3, False))
            continue
        elif command.startswith("((", i) and not started and (not toks or toks[-1][1]) and _arith_end(command, i + 2, True):
            end = _arith_end(command, i + 2, True)
            if "$(" in command[i:end] or "`" in command[i:end]:
                subs.append(command[i:end])
            i = end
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
                    in_bt = not in_bt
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


def _alternatives(body):
    if "," in body:
        return body.split(",")
    lo, _, hi = body.partition("..")
    try:
        a, b = int(lo), int(hi)
        if abs(b - a) >= MAX_BRACE:
            raise ValueError("brace range too large")
        return [str(k) for k in range(a, b + (1 if b >= a else -1), 1 if b >= a else -1)]
    except ValueError as exc:
        if "too large" in str(exc):
            raise
    if len(lo) == 1 and len(hi) == 1:
        a, b = ord(lo), ord(hi)
        return [chr(k) for k in range(a, b + (1 if b >= a else -1), 1 if b >= a else -1)]
    return [body]


def bash_expand(word):
    """Brace expansion of `a{b,c}d` and `{1..3}`; a word with no brace list is returned as is. ValueError when too large."""
    out = [word]
    for _ in range(8):
        grown, changed = [], False
        for w in out:
            m = next((m for m in _BRACE.finditer(w) if "," in m.group(1) or ".." in m.group(1)), None)
            if m is None:
                grown.append(w)
                continue
            changed = True
            grown.extend(w[:m.start()] + alt + w[m.end():] for alt in _alternatives(m.group(1)))
        out = grown
        if len(out) > MAX_BRACE:
            raise ValueError("brace expansion too large")
        if not changed:
            break
    return out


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
    elif verb == "eval" and args:
        _merge(out, _scan(" ".join(args), prefix, depth + 1))
    elif verb == "ssh" and len(positional) > 1:
        _merge(out, _scan(" ".join(positional[1:]), prefix, depth + 1))
    elif verb in _SHELLS or verb == "su":
        for i, a in enumerate(args[:-1]):
            if a.startswith("-") and "c" in a[1:] and (verb == "su" or not a.startswith("--")) or a == "--command":
                body = args[i + 1:]
                body = body[1:] if body[0] == "--" and len(body) > 1 else body
                _merge(out, _scan(body[0], prefix, depth + 1))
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
                if head == "env" and (opt == "-S" or opt.startswith("--split-string")):
                    split = opt.partition("=")[2] if "=" in opt else (words.pop(0) if words else "")
                    words.insert(0, split)  # env -S 'cmd args': the string is a command line
                elif opt in value_opts and words:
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
        if words and any(c.isspace() for c in words[0]):  # a wrapper was given a whole command line: `watch 'cat x'`
            _merge(out, _scan(" ".join(words), prefix, depth + 1))
        elif words:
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
