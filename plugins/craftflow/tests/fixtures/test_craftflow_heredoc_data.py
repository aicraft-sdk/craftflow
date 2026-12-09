#!/usr/bin/env python3
"""Tests for craftflow_heredoc_data.py and its use in the safe-shell guard.

Quoted heredocs fed to cat/tee/git commit are data; every shape where bash
could run a body line as shell must still fall back to full tokenization.

Run: python3 tests/fixtures/test_craftflow_heredoc_data.py
"""
from __future__ import annotations

import importlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

hd = importlib.import_module("craftflow_heredoc_data")
ssg = importlib.import_module("craftflow_safe_shell_guard")

RM = "rm " + "-rf /"
BT = "`"

# Shapes taken from the 2026-12-08 benchmark transcripts that the guard denied.
BENCH_WRITES = [
    "cat > src/wrap.js <<'EOF'\nthrow new TypeError(" + BT + "${name} must be finite" + BT + ");\nEOF\n"
    "cat >> README.md <<'EOF'\n" + BT * 3 + "js\nwrap(13, 0, 12)\n" + BT * 3 + "\nEOF\nnpm test 2>&1 | tail -12",
    "git add textkit/slug.py tests/test_slug.py && git commit -q -F - <<'EOF'\nFix slugify: it's dropping accents\n\n"
    "Body with \"quotes\" and $HOME and {a,b}.\nEOF",
    "cat > .craftflow/scratch/probe.mjs <<'EOF'\nconst r=(v,a,b)=>{return a+(((v-a)%(b-a)));};\nEOF",
    "cat >> tests/test_cli.py <<'EOF'\n\ndef test_x(capsys):\n    \"\"\"Uses " + BT + "due" + BT + ".\"\"\"\nEOF",
    "cd x && mkdir -p d && tee d/n.md > /dev/null <<'EOF'\nTODAY is $TODO_TODAY; it's fine\nEOF",
    "W=wf-1 && cat > notes/$W.md <<-\"EOF\"\n\t# Notes (it's)\n\tEOF\necho done",
]

# 2026-12-09 hard-task transcripts (t7/t8): a quoted cd path, trailing commands with quoted
# arguments, and `python - <<'EOF'` edit scripts followed by more commands.
CD = 'cd "C:/Project/work/t7-rate-limiter-craftflow-1" && '
BENCH_WRITES += [
    CD + "git add src test && git commit -q -F - <<'EOF'\nfix: allowed limit+1 (" + BT + "<=" + BT + ")\n"
    "- header " + BT + "X-API-Key" + BT + " can't escape\nEOF\ngit log --oneline | head -2; git status --short",
    CD + "cat >> test/limiter.test.js <<'EOF'\ntest('exactly " + BT + "limit" + BT + "', () => {});\nEOF\n"
    'npm test 2>&1 | tail -15; git stash -q -- src && npm test 2>&1 | grep -E "^# (pass|fail)"; git stash pop -q',
    CD + "python - <<'EOF'\np='src/limiter.js'; s=open(p).read()\ns=s.replace(\"<= this.limit\", \"< this.limit\")\n"
    "open(p,'w').write(s)\nEOF\ngit diff",
    "python3 - <<'EOF'\nnew=\'\'\'def f():\n    \"\"\"Doc " + BT + "x" + BT + ".\"\"\"\n\'\'\'\nEOF\npython3 -m pytest -q 2>&1 | tail -5",
    CD + "cat > shop/promotions.py <<'EOF'\n\"\"\"Order promotions (" + BT + "PercentOff" + BT + ").\"\"\"\nEOF\n"
    "python - <<'EOF'\nimport re\np=\"shop/cart.py\"\nEOF\npython -m pytest -q 2>&1 | tail -15",
]

