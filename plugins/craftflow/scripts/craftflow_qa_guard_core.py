#!/usr/bin/env python3
"""Pure QA isolation decision (ADR-0075 AD-8, SPEC-0035 FR-012). No file reads, no logging, no env access.

`decide(tool, tool_input, cwd, live)` answers one PreToolUse call. `live` is None when no QA workflow is live for the
session (every payload is then allowed), else `{wf, phase_cursor, constraints, project_root, qa_home}`. Rules, when live:

  (a) a Read, Grep, Glob or Bash read under a `Denied reads:` path is denied (`qa-denied-read`). For Bash the modelled
      readers are checked first, then a last-resort raw check: any word of the command (also the part after `:` or `=`)
      that resolves under a denied root denies, whatever the verb (`ls secret`, `jq . secret/a`, `git show HEAD:secret/a`),
      each word tried unprefixed and under every directory a `cd` may have left (also whitespace parts, brace expansions,
      `~+`); then a raw-text backstop denies a command whose text names a denied root (project-relative, absolute or as
      written) even where the lexer lost it (a comment, a heredoc body, an eval string, an interpreter body): the deny asks
      the agent to reword. A Bash command over 64 KB is denied unresolved (`MAX_COMMAND`);
  (b) in a planning phase, an Edit/Write/MultiEdit/NotebookEdit or detectable Bash write outside
      `.craftflow/qa/{wf}/` and `.craftflow/state/` is denied (`qa-planning-write`). A phase_cursor that is not one of the
      frozen QA phase tokens (QA_PHASES) is treated as planning, and the deny says so;
  (c) in any QA phase, an Edit/Write outside the project root and the QA home is denied (`qa-outside-root`);
  (d) a path that cannot be resolved (also an unreadable command, an unterminated heredoc, a `Denied reads:` path that
      cannot be resolved) is denied (`qa-unresolved-path`).

`decide` is total: an exception while live denies (`qa-guard-error`), never escapes. A result carries `warnings` (the
`Denied reads:` entries the grammar rejects, see `denied_problems`) only when there are any; the shell logs them.

The Bash lexer and verb model live in craftflow_qa_guard_bash.py. Documented blind spots: interpreter bodies
(`python -c`, `perl -e`, scripts) whose path is built at run time (a literal path is caught by the backstop); a variable or
substitution in a verb the model does not know (`ls $X`, `find $D`), which no text check can resolve, tools Cursor does not route through preToolUse, recursive searches rooted at an
ancestor of a denied path (`grep -r .`, `find .`), and content that reaches the agent through an allowed source. Planning
writes are best effort: the verbs modelled as writers are redirections, `tee mkdir touch rm rmdir unlink truncate ln cp mv
dd of= sed -i`; unmodelled writers include `perl -pi`, `curl -o`, `wget -O`, `git checkout/apply/restore`, `rsync`,
`install`, `patch`, `awk` redirection and any interpreter. The `Denied reads:` grammar (`Denied reads: <path>[, <path>...]
[ — reason]`, an em dash with spaces) is owned by tests/fixtures/qa-denied-reads-cases.json.
"""
import fnmatch
import importlib.util
import os
import re
import sys


def _sibling(name):
    """Load a module that sits next to this file, whatever sys.path holds (the tests load the core by file path)."""
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_bash = _sibling("craftflow_qa_guard_bash")
bash_paths, bash_scan, bash_expand = _bash.bash_paths, _bash.bash_scan, _bash.bash_expand

PREFIX = "Denied reads:"
SEPARATOR = " — "
PLANNING_PHASES = frozenset(("qa", "qa-research", "qa-plan", "qa-plan-review", "qa-re-plan", "qa-plan-review-2"))
# The frozen phase tokens of a QA workflow (the signed H2 Task Metadata Contract); anything else is not a known phase.
QA_PHASES = PLANNING_PHASES | frozenset(("qa-preflight", "qa-build", "re-qa-build", "qa-review", "qa-hunt", "qa-execute", "re-qa-execute"))
WRITE_TOOLS = frozenset(("Edit", "Write", "MultiEdit", "NotebookEdit"))
PATH_KEYS = ("file_path", "notebook_path", "path", "target_file", "filePath")
WILDCARDS = "*?["
MAX_COMMAND = 65536  # a longer Bash command is denied unresolved while live: the scan must stay fast
MAX_PREFIXES = 16


class _Unresolved(Exception):
    """A path or command the guard cannot resolve: denied while a QA workflow is live (rule d)."""


def planning_phase(phase):
    return isinstance(phase, str) and phase in PLANNING_PHASES


def _entry_paths(entry):
    paths = entry[len(PREFIX):].split(SEPARATOR, 1)[0]
    if paths.strip().startswith(PREFIX):
        return []
    return [p.strip() for p in paths.split(", ") if p.strip()]


def _entries(constraints):
    if not isinstance(constraints, (list, tuple)):
        return []
    return [e for e in constraints if isinstance(e, str) and e.startswith(PREFIX)]


