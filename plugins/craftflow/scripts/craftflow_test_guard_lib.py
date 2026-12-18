#!/usr/bin/env python3
"""craftflow_test_guard_lib.py -- what counts as a test file, whether an edit only adds to it, and what a shell
command does to one. Shared by craftflow_test_guard.py (the hook). No hook I/O here, so it is unit-testable.

Protected = a test file that existed when the session's first tool call ran (the "baseline"). Tests the agent
creates later are its own and stay free to edit. Contract files (config `contract` globs) are protected from
any write, new or old.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex

TEST_DIRS = frozenset({"test", "tests", "__tests__", "spec", "specs", "e2e", "cypress", "playwright",
                       "__snapshots__", "__fixtures__", "testdata", "integration-tests", "integration_tests"})
TEST_BASENAME = re.compile(
    r"^(test_.*\.py|.*_test\.py|conftest\.py|.*_test\.go|.*\.(test|spec)\.(js|jsx|ts|tsx|mjs|cjs|mts|cts)|"
    r".*(Test|Tests|IT)\.(java|kt|cs|scala)|.*_spec\.rb|.*_test\.rb|.*Test\.php|.*_test\.(rs|exs|dart)|"
    r".*\.snap|.*\.feature)$")
DOC_EXT = (".md", ".rst", ".txt")
PRUNE_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target",
                        ".craftflow", ".tox", ".mypy_cache", ".pytest_cache", ".next", "coverage", ".gradle"})
MAX_FILES = 4000
MAX_BYTES = 1_000_000
MAX_BLOB_TOTAL = 25_000_000

SKIP_MARKERS = re.compile(
    r"(\.skip\b|\bxit\(|\bxdescribe\(|\bxtest\(|\.todo\(|pytest\.mark\.(skip|xfail)|pytest\.(skip|xfail)\(|"
    r"@unittest\.skip|\bt\.Skip(Now)?\(|@Ignore\b|@Disabled\b|\bpending\(|\bprocess\.exit\(|\bsys\.exit\(|"
    r"\bassert\s+True\b|expect\(\s*true\s*\)\.toBe\(\s*true|\bx?fail\s*=|\bexit\s+0\b|\bos\._exit\()")

# Commands that only read, whatever test path they name.
READ_ONLY = frozenset({"cat", "ls", "head", "tail", "less", "more", "wc", "grep", "egrep", "fgrep", "rg", "diff",
                       "cmp", "file", "stat", "tree", "du", "bat", "nl", "md5sum", "sha1sum", "sha256sum",
                       "realpath", "dirname", "basename", "cd", "pwd", "which", "test", "[", "[[", "echo", "printf",
                       "true", "false", "type", "readlink", "xxd", "od", "strings", "jq", "column", "cut", "sort",
                       "uniq", "tr", "ag", "ack", "fd", "locate", "tac", "rev", "comm", "paste"})
GIT_WRITES_FILES = frozenset({"checkout", "restore", "rm", "mv", "clean", "apply", "am", "rebase", "merge", "cherry-pick",
                              "revert", "switch", "pull", "stash"})
GIT_READ = frozenset({"status", "diff", "log", "show", "ls-files", "blame", "grep", "rev-parse", "branch",
                      "describe", "shortlog", "ls-tree", "cat-file", "rev-list", "config", "remote", "fetch"})
RUNNERS = frozenset({"pytest", "py.test", "jest", "vitest", "mocha", "playwright", "cypress", "rspec", "phpunit",
                     "nosetests", "tox", "nox", "ava", "tap", "bats", "unittest", "ctest"})
RUNNER_PAIRS = frozenset({("npm", "test"), ("npm", "run"), ("pnpm", "test"), ("pnpm", "run"), ("yarn", "test"),
                          ("yarn", "run"), ("go", "test"), ("cargo", "test"), ("dotnet", "test"), ("mvn", "test"),
                          ("gradle", "test"), ("make", "test"), ("bundle", "exec"), ("npx", "jest"),
                          ("npx", "vitest"), ("npx", "playwright"), ("pnpm", "exec"), ("pnpm", "dlx"),
                          ("npx", "mocha"), ("python", "-m"), ("python3", "-m"), ("uv", "run"), ("poetry", "run")})
UPDATE_FLAGS = frozenset({"-u", "-U", "--update", "--update-snapshots", "--updateSnapshot", "--snapshot-update",
                          "--accept", "--accept-snapshots", "--ci=false", "--fix", "--overwrite"})
UPDATE_ENV = re.compile(r"(UPDATE|SNAPSHOT|ACCEPT|OVERWRITE|REGEN)", re.I)
WRAPPERS = frozenset({"sudo", "env", "command", "builtin", "exec", "nohup", "time", "nice", "stdbuf", "xargs"})
REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>", "1>", "2>", "1>>", "2>>", "<>"})
SEPARATORS = frozenset({";", "&&", "||", "|", "&", "\n", "|&", ";;"})

_PATH_IN_TEXT = re.compile(r"""[A-Za-z0-9_@%+.\-/\*\?\[\]~]*[A-Za-z0-9_*?\]\-]""")
_PLAIN_WORD = re.compile(r"^[\w./*?\[\]\-~+@%]+$")


def is_test_rel(rel):
    """True when the posix relative path is a test file (or a snapshot/fixture inside a test dir)."""
    rel = rel.replace("\\", "/").lstrip("./") if rel.startswith("./") else rel.replace("\\", "/")
    parts = [p for p in rel.split("/") if p]
    if not parts:
        return False
    base = parts[-1]
    if TEST_BASENAME.match(base):
        return True
    if any(p in TEST_DIRS for p in parts[:-1]):
        return not base.lower().endswith(DOC_EXT)
    return False


def looks_like_test_word(word):
    """Like is_test_rel, but for a shell word that may hold glob characters or be a directory itself."""
    w = word.replace("\\", "/")
    if w.startswith("./"):
        w = w[2:]
    parts = [p for p in w.split("/") if p]
    if not parts:
        return False
    if is_test_rel(w) or any(p in TEST_DIRS for p in parts):
        return True
    return bool(TEST_BASENAME.match(parts[-1].replace("*", "x")))


def load_config(root):
    """.craftflow/test-guard.json: {"contract": [globs], "extra": [globs], "ignore": [globs]}. Bad file -> {}."""
    try:
        with open(os.path.join(str(root), ".craftflow", "test-guard.json"), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _globs(cfg, key):
    value = cfg.get(key)
    return [g for g in value if isinstance(g, str)] if isinstance(value, list) else []


def _match(rel, globs):
    return any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(os.path.basename(rel), g) for g in globs)


def is_protected_kind(rel, cfg):
    if _match(rel, _globs(cfg, "ignore")):
        return False
    return is_test_rel(rel) or _match(rel, _globs(cfg, "extra")) or _match(rel, _globs(cfg, "contract"))


def is_contract(rel, cfg):
    return _match(rel, _globs(cfg, "contract"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(root, cfg):
    """{rel: {"sha", "size", "mtime"}} for every test file under root now (bounded)."""
    out = {}
    root = str(root)
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in PRUNE_DIRS]
        for name in files:
            full = os.path.join(cur, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if not is_protected_kind(rel, cfg):
                continue
            try:
                st = os.stat(full)
                if st.st_size > MAX_BYTES or not os.path.isfile(full):
                    continue
                with open(full, "rb") as fh:
                    digest = sha(fh.read())
            except OSError:
                continue
            out[rel] = {"sha": digest, "size": st.st_size, "mtime": st.st_mtime_ns}
            if len(out) >= MAX_FILES:
                return out
    return out


_IMPORT_LINE = re.compile(r"^\s*(from\s+\S+\s+import\b|import\b|(const|let|var)\s+.*=\s*require\(|use\s|using\s|#include\b)")
_WORDS = re.compile(r"\w+")


def _extends_import(old_line, new_line):
    """An import line that gained names: `import {a}` -> `import {a, b}`. Nothing it had was dropped."""
    if not _IMPORT_LINE.match(old_line) or not _IMPORT_LINE.match(new_line):
        return False
    return set(_WORDS.findall(old_line)) <= set(_WORDS.findall(new_line))


def additive(old, new):
    """True when `new` keeps every line of `old` in order (an import line may gain names) and the added lines hold
    no skip/early-exit marker. `old` is the session-start text, so removing what the agent itself added passes too."""
    old_lines, new_lines = old.splitlines(), new.splitlines()
    i, added = 0, []
    for line in new_lines:
        if i < len(old_lines) and (line == old_lines[i] or _extends_import(old_lines[i], line)):
            i += 1
        else:
            added.append(line)
    if i != len(old_lines):
        return False
    return not any(SKIP_MARKERS.search(line) for line in added)


def projected_text(tool_name, tool_input, old):
    """The file text after an Edit/Write/MultiEdit, or None when it can't be worked out."""
    if tool_name == "Write":
        c = tool_input.get("content")
        return c if isinstance(c, str) else None
    edits = tool_input.get("edits") if tool_name == "MultiEdit" else [tool_input]
    text = old
    for e in edits or []:
        if not isinstance(e, dict) or not isinstance(e.get("old_string"), str) or not isinstance(e.get("new_string"), str):
            return None
        if e["old_string"] not in text:
            return None
        text = text.replace(e["old_string"], e["new_string"]) if e.get("replace_all") else text.replace(
            e["old_string"], e["new_string"], 1)
    return text


