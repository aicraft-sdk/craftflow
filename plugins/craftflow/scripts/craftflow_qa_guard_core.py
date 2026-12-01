#!/usr/bin/env python3
"""Pure QA isolation decision (ADR-0075 AD-8, SPEC-0035 FR-012). No file reads, no logging, no env access.

`decide(tool, tool_input, cwd, live)` answers one PreToolUse call. `live` is None when no QA workflow is live for the
session (every payload is then allowed), else `{wf, phase_cursor, constraints, project_root, qa_home}`. Rules, when live:

  (a) a Read, Grep, Glob or Bash read under a `Denied reads:` path is denied (`qa-denied-read`);
  (b) in a planning phase, an Edit/Write/MultiEdit/NotebookEdit or detectable Bash write outside
      `.craftflow/qa/{wf}/` and `.craftflow/state/` is denied (`qa-planning-write`);
  (c) in any QA phase, an Edit/Write outside the project root and the QA home is denied (`qa-outside-root`);
  (d) a path that cannot be resolved is denied (`qa-unresolved-path`).

`decide` is total: an exception while live denies (`qa-guard-error`), never escapes. Documented blind spots: interpreter
bodies (`python -c`), tools Cursor does not route through preToolUse, and recursive searches rooted at an ancestor of a
denied path. The `Denied reads:` grammar is owned by tests/fixtures/qa-denied-reads-cases.json.
"""
import fnmatch
import os
import re
import shlex
import sys

PREFIX = "Denied reads:"
SEPARATOR = " — "
PLANNING_PHASES = frozenset(("qa", "qa-research", "qa-plan", "qa-plan-review", "qa-re-plan", "qa-plan-review-2"))
WRITE_TOOLS = frozenset(("Edit", "Write", "MultiEdit", "NotebookEdit"))
PATH_KEYS = ("file_path", "notebook_path", "path", "target_file", "filePath")
WILDCARDS = "*?["
NO_WRITE_TARGETS = frozenset(("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/zero"))

_REDIRECT_WRITE = frozenset((">", ">>", ">|", "&>", "&>>"))
_SEGMENT_END = frozenset((";", "&&", "||", "|", "&", "\n", "(", ")", "<(", ">(", "|&", ";;"))
_WRAPPERS = frozenset(("sudo", "env", "command", "time", "nice", "nohup", "exec", "builtin"))
_SHELLS = frozenset(("bash", "sh", "zsh", "dash", "ksh"))
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")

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


class _Unresolved(Exception):
    """A path or command the guard cannot resolve: denied while a QA workflow is live (rule d)."""


def planning_phase(phase):
    return isinstance(phase, str) and phase in PLANNING_PHASES


def denied_roots(constraints):
    """Paths named by `Denied reads: <path>[, <path>...] [ -- reason]` entries, in order. Invalid entries add nothing."""
    out = []
    if not isinstance(constraints, (list, tuple)):
        return out
    for entry in constraints:
        if not isinstance(entry, str) or not entry.startswith(PREFIX):
            continue
        paths = entry[len(PREFIX):].split(SEPARATOR, 1)[0]
        if paths.strip().startswith(PREFIX):
            continue
        out.extend(p.strip() for p in paths.split(", ") if p.strip())
    return out


# --- Bash command reading ---------------------------------------------------------------------------------------------

def _strip_heredocs(command):
    kept, pending = [], None
    for line in command.split("\n"):
        if pending is not None:
            if line.strip() == pending:
                pending = None
            continue
        kept.append(line)
        found = _HEREDOC.search(line)
        if found and "<<<" not in line:
            pending = found.group(2)
    return "\n".join(kept)


def _tokens(command):
    lex = shlex.shlex(_strip_heredocs(command), posix=True, punctuation_chars=";&|<>()\n")
    lex.whitespace = " \t\r"
    lex.commenters = ""
    return list(lex)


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


def _joined(prefix, tok):
    if not prefix or tok.startswith(("/", "~")):
        return tok
    return prefix.rstrip("/") + "/" + tok