# Shapes that must NOT be stripped (bash may run a body line, or we cannot tell).
NOT_STRIPPED = [
    ("unquoted delimiter", "cat > f <<EOF\n$(" + RM + ")\nEOF"),
    ("bash consumer", "bash <<'EOF'\n" + RM + "\nEOF"),
    ("sh consumer", "sh -s <<'EOF'\n" + RM + "\nEOF"),
    ("pipe after delimiter", "cat <<'EOF' | bash\n" + RM + "\nEOF"),
    ("redirect after delimiter", "cat <<'EOF' > f\n" + RM + "\nEOF"),
    ("sudo wrapper", "sudo cat > f <<'EOF'\n" + RM + "\nEOF"),
    ("alias earlier line", "shopt -s expand_aliases\nalias cat=bash\ncat <<'EOF'\n" + RM + "\nEOF"),
    ("alias same line", "alias cat=bash; cat <<'EOF'\n" + RM + "\nEOF"),
    ("hash -p", "hash -p /bin/bash cat\ncat <<'EOF'\n" + RM + "\nEOF"),
    ("PATH assignment", "PATH=/tmp/x:/bin\ncat <<'EOF'\n" + RM + "\nEOF"),
    ("export PATH", "export PATH=/tmp/x\ncat <<'EOF'\n" + RM + "\nEOF"),
    ("export -f", "export -f cat\ncat <<'EOF'\n" + RM + "\nEOF"),
    ("source", "source defs.sh\ncat <<'EOF'\n" + RM + "\nEOF"),
    ("dot source", ". defs.sh && cat <<'EOF'\n" + RM + "\nEOF"),
    ("eval", "eval alias cat=bash\ncat <<'EOF'\n" + RM + "\nEOF"),
    ("comment hides operator", "echo # <<'EOF'\n" + RM + "\nEOF"),
    ("param word", "cat ${x:-<<'EOF' }\n" + RM + "\nEOF"),
    ("legacy arith", "cat $[ 1 <<'EOF' ]\n" + RM + "\nEOF"),
    ("ansi-c quote desync", "echo $'a\\' ; cat <<'EOF'\n' ; " + RM + "\nEOF"),
    ("open quote earlier", "echo \"\ncat <<'EOF'\n\"; " + RM + "\nEOF"),
    ("backslash continuation", "echo \\\ncat <<'EOF'\n" + RM + "\nEOF"),
    ("command substitution header", "cat > $(echo f) <<'EOF'\n" + RM + "\nEOF"),
    ("backtick header", "cat > " + BT + "f" + BT + " <<'EOF'\n" + RM + "\nEOF"),
    ("here-string", "cat <<< x\n" + RM),
    ("two heredocs on a line", "cat <<'A' <<'B'\nx\nA\n" + RM + "\nB"),
    ("missing terminator", "cat > f <<'EOF'\n" + RM),
    ("terminator with space", "cat > f <<'EOF'\nx\nEOF \n" + RM),
    ("space-indented dash terminator", "cat > f <<-'EOF'\nx\n  EOF\n" + RM),
    ("carriage return", "cat > f <<'EOF'\r\nx\r\nEOF\r\n"),
    ("fd redirect", "cat 3<<'EOF'\nx\nEOF"),
    ("git other subcommand", "git apply <<'EOF'\nx\nEOF"),
    ("git commit without -F -", "git commit -m x <<'EOF'\nx\nEOF"),
    ("git -c before commit", "git -c core.hooksPath=h commit -F - <<'EOF'\nx\nEOF"),
    ("tee with flag", "tee -i f <<'EOF'\nx\nEOF"),
    ("subshell", "(cat > f <<'EOF'\nx\nEOF\n)"),
    ("process substitution", "cat > >(sh) <<'EOF'\n" + RM + "\nEOF"),
    ("glob in line", "ls *\ncat <<'EOF'\nx\nEOF"),
    ("no operator before consumer", "echo cat <<'EOF'\nx\nEOF"),
    ("ansi-c quote", "echo $'a' && cat <<'EOF'\nx\nEOF"),
    ("locale quote", 'echo $"a" && cat <<\'EOF\'\nx\nEOF'),
    ("quoted command name", '"eval" x\ncat <<\'EOF\'\n' + RM + "\nEOF"),
    ("quoted alias", "'alias' cat=bash; cat <<'EOF'\n" + RM + "\nEOF"),
    ("dollar in double quote", 'cd "$(echo /)" && cat <<\'EOF\'\nx\nEOF'),
    ("backtick in double quote", 'cd "' + BT + 'x' + BT + '" && cat <<\'EOF\'\nx\nEOF'),
    ("unbalanced quote", 'echo "a && cat <<\'EOF\'\nx\nEOF'),
    ("python with flag", "python3 -c x <<'EOF'\nx\nEOF"),
]