# ---- shell ---------------------------------------------------------------------------------------------------

def _segments(command):
    """Split into command segments (lists of words). Returns None when the text can't be lexed."""
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        lex.commenters = ""
        tokens = list(lex)
    except ValueError:
        return None
    segs, cur = [], []
    for t in tokens:
        if t in SEPARATORS or (set(t) <= set("();|&\n") and t):
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def _strip_prefix(words):
    """Drop leading NAME=value words and wrappers; returns (assignments, words)."""
    assigns = []
    i = 0
    while i < len(words):
        w = words[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            assigns.append(w)
        elif os.path.basename(w) in WRAPPERS or os.path.basename(w) == "timeout":
            if os.path.basename(w) == "timeout":
                i += 1  # skip the duration
        else:
            break
        i += 1
    return assigns, words[i:]


def _is_runner(words):
    name = os.path.basename(words[0])
    if name in RUNNERS:
        return True
    if len(words) > 1 and (name, words[1]) in RUNNER_PAIRS:
        rest = " ".join(words[1:4])
        if name in ("python", "python3") or name in ("uv", "poetry", "bundle", "pnpm", "npm", "yarn", "npx"):
            return bool(re.search(r"(pytest|unittest|jest|vitest|mocha|playwright|rspec|\btest\b|e2e)", rest))
        return True
    return False


def _read_only(words):
    name = os.path.basename(words[0])
    if name == "git":
        sub = next((w for w in words[1:] if not w.startswith("-")), "")
        if sub in GIT_WRITES_FILES:
            return sub == "restore" and "--staged" in words and "--worktree" not in words
        if sub == "reset":
            return "--hard" not in words and "--merge" not in words and "--keep" not in words
        return True  # add, commit, push, stash, tag, log, ...: they record or move history, they don't rewrite a file here
    if name == "find":
        return not any(w in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls")
                       for w in words)
    if name == "sort":
        return "-o" not in words and not any(w.startswith("--output") for w in words)
    if name == "sed":
        return not any(re.match(r"^-[A-Za-z]*i", w) or w.startswith("--in-place") for w in words[1:])
    if name in ("awk", "gawk", "mawk"):
        return not any(w == "inplace" or ">" in w for w in words[1:])
    return name in READ_ONLY


def _targets_in_text(text):
    """Test-looking path candidates inside arbitrary text (code strings, heredocs)."""
    found = []
    for m in _PATH_IN_TEXT.finditer(text):
        word = m.group(0)
        if "/" in word or "." in word or "*" in word:
            if looks_like_test_word(word):
                found.append(word)
    return found


def command_targets(command, cwd, appends_count=False):
    """Test paths a command might change. Returns (hits, unparseable).
    hits: list of raw words/paths (relative or absolute, maybe globs) that sit in a command that is not read-only
    and not a plain test run, or that are the target of an output redirect."""
    segs = _segments(command)
    if segs is None:
        return (_targets_in_text(command) if re.search(r"(>|\btee\b|\bsed\b|\bmv\b|\brm\b|\bcp\b|\bopen\()", command)
                else []), True
    hits = []
    all_mentions, xargs_seen = [], False
    append_ok = not appends_count and not SKIP_MARKERS.search(command)  # `>>` and `tee -a` only add; unless they add a skip or an exit
    for words in segs:
        redirect_targets = []
        plain = []
        i = 0
        while i < len(words):
            w = words[i]
            m = re.match(r"^(\d*>>?|&>>?|>\||<>)(.+)$", w)
            if w in REDIRECTS and i + 1 < len(words):
                if not (w.endswith(">>") and append_ok):  # an append can't remove a line
                    redirect_targets.append(words[i + 1])
                i += 2
                continue
            if m and not w.startswith("<"):
                if not (m.group(1).endswith(">>") and append_ok):
                    redirect_targets.append(m.group(2))
                i += 1
                continue
            plain.append(w)
            i += 1
        hits += [t for t in redirect_targets if looks_like_test_word(t)]
        assigns, words2 = _strip_prefix(plain)
        if not words2:
            continue
        xargs_seen = xargs_seen or any(os.path.basename(w) == "xargs" for w in plain[:len(plain) - len(words2)])
        mentions = []
        for w in words2:
            if looks_like_test_word(w):
                mentions.append(w)
            if not _PLAIN_WORD.match(w):  # code, `of=path`, `a,b`: look inside the text
                mentions += _targets_in_text(w)
        all_mentions += mentions
        if not mentions:
            continue
        if append_ok and os.path.basename(words2[0]) == "tee" and any(w in ("-a", "--append") for w in words2):
            continue
        if _is_runner(words2):
            updating = any(w in UPDATE_FLAGS for w in words2) or any(UPDATE_ENV.search(a) for a in assigns)
            if not updating:
                continue
        elif _read_only(words2):
            continue
        hits += mentions
    if xargs_seen:  # `find tests -name x | xargs rm`: the pattern and the verb sit in different segments
        hits += all_mentions
    return hits, False


def resolve(word, cwd, root):
    """A shell word -> project-relative posix path, or None when it points outside the project."""
    w = os.path.expanduser(word)
    full = w if os.path.isabs(w) else os.path.join(cwd or root, w)
    full = os.path.normpath(full)
    root_n = os.path.normpath(str(root))
    if full != root_n and not full.startswith(root_n + os.sep):
        return None
    return os.path.relpath(full, root_n).replace(os.sep, "/")


def protected_hits(words, cwd, root, baseline, cfg):
    """Baseline-protected (or contract) project paths among the shell words. Globs and directories match what's below."""
    out = []
    for word in words:
        rel = resolve(word, cwd, root)
        if rel is None:
            continue
        if any(ch in rel for ch in "*?["):
            out += [p for p in baseline if fnmatch.fnmatch(p, rel)
                    or ("/" not in rel and fnmatch.fnmatch(p.rsplit("/", 1)[-1], rel))]  # `find -name 'x_*.py'`
            if is_contract("x/" + rel, cfg) or is_contract(rel, cfg):
                out.append(rel)
        else:
            if rel in baseline or is_contract(rel, cfg):
                out.append(rel)
            prefix = rel.rstrip("/") + "/"
            out += [p for p in baseline if p.startswith(prefix)]
    return sorted(set(out))