def _verb_paths(verb, args, prefix, reads, writes, depth):
    """Add the read and write path tokens of one simple command."""
    value_opts = _VALUE_OPTS.get(verb, ())
    positional, flags, values = _split_args(args, value_opts)
    if verb in _PLAIN_READ:
        reads.extend(_joined(prefix, p) for p in positional)
    elif verb in _PATTERN_READ:
        scripted = any(f in _SCRIPT_OPTS or f.startswith("--regexp") or f.startswith("--file") for f in flags)
        files = positional if scripted else positional[1:]
        reads.extend(_joined(prefix, p) for p in files)
        reads.extend(_joined(prefix, v) for f, v in values if f in _FILE_OPTS)
        if verb == "sed" and any(f.startswith("-i") or f.startswith("--in-place") for f in flags):
            writes.extend(_joined(prefix, p) for p in files)
    elif verb in ("cp", "mv"):
        target = dict(values).get("-t")
        if target is not None:
            sources, dest = positional, [target]
        else:
            sources, dest = positional[:-1] or positional, positional[-1:] if len(positional) > 1 else []
        reads.extend(_joined(prefix, p) for p in sources)
        writes.extend(_joined(prefix, p) for p in (sources + dest if verb == "mv" else dest))
    elif verb == "ln":
        writes.extend(_joined(prefix, p) for p in positional[-1:])
    elif verb in _WRITE_ALL:
        writes.extend(_joined(prefix, p) for p in positional)
    elif verb == "dd":
        reads.extend(_joined(prefix, a[3:]) for a in args if a.startswith("if="))
        writes.extend(_joined(prefix, a[3:]) for a in args if a.startswith("of="))
    elif verb in _SHELLS and depth < 3:
        for i, a in enumerate(args[:-1]):
            if a.startswith("-") and "c" in a[1:] and not a.startswith("--"):
                sub_r, sub_w = _scan(args[i + 1], prefix, depth + 1)
                reads.extend(sub_r)
                writes.extend(sub_w)
                break


def _scan(command, prefix, depth):
    reads, writes = [], []
    toks = _tokens(command)
    words, i = [], 0

    def flush():
        nonlocal prefix
        while words and (_ASSIGN.match(words[0]) or os.path.basename(words[0]) in _WRAPPERS):
            wrapper = os.path.basename(words[0]) in _WRAPPERS
            words.pop(0)
            while wrapper and words and words[0].startswith("-"):
                words.pop(0)
        if words:
            verb, args = os.path.basename(words[0]), words[1:]
            if verb == "cd":
                target = [a for a in args if not a.startswith("-")]
                prefix = _joined(prefix, target[0]) if target else prefix
            else:
                _verb_paths(verb, args, prefix, reads, writes, depth)
        del words[:]

    while i < len(toks):
        tok = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        if tok in _SEGMENT_END:
            flush()
        elif tok in _REDIRECT_WRITE and nxt is not None:
            if nxt not in NO_WRITE_TARGETS:
                writes.append(_joined(prefix, nxt))
            i += 1
        elif tok == ">&" and nxt is not None:
            if not (nxt.isdigit() or nxt == "-") and nxt not in NO_WRITE_TARGETS:
                writes.append(_joined(prefix, nxt))
            i += 1
        elif tok == "<" and nxt is not None:
            reads.append(_joined(prefix, nxt))
            i += 1
        elif tok in ("<<", "<<<", "<<-") and nxt is not None:
            i += 1
        elif tok.isdigit() and nxt is not None and nxt[:1] in "<>":
            pass  # a file-descriptor number in front of a redirection
        else:
            words.append(tok)
        i += 1
    flush()
    return reads, writes


def bash_paths(command):
    """(reads, writes): raw path tokens a shell command visibly reads and writes. Raises ValueError on unbalanced quotes."""
    return _scan(command, "", 0)


# --- path resolution ----------------------------------------------------------------------------------------------------

def _fold(text):
    return text.casefold() if sys.platform == "darwin" else text


def _under(path, root):
    a, b = _fold(path), _fold(root)
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def _expand(token, base):
    if not isinstance(token, str) or not token or "\x00" in token:
        raise _Unresolved("path is empty, not text, or holds a NUL byte")
    path = os.path.expanduser(token)
    if not os.path.isabs(path):
        if not isinstance(base, str) or not os.path.isabs(base):
            raise _Unresolved("relative path with no absolute working directory")
        path = os.path.join(base, path)
    return path


def _abs(token, base):
    return os.path.realpath(_expand(token, base))


def _dynamic(token):
    if "$" in token or "`" in token:
        raise _Unresolved("path %r is built by the shell" % token)
    return token


def _resolve_roots(constraints, project_root):
    roots = []
    for raw in denied_roots(constraints):
        try:
            resolved = _abs(raw, project_root)
        except _Unresolved:
            continue
        roots.append((resolved, raw.endswith("/") or os.path.isdir(resolved), raw))
    return roots


def _glob_hit(parts, root_parts, root_is_dir):
    """True when a wildcard path pattern reaches into (a directory root) or onto (a file root) the root."""
    need = len(root_parts) + (1 if root_is_dir else 0)
    if len(parts) < need:
        return False
    for i, rp in enumerate(root_parts):
        if parts[i] == "**":
            return False
        if parts[i] != rp and not fnmatch.fnmatchcase(_fold(rp), _fold(parts[i])):
            return False
    return True