def denied_roots(constraints):
    """Paths named by `Denied reads: <path>[, <path>...] [ — reason]` entries, in order. Invalid entries add nothing."""
    return [p for entry in _entries(constraints) for p in _entry_paths(entry)]


def denied_problems(constraints):
    """The `Denied reads:` entries that name no path (doubled prefix, empty list): they deny nothing, so they are reported."""
    return [entry for entry in _entries(constraints) if not _entry_paths(entry)]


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
            raise _Unresolved("the Denied reads path %r cannot be resolved" % raw)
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
    root, wf, home, cwd, note = live_ctx
    path = _abs(_dynamic(token) if shell else token, cwd)
    if planning:
        allowed = (_abs(".craftflow/qa/" + wf, root), _abs(".craftflow/state", root))
        if not any(_under(path, a) for a in allowed):
            return _deny("qa-planning-write", "%s is outside .craftflow/qa/%s/ and .craftflow/state/ while planning%s" % (token, wf, note))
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
    phase = live.get("phase_cursor")
    known = isinstance(phase, str) and phase in QA_PHASES
    planning = planning_phase(phase) or not known  # an unknown phase fails closed: it is treated as planning
    note = "" if known else " (phase %r is not a known QA phase, so it is treated as planning)" % (phase,)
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
        return _check_write(_tool_path(tool_input), (root, wf, live.get("qa_home"), cwd, note), planning) or _allow()
    command = tool_input.get("command")
    if not isinstance(command, str):
        raise _Unresolved("Bash command is not text")
    if len(command) > MAX_COMMAND:
        raise _Unresolved("the command is longer than %d bytes" % MAX_COMMAND)
    try:
        reads, writes, words = bash_scan(command)
    except ValueError as exc:
        raise _Unresolved("cannot parse the command: %s" % exc)
    for token in reads:
        found = denied_read(token, cwd, shell=True)
        if found:
            return found
    if planning:
        for token in writes:
            found = _check_write(token, (root, wf, live.get("qa_home"), cwd, note), True, shell=True)
            if found:
                return found
    prefixes = {""} | {prefix for prefix, _word in words}  # every directory a `cd` may have left the shell in
    if len(prefixes) > MAX_PREFIXES:
        raise _Unresolved("the command changes directory too often to follow")
    for _prefix, word in words:  # last resort: a word that names a denied path is a read, whatever the verb
        try:
            pieces = _pieces(word)
        except ValueError as exc:
            raise _Unresolved("cannot expand %r: %s" % (word, exc))
        for piece in pieces:
            for prefix in sorted(prefixes):
                found = denied_read(_bash.joined(prefix, piece), cwd)
                if found:
                    return found
    found = _mentions(command, roots, root)  # backstop: the raw text names a denied path, however it is hidden
    return _deny("qa-denied-read", "the command mentions the Denied reads path %s; reword it so it does not name that path" % found) if found else _allow()


def _mentions(command, roots, project_root):
    """The raw `Denied reads:` path whose project-relative, absolute or written form appears in `command`, else None."""
    text = _fold(command)
    for resolved, _is_dir, raw in roots:
        names = {raw.rstrip("/"), resolved, os.path.relpath(resolved, project_root)}
        for name in names:
            if name in ("", ".") or name.startswith(".."):
                continue
            if re.search(r"(?<![\w.-])" + re.escape(_fold(name)) + r"(?![\w-]|\.\w)", text):
                return raw
    return None


def _pieces(word):
    """What a word may name: the word, its whitespace parts, each brace expansion, and each part around a `:` or `=`
    (`HEAD:secret/a`, `--file=secret/a`), minus options and shell-built text. `~+` is the working directory; `~-` is unknown."""
    seen = []
    for part in [word] + word.split():
        for expanded in bash_expand(part):
            if expanded.startswith("~-"):
                raise ValueError("~- is the previous directory")
            if expanded.startswith("~+"):
                expanded = "." + expanded[2:]
            for piece in [expanded] + re.split(r"[:=]", expanded) + ([expanded.split(":", 1)[1]] if ":" in expanded else []):
                if piece and not piece.startswith("-") and "$" not in piece and "`" not in piece and piece not in seen:
                    seen.append(piece)
    return seen


def decide(tool, tool_input, cwd, live):
    """`{"decision": "allow"|"deny", "reason": str}` (+ `warnings` when `Denied reads:` entries are rejected). live=None allows
    everything; never raises."""
    if live is None:
        return _allow()
    try:
        result = _decide(tool, tool_input, cwd, live)
    except _Unresolved as exc:
        result = _deny("qa-unresolved-path", str(exc))
    except Exception as exc:  # total by contract: while a QA run is live a failure to decide is a deny
        result = _deny("qa-guard-error", "%s: %s" % (exc.__class__.__name__, exc))
    warnings = denied_problems(live.get("constraints")) if isinstance(live, dict) else []
    if warnings:
        result["warnings"] = warnings
    return result