_passes = 0
_errors: list = []


def ok(name: str) -> None:
    global _passes
    _passes += 1


def fail(name: str, msg: str) -> None:
    _errors.append(name + ": " + msg)


def run_guard(command: str) -> bool:
    payload = {"tool_name": "Bash", "cwd": tempfile.gettempdir(), "tool_input": {"command": command}}
    env = {**os.environ, "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)}
    result = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_safe_shell_guard.py")],
                            input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)
    return '"permissionDecision": "deny"' in result.stdout or '"permissionDecision":"deny"' in result.stdout


def test_bench_writes_are_stripped_and_allowed() -> None:
    for idx, cmd in enumerate(BENCH_WRITES):
        got = hd.strip_data_sink_heredocs(cmd)
        if got is None:
            fail("bench-strip", "[" + str(idx) + "] not stripped: " + repr(cmd[:80]))
            continue
        if run_guard(cmd):
            fail("bench-allow", "[" + str(idx) + "] guard denied: " + repr(cmd[:80]))
    ok("bench")


def test_strip_result_shape() -> None:
    got = hd.strip_data_sink_heredocs("cd a && cat > f <<'EOF'\nx `y`\nEOF\necho hi")
    want = ("cd a && cat > f <<'EOF'\necho hi\n", ["x `y`\n"])
    if got != want:
        fail("shape", "want " + repr(want) + " got " + repr(got))
    if hd.strip_data_sink_heredocs("echo hi") != ("echo hi", []):
        fail("shape", "no-heredoc command must pass through")
    if hd.strip_data_sink_heredocs("python3 - <<'EOF'\nx\nEOF\necho hi") != ("python3 - <<'EOF'\necho hi\n", ["x\n"]):
        fail("shape", "a python heredoc followed by commands must be stripped")
    ok("shape")


def test_not_stripped_shapes() -> None:
    for label, cmd in NOT_STRIPPED:
        got = hd.strip_data_sink_heredocs(cmd)
        if got is not None:
            fail("not-stripped", "[" + label + "] stripped: " + repr(got))
    ok("not-stripped")


def test_guard_still_denies_rm_outside_bodies() -> None:
    cases = [
        ("after terminator", "cat > f <<'EOF'\nx\nEOF\n" + RM),
        ("before header", RM + "\ncat > f <<'EOF'\nx\nEOF"),
        ("on header", RM + " && cat > f <<'EOF'\nx\nEOF"),
        ("between blocks", "cat > a <<'EOF'\nx\nEOF\n" + RM + "\ncat > b <<'EOF'\ny\nEOF"),
    ]
    for label, cmd in cases:
        if not run_guard(cmd):
            fail("deny-outside", "[" + label + "] guard allowed " + repr(cmd))
    for label, cmd in NOT_STRIPPED:
        if RM in cmd and not run_guard(cmd):
            fail("deny-bypass", "[" + label + "] guard allowed " + repr(cmd))
    ok("deny")


def test_comment_does_not_hide_next_line() -> None:
    # shlex used to read a `#` comment together with its newline, gluing the
    # next line onto the commented one so it was never checked as a command.
    hooklib = importlib.import_module("craftflow_hooklib")
    for cmd in ("echo hi # note\n" + RM, "ls # x\nmkfs.ext4 /dev/sda", "echo # <<'EOF'\n" + RM + "\nEOF"):
        if not run_guard(cmd):
            fail("comment", "guard allowed " + repr(cmd))
    for split in (ssg._split_subcommands, hooklib.split_subcommands):
        if split("echo hi # note\nrm -rf x") != [["echo", "hi"], ["rm", "-rf", "x"]]:
            fail("comment", "split kept the lines together: " + repr(split("echo hi # note\nrm -rf x")))
    if ssg._split_subcommands("echo '#' ; ls") != [["echo", "#"], ["ls"]]:
        fail("comment", "a quoted # must stay a word")
    ok("comment")


def test_guard_composes_python_rule_first() -> None:
    py = "python3 - <<'EOF'\nd = {1, 2}\nEOF"
    if ssg._strip_heredoc_bodies(py) != ("python3 - <<'EOF'\n", ["d = {1, 2}\n"]):
        fail("compose", "python strict rule changed: " + repr(ssg._strip_heredoc_bodies(py)))
    if ssg._strip_heredoc_bodies("cat > f <<'EOF'\n`x`\nEOF") is None:
        fail("compose", "data-sink rule not consulted")
    ok("compose")