def _denied_by(token, base, roots):
    """The raw `Denied reads:` path that `token` (a literal path or a glob) resolves under, else None."""
    full = _expand(token, base)
    if any(c in token for c in WILDCARDS):
        parts = os.path.normpath(full).split(os.sep)
        for resolved, is_dir, raw in roots:
            if _glob_hit(parts, resolved.split(os.sep), is_dir):
                return raw
        literal = []
        for part in parts:
            if any(c in part for c in WILDCARDS):
                break
            literal.append(part)
        resolved_path = os.path.realpath(os.sep.join(literal) or os.sep)
    else:
        resolved_path = os.path.realpath(full)
    for resolved, _is_dir, raw in roots:
        if _under(resolved_path, resolved):
            return raw
    return None


# --- decision -------------------------------------------------------------------------------------------------------------

def _allow():
    return {"decision": "allow", "reason": ""}


def _deny(code, detail):
    return {"decision": "deny", "reason": "%s: %s" % (code, detail)}


def _tool_path(tool_input):
    for key in PATH_KEYS:
        if key in tool_input:
            return tool_input[key]
    return None


def _check_write(token, live_ctx, planning, shell=False):
    """A deny dict for a write to `token`, else None. Rule (b), and rule (c) for the Edit-family tools (not `shell`)."""
    root, wf, home, cwd = live_ctx
    path = _abs(_dynamic(token) if shell else token, cwd)
    if planning:
        allowed = (_abs(".craftflow/qa/" + wf, root), _abs(".craftflow/state", root))
        if not any(_under(path, a) for a in allowed):
            return _deny("qa-planning-write", "%s is outside .craftflow/qa/%s/ and .craftflow/state/ while planning" % (token, wf))
    if not shell and not _under(path, root) and not (home and _under(path, _abs(home, root))):
        return _deny("qa-outside-root", "%s is outside the project root and the QA home" % token)
    return None


def _decide(tool, tool_input, cwd, live):
    if not isinstance(live, dict):
        raise ValueError("live record is not an object")
    root, wf = live.get("project_root"), live.get("wf")
    if not isinstance(root, str) or not os.path.isabs(root) or not isinstance(wf, str) or not wf:
        raise ValueError("live record lacks project_root or wf")
    root = os.path.realpath(root)
    roots = _resolve_roots(live.get("constraints"), root)
    cwd = cwd if isinstance(cwd, str) and os.path.isabs(cwd) else root
    planning = planning_phase(live.get("phase_cursor"))
    if tool not in ("Read", "Grep", "Glob", "Bash") and tool not in WRITE_TOOLS:
        return _allow()
    if not isinstance(tool_input, dict):
        raise _Unresolved("tool input is not an object")

    def denied_read(token, base, shell=False):
        raw = _denied_by(_dynamic(token) if shell else token, base, roots)
        return _deny("qa-denied-read", "%s is under the Denied reads path %s" % (token, raw)) if raw else None

    if tool == "Read":
        return denied_read(_tool_path(tool_input), cwd) or _allow()
    if tool in ("Grep", "Glob"):
        arg = _tool_path(tool_input)
        base = cwd if arg is None else _abs(arg, cwd)
        found = denied_read(base, base)
        for key in ("pattern", "glob"):
            extra = tool_input.get(key)
            if found is None and isinstance(extra, str) and (tool == "Glob" or key == "glob"):
                found = denied_read(extra, base)
        return found or _allow()
    if tool in WRITE_TOOLS:
        home = live.get("qa_home")
        return _check_write(_tool_path(tool_input), (root, wf, home, cwd), planning) or _allow()
    command = tool_input.get("command")
    if not isinstance(command, str):
        raise _Unresolved("Bash command is not text")
    try:
        reads, writes = bash_paths(command)
    except ValueError as exc:
        raise _Unresolved("cannot parse the command: %s" % exc)
    for token in reads:
        found = denied_read(token, cwd, shell=True)
        if found:
            return found
    if planning:
        for token in writes:
            found = _check_write(token, (root, wf, live.get("qa_home"), cwd), True, shell=True)
            if found:
                return found
    return _allow()


def decide(tool, tool_input, cwd, live):
    """`{"decision": "allow"|"deny", "reason": str}`. live=None allows everything; never raises."""
    if live is None:
        return _allow()
    try:
        return _decide(tool, tool_input, cwd, live)
    except _Unresolved as exc:
        return _deny("qa-unresolved-path", str(exc))
    except Exception as exc:  # total by contract: while a QA run is live a failure to decide is a deny
        return _deny("qa-guard-error", "%s: %s" % (exc.__class__.__name__, exc))