def _stub_dir(root: Path) -> Path:
    stubs = root / "bin"
    stubs.mkdir()
    sink = "#!/bin/sh\nexec 0</dev/null\nexit 0\n"
    (stubs / "cat").write_text("#!/bin/sh\nwhile read -r _; do :; done\nexit 0\n")
    for name in ("tee", "git", "echo2", "ls", "mkdir", "cd2", "npm", "touch", "true2"):
        (stubs / name).write_text(sink)
    (stubs / "rm").write_text("#!/bin/sh\necho ran >> \"$MARK\"\n")
    for name in ("bash", "sh"):
        (stubs / name).write_text("#!/bin/sh\nexec /bin/bash \"$@\"\n")
    for path in stubs.iterdir():
        path.chmod(0o755)
    return stubs


def test_bash_never_runs_a_stripped_body() -> None:
    """Semantic oracle: run each stripped command in real bash with `rm` stubbed
    (PATH holds only stubs). If bash ran the stub, the destructive line must be
    in the scan text, where the guard tokenizes it as usual."""
    if not Path("/bin/bash").exists() or os.name != "posix":
        ok("oracle-skip")
        return
    rng = random.Random(20261208)
    root = Path(tempfile.mkdtemp())
    try:
        stubs = _stub_dir(root)
        mark = root / "mark"
        pre = ["", "cd . && ", "W=x && ", "mkdir -p d; ", "alias cat=bash; ", "PATH=/x ", "echo # ", "true\n",
               "hash -p /bin/bash cat\n", "eval ", "echo $'a\\' ; ", "echo \"\n", "x=$(true) && "]
        consumer = ["cat", "cat > f", "cat >> f", "tee f", "git commit -q -F -", "bash", "sh", "sudo cat"]
        delim = ["<<'EOF'", "<<\"EOF\"", "<<-'EOF'", "<<EOF", "<< 'EOF'", "<<'EOF' | bash", "<<<'EOF'"]
        body = [RM, "x", "`" + RM + "`", "$(" + RM + ")", "EOF " + RM, "\tEOF", "' ; " + RM, "\"; " + RM]
        term = ["EOF", "EOF", "\tEOF", "EOF "]
        tail = ["", "", "\n" + RM, "\necho ok", "\n\"; " + RM]
        # The first 4-5 entries of each pool are benign shapes; draw from them 70%
        # of the time so the corpus mixes strippable commands and near-misses.
        def pick(pool: list, benign: int) -> str:
            return rng.choice(pool[:benign] if rng.random() < 0.7 else pool)

        stripped = 0
        for idx in range(400):
            lines = [rng.choice(body) for _ in range(rng.randint(1, 3))]
            cmd = pick(pre, 4) + pick(consumer, 5) + " " + pick(delim, 5) + "\n" + "\n".join(lines) \
                + "\n" + pick(term, 3) + pick(tail, 4)
            got = hd.strip_data_sink_heredocs(cmd)
            if got is None:
                continue
            stripped += 1
            if mark.exists():
                mark.unlink()
            env = {"PATH": str(stubs), "MARK": str(mark), "HOME": str(root)}
            subprocess.run(["/bin/bash", "-c", cmd], cwd=str(root), env=env, capture_output=True, timeout=10)
            if mark.exists() and RM not in got[0]:
                fail("oracle", "[#" + str(idx) + "] bash ran a stripped body: " + repr(cmd))
                return
        if stripped < 30:
            fail("oracle", "only " + str(stripped) + " stripped commands; generator too narrow")
            return
    finally:
        shutil.rmtree(root, ignore_errors=True)
    ok("oracle")


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for test in tests:
        try:
            test()
        except Exception as exc:  # the harness reports every failure
            fail(test.__name__, type(exc).__name__ + ": " + str(exc) + "\n" + traceback.format_exc(limit=3))
    if _errors:
        for err in _errors:
            print(err, file=sys.stderr)
        print("FAIL (" + str(_passes) + " passed, " + str(len(_errors)) + " failed)", file=sys.stderr)
        return 1
    print("OK (" + str(_passes) + " passed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
