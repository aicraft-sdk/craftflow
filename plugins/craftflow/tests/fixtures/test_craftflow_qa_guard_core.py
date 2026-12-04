#!/usr/bin/env python3
"""Tests for craftflow_qa_guard_core.py: the pure QA isolation decision (SPEC-0035 FR-012, SC-301..303).

    python3 tests/fixtures/test_craftflow_qa_guard_core.py

The `Denied reads:` grammar has one owner, tests/fixtures/qa-denied-reads-cases.json; it is loaded here, never copied.
"""
import importlib.util
import json
import os
import random
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "craftflow_qa_guard_core", os.path.join(HERE, "..", "..", "scripts", "craftflow_qa_guard_core.py"))
core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(core)

CASES = json.load(open(os.path.join(HERE, "qa-denied-reads-cases.json"), encoding="utf-8"))
FAILS = []


def check(name, got, want):
    if got == want:
        print("PASS " + name)
    else:
        FAILS.append(name)
        print("FAIL %s\n  got:  %r\n  want: %r" % (name, got, want))


def make_live(root, phase="qa-plan", constraints=None, home=None):
    return {
        "wf": "wf-qa-1",
        "phase_cursor": phase,
        "constraints": constraints if constraints is not None else ["Denied reads: secret/ — benchmark baseline"],
        "project_root": root,
        "qa_home": home,
    }


def verdict(tool, tool_input, root, live):
    return core.decide(tool, tool_input, root, live)["decision"]


# --- the pinned grammar: one owner, loaded not copied -------------------------------------------------------
check("the grammar fixture has cases", len(CASES) >= 8, True)
for case in CASES:
    check("denied_roots %r" % case["constraint"], core.denied_roots([case["constraint"]]), case["paths"])
check("denied_roots joins several entries in order",
      core.denied_roots([CASES[0]["constraint"], "unrelated", CASES[1]["constraint"]]),
      CASES[0]["paths"] + CASES[1]["paths"])
check("denied_roots tolerates non-strings and None", core.denied_roots([None, 3, {"a": 1}]), [])
check("denied_roots tolerates None constraints", core.denied_roots(None), [])

# --- planning phases ----------------------------------------------------------------------------------------
for ph in ("qa", "qa-research", "qa-plan", "qa-plan-review", "qa-re-plan", "qa-plan-review-2"):
    check("planning_phase %s" % ph, core.planning_phase(ph), True)
for ph in ("qa-preflight", "qa-build", "qa-execute", "build", "", None, 7):
    check("planning_phase %r is False" % (ph,), core.planning_phase(ph), False)

# --- bash_paths ---------------------------------------------------------------------------------------------
check("cat reads", core.bash_paths("cat denied/x"), (["denied/x"], []))
check("redirect writes", core.bash_paths("echo hi > out.txt"), ([], ["out.txt"]))
check("append writes", core.bash_paths("echo hi >> out.txt"), ([], ["out.txt"]))
check("fd dup is not a write", core.bash_paths("ls 2>&1"), ([], []))
check("dev null is not a write", core.bash_paths("cat a > /dev/null 2>/dev/null"), (["a"], []))
check("tee writes", core.bash_paths("echo x | tee -a log.txt"), ([], ["log.txt"]))
check("mkdir touch write", core.bash_paths("mkdir -p a/b && touch c"), ([], ["a/b", "c"]))
check("cp reads source writes dest", core.bash_paths("cp src.txt dst.txt"), (["src.txt"], ["dst.txt"]))
check("mv reads and writes both", core.bash_paths("mv a b"), (["a"], ["a", "b"]))
check("rm writes", core.bash_paths("rm -rf x y"), ([], ["x", "y"]))
check("ln writes the link", core.bash_paths("ln -s target link"), ([], ["link"]))
check("grep drops the pattern", core.bash_paths("grep -rn needle denied/"), (["denied/"], []))
check("grep -e keeps every positional", core.bash_paths("grep -e needle a b"), (["a", "b"], []))
check("sed -n drops the script", core.bash_paths("sed -n '1,5p' f.txt"), (["f.txt"], []))
check("sed -i is a write too", core.bash_paths("sed -i s/a/b/ f.txt"), (["f.txt"], ["f.txt"]))
check("awk drops the program", core.bash_paths("awk '{print $1}' f.txt"), (["f.txt"], []))
check("head tail less", core.bash_paths("head -n 3 a; tail b | less c"), (["a", "b", "c"], []))
check("input redirect reads", core.bash_paths("wc -l < secret/x"), (["secret/x"], []))
check("heredoc to a file writes the file, not the body",
      core.bash_paths("cat > out.md <<'EOF'\ncat secret/x\nEOF\n"), ([], ["out.md"]))
check("cd prefixes later relative paths", core.bash_paths("cd secret && cat notes.md"), (["secret/notes.md"], []))
check("cd leaves absolute paths alone", core.bash_paths("cd secret && cat /etc/hosts"), (["/etc/hosts"], []))
check("bash -c recurses", core.bash_paths("bash -c 'cat secret/x'"), (["secret/x"], []))
check("command substitution is seen", core.bash_paths("echo $(cat secret/x)"), (["secret/x"], []))
check("env assignment and sudo are skipped", core.bash_paths("FOO=1 sudo cat a"), (["a"], []))
check("python -c is not visible (documented limit)", core.bash_paths("python3 -c \"print(open('secret/x').read())\""), ([], []))
try:
    core.bash_paths("cat 'unterminated")
    check("unbalanced quote raises ValueError", "no raise", "ValueError")
except ValueError:
    check("unbalanced quote raises ValueError", "ValueError", "ValueError")

# --- grouped punctuation, wrappers, heredocs (the H10 hunt: C1, C2, H3) -----------------------------------------
check("a grouped redirect after a subshell is a write", core.bash_paths("(echo hi)>out.txt"), ([], ["out.txt"]))
check("a quoted separator is a word, not a separator", core.bash_paths("cat ';' a"), ([";", "a"], []))
check("sudo option value is dropped", core.bash_paths("sudo -u root cat a"), (["a"], []))
check("nice option value is dropped", core.bash_paths("nice -n 5 cat a"), (["a"], []))
check("timeout duration is dropped", core.bash_paths("timeout 5 cat a"), (["a"], []))
check("timeout option value and duration are dropped", core.bash_paths("timeout -s KILL 5 cat a"), (["a"], []))
check("xargs, stdbuf, ionice, setsid, watch are wrappers",
      core.bash_paths("xargs -n 1 cat a; stdbuf -o L cat b; ionice -c 3 cat c; setsid cat d; watch -n 2 cat e"), (["a", "b", "c", "d", "e"], []))
check("shell keywords start a segment", core.bash_paths("if true; then cat a; else cat b; fi; { cat c; }; ! cat d"), (["a", "b", "c", "d"], []))
check("a heredoc operator inside quotes is text", core.bash_paths('echo "use <<EOF here"\ncat a'), (["a"], []))
check("a heredoc operator inside a comment is text", core.bash_paths("echo hi # <<EOF\ncat a"), (["a"], []))
check("<<- strips leading tabs on the delimiter line", core.bash_paths("cat > o <<-EOF\n\tbody\n\tEOF\ncat a"), (["a"], ["o"]))
# --- round 2: lexer-vs-bash gaps (C-N1, H-N1..H-N4, M-N2) -----------------------------------------------------
check("C-N1 $(( )) shift is not a heredoc", core.bash_paths("echo $((1<<2))\ncat a\n2"), (["a"], []))
check("C-N1 (( )) shift is not a heredoc", core.bash_paths("(( x = 1 << 2 ))\ncat a\n2"), (["a"], []))
check("C-N1 $[ ] shift is not a heredoc", core.bash_paths("echo $[1<<2]\ncat a\n2]"), (["a"], []))
check("C-N1 a subshell that starts with (( is still a subshell", core.bash_paths("((true); cat a)"), (["a"], []))
check("C-N1 a substitution inside arithmetic is scanned", core.bash_paths("echo $(( $(cat a) + 1 ))"), (["a"], []))
check("H-N1 # inside ${ } is not a comment", core.bash_paths("echo ${x:-a #b}; cat a"), (["a"], []))
check("H-N1 # inside backticks ends at the backtick", core.bash_paths("echo `echo hi #`; cat a"), (["a"], []))
check("H-N3 bash -c -- takes the next word", core.bash_paths("bash -c -- 'cat a'"), (["a"], []))
check("H-N3 eval runs its words", core.bash_paths("eval 'cat a'"), (["a"], []))
check("H-N3 su -c runs its string", core.bash_paths("su root -c 'cat a'"), (["a"], []))
check("H-N3 watch runs its string", core.bash_paths("watch -n 2 'cat a'"), (["a"], []))
check("H-N3 env -S runs its string", core.bash_paths("env -S 'cat a'"), (["a"], []))
check("H-N3 env --split-string= runs its string", core.bash_paths("env --split-string='cat a'"), (["a"], []))
check("H-N3 ssh host command", core.bash_paths("ssh -p 22 host cat a"), (["a"], []))
check("H-N4 $'..' is decoded", core.bash_paths("cat $'s\\x65cret/a\\t'"), (["secret/a\t"], []))
check("H-N4 $\"..\" is a double-quoted word", core.bash_paths('cat $"a b"'), (["a b"], []))
check("H-N4 brace expansion lists", core.bash_expand("s{ecret,x}/a{1..3}"), ["secret/a1", "secret/a2", "secret/a3", "sx/a1", "sx/a2", "sx/a3"])
check("H-N4 a word with no brace list is itself", core.bash_expand("a{b}c"), ["a{b}c"])
check("M-N2 quote-aware substitution in double quotes", core.bash_paths('echo "$(echo "a")"; x="$(cat "b")"'), (["b"], []))
check("a here-string is not a heredoc", core.bash_paths("cat <<< hi\ncat a"), (["a"], []))
try:
    core.bash_paths("cat > o <<EOF\nbody\ncat a")
    check("an unterminated heredoc raises ValueError", "no raise", "ValueError")
except ValueError:
    check("an unterminated heredoc raises ValueError", "ValueError", "ValueError")
try:
    core.bash_paths("cat <<EOF")
    check("a heredoc with no body or delimiter raises ValueError", "no raise", "ValueError")
except ValueError:
    check("a heredoc with no body or delimiter raises ValueError", "ValueError", "ValueError")
check("a substitution inside double quotes is scanned", core.bash_paths('echo "a $(cat x) `cat y`"'), (["x", "y"], []))
check("a substitution inside single quotes is text", core.bash_paths("echo '$(cat x)'"), ([], []))
check("an unquoted heredoc body is scanned for substitutions", core.bash_paths("cat <<EOF\n$(cat a) and `cat b`\nEOF"), (["a", "b"], []))
check("a quoted heredoc body is not", core.bash_paths("cat <<'EOF'\n$(cat a)\nEOF"), ([], []))
check("bash_scan also returns every word", core.bash_scan("echo hi secret/a")[2], [("", "echo"), ("", "hi"), ("", "secret/a")])
check("QA phases: the frozen 13 tokens", sorted(core.QA_PHASES), sorted(
    "qa qa-research qa-plan qa-re-plan qa-plan-review qa-plan-review-2 qa-preflight qa-build re-qa-build qa-review qa-hunt qa-execute re-qa-execute".split()))
check("denied_problems names a doubled prefix",
      core.denied_problems(["Denied reads: Denied reads: a.md — x", "Denied reads:", "Denied reads: ok/ — y", "other"]), ["Denied reads: Denied reads: a.md — x", "Denied reads:"])
check("denied_problems matches the pinned grammar", core.denied_problems([c["constraint"] for c in CASES]),
      [c["constraint"] for c in CASES if c["constraint"].startswith(core.PREFIX) and not c["valid"]])
check("denied_problems tolerates junk", core.denied_problems(None), [])

with tempfile.TemporaryDirectory() as tmp:
    root = os.path.realpath(tmp)
    os.makedirs(os.path.join(root, "secret", "deep"))
    os.makedirs(os.path.join(root, "src"))
    os.makedirs(os.path.join(root, ".craftflow", "qa", "wf-qa-1"))
    os.makedirs(os.path.join(root, ".craftflow", "state"))
    open(os.path.join(root, "secret", "notes.md"), "w").write("sentinel")
    open(os.path.join(root, "src", "a.py"), "w").write("x")
    os.symlink(os.path.join(root, "secret"), os.path.join(root, "src", "link-to-secret"))
    live = make_live(root)

    # --- (a) denied reads -----------------------------------------------------------------------------------
    for tool, key in (("Read", "file_path"), ("Grep", "path"), ("Glob", "path")):
        d = core.decide(tool, {key: "secret/notes.md"}, root, live)
        check("(a) %s of a denied file is denied" % tool, d["decision"], "deny")
    check("(a) the deny reason carries the stable code", core.decide("Read", {"file_path": "secret/notes.md"}, root, live)["reason"].startswith("qa-denied-read"), True)
    check("(a) absolute path", verdict("Read", {"file_path": os.path.join(root, "secret", "notes.md")}, "/", live), "deny")
    check("(a) path relative to cwd", verdict("Read", {"file_path": "notes.md"}, os.path.join(root, "secret"), live), "deny")
    check("(a) deeper file under a denied directory", verdict("Read", {"file_path": "secret/deep/x.md"}, root, live), "deny")
    check("(a) .. traversal into the denied directory", verdict("Read", {"file_path": "src/../secret/notes.md"}, root, live), "deny")
    check("(a) symlink to the denied directory", verdict("Read", {"file_path": "src/link-to-secret/notes.md"}, root, live), "deny")
    check("(a) the denied directory itself", verdict("Read", {"file_path": "secret"}, root, live), "deny")
    check("(a) a sibling with the same prefix is allowed", verdict("Read", {"file_path": "secret-other/x"}, root, live), "allow")
    check("(a) an unrelated read is allowed", verdict("Read", {"file_path": "src/a.py"}, root, live), "allow")
    check("(a) Grep without a path searches cwd and is allowed", verdict("Grep", {"pattern": "x"}, root, live), "allow")
    check("(a) Grep rooted in cwd=secret is denied", verdict("Grep", {"pattern": "x"}, os.path.join(root, "secret"), live), "deny")
    check("(a) Glob pattern naming the denied dir", verdict("Glob", {"pattern": "secret/**/*.md"}, root, live), "deny")
    check("(a) Glob wildcard dir segment that matches the denied dir", verdict("Glob", {"pattern": "s*/notes.md"}, root, live), "deny")
    check("(a) Glob of src is allowed", verdict("Glob", {"pattern": "src/**/*.py"}, root, live), "allow")
    check("(a) a file entry is denied exactly", verdict("Read", {"file_path": "docs/one.md"}, root, make_live(root, constraints=["Denied reads: docs/one.md"])), "deny")
    check("(a) several roots, second one hits", verdict("Read", {"file_path": "b.md"}, root, make_live(root, constraints=["Denied reads: a.md, b.md — two"])), "deny")
    check("(a) absolute denied root", verdict("Read", {"file_path": "/srv/data/tenant-b/x"}, root, make_live(root, constraints=["Denied reads: /srv/data/tenant-b/ — other"])), "deny")
    check("(a) an invalid constraint denies nothing", verdict("Read", {"file_path": "secret/notes.md"}, root, make_live(root, constraints=["Denied reads: Denied reads: secret/ — x"])), "allow")

    # --- case-only differences on a case-insensitive host ---------------------------------------------------
    saved_platform = sys.platform
    try:
        sys.platform = "darwin"
        check("(a) case-only difference on macOS is denied", verdict("Read", {"file_path": "SECRET/Notes.md"}, root, live), "deny")
        sys.platform = "linux"
        check("(a) case-only difference on Linux is a different path", verdict("Read", {"file_path": "SECRET/Notes.md"}, root, live), "allow")
    finally:
        sys.platform = saved_platform

    # --- Bash reads -----------------------------------------------------------------------------------------
    for cmd in ("cat secret/notes.md", "grep -r needle secret/", "head -n 1 secret/notes.md", "cd secret && cat notes.md",
                "cat < secret/notes.md", "bash -c 'cat secret/notes.md'", "echo $(cat secret/notes.md)", "cp secret/notes.md /tmp/x",
                "sed -n 1p secret/notes.md", "cat s*/notes.md", "cat src/link-to-secret/notes.md"):
        check("(a) bash: %s" % cmd, verdict("Bash", {"command": cmd}, root, live), "deny")
    check("(a) bash heredoc body naming a denied path is denied by the raw-text backstop (reword it)",
          verdict("Bash", {"command": "cat > .craftflow/qa/wf-qa-1/n.md <<EOF\ncat secret/notes.md\nEOF\n"}, root, live), "deny")
    check("(a) bash heredoc body that names no denied path is allowed",
          verdict("Bash", {"command": "cat > .craftflow/qa/wf-qa-1/n.md <<EOF\ncat src/a.py\nEOF\n"}, root, live), "allow")
    check("(a) bash python -c with a literal denied path is caught by the raw-text backstop", verdict("Bash", {"command": "python3 -c \"print(open('secret/notes.md').read())\""}, root, live), "deny")
    check("(a) bash python -c with a built path is a documented blind spot", verdict("Bash", {"command": "python3 -c \"print(open('sec' + 'ret/notes.md').read())\""}, root, live), "allow")
    check("(a) bash ls src is allowed", verdict("Bash", {"command": "ls src && cat src/a.py"}, root, live), "allow")

    # --- (b) planning-phase writes --------------------------------------------------------------------------
    for tool, key in (("Edit", "file_path"), ("Write", "file_path"), ("MultiEdit", "file_path"), ("NotebookEdit", "notebook_path")):
        check("(b) %s outside the allowlist is denied in qa-plan" % tool, verdict(tool, {key: "src/a.py"}, root, live), "deny")
        check("(b) %s inside the qa folder is allowed" % tool, verdict(tool, {key: ".craftflow/qa/wf-qa-1/test-plan.md"}, root, live), "allow")
        check("(b) %s inside the state folder is allowed" % tool, verdict(tool, {key: ".craftflow/state/workflows/wf-qa-1.json"}, root, live), "allow")
    check("(b) the deny reason carries the stable code", core.decide("Write", {"file_path": "src/a.py"}, root, live)["reason"].startswith("qa-planning-write"), True)
    check("(b) another workflow's qa folder is denied", verdict("Write", {"file_path": ".craftflow/qa/wf-other/x.md"}, root, live), "deny")
    check("(b) .. escape out of the qa folder is denied", verdict("Write", {"file_path": ".craftflow/qa/wf-qa-1/../../../src/a.py"}, root, live), "deny")
    for ph in ("qa", "qa-research", "qa-plan-review", "qa-re-plan", "qa-plan-review-2"):
        check("(b) write denied in %s" % ph, verdict("Write", {"file_path": "src/a.py"}, root, make_live(root, phase=ph)), "deny")
    check("(b) qa-preflight is not a planning phase: writes in the project are allowed", verdict("Write", {"file_path": "src/a.py"}, root, make_live(root, phase="qa-preflight")), "allow")
    for cmd in ("echo x > src/a.py", "tee src/a.py", "mkdir src/new", "touch src/new", "cp .craftflow/state/x src/a.py", "mv a b", "rm src/a.py", "ln -s a src/l"):
        check("(b) bash write: %s" % cmd, verdict("Bash", {"command": cmd}, root, live), "deny")
    check("(b) bash write inside the qa folder is allowed", verdict("Bash", {"command": "echo x > .craftflow/qa/wf-qa-1/n.md && mkdir -p .craftflow/qa/wf-qa-1/sub"}, root, live), "allow")
    check("(b) bash redirect to /dev/null is allowed", verdict("Bash", {"command": "ls src > /dev/null 2>&1"}, root, live), "allow")
    check("(b) bash writes are allowed outside planning phases", verdict("Bash", {"command": "echo x > src/a.py"}, root, make_live(root, phase="qa-execute")), "allow")

    # --- (c) writes outside the project and QA home ---------------------------------------------------------
    outside = os.path.realpath(tempfile.gettempdir())
    home = os.path.join(outside, "qa-home-probe")
    check("(c) a write outside the project root is denied in any QA phase", verdict("Write", {"file_path": os.path.join(outside, "elsewhere.txt")}, root, make_live(root, phase="qa-execute")), "deny")
    check("(c) the deny reason carries the stable code", core.decide("Write", {"file_path": os.path.join(outside, "e.txt")}, root, make_live(root, phase="qa-execute"))["reason"].startswith("qa-outside-root"), True)
    check("(c) a write inside the QA home is allowed", verdict("Write", {"file_path": os.path.join(home, "topology.json")}, root, make_live(root, phase="qa-execute", home=home)), "allow")
    check("(c) a write inside the project is allowed in execute", verdict("Edit", {"file_path": "src/a.py"}, root, make_live(root, phase="qa-execute")), "allow")

    # --- (d) unresolvable paths -----------------------------------------------------------------------------
    for label, tool, ti in (
        ("NUL byte", "Read", {"file_path": "a\x00b"}),
        ("missing path", "Read", {}),
        ("non-string path", "Read", {"file_path": 12}),
        ("empty path", "Read", {"file_path": ""}),
        ("write NUL byte", "Write", {"file_path": "a\x00b"}),
        ("write with no path", "Edit", {}),
        ("bash variable", "Bash", {"command": "cat $TARGET"}),
        ("bash backtick", "Bash", {"command": "cat `pick`"}),
        ("bash unbalanced quote", "Bash", {"command": "cat 'oops"}),
        ("bash write via variable", "Bash", {"command": "echo x > $OUT"}),
    ):
        d = core.decide(tool, ti, root, live)
        check("(d) %s is denied" % label, d["decision"], "deny")
    check("(d) the deny reason carries the stable code", core.decide("Read", {}, root, live)["reason"].startswith("qa-unresolved-path"), True)
    check("(d) a non-dict tool_input is denied when live", verdict("Read", None, root, live), "deny")
    check("(d) a non-dict live constraints list never raises", core.decide("Read", {"file_path": "a"}, root, make_live(root, constraints="oops"))["decision"] in ("allow", "deny"), True)
    check("(d) a literal dollar in a Read path is a filename, not a shell variable", verdict("Read", {"file_path": "src/$lib/x.ts"}, root, live), "allow")
    check("(d) a literal dollar in a Write path inside the qa folder is allowed", verdict("Write", {"file_path": ".craftflow/qa/wf-qa-1/$x.md"}, root, live), "allow")
    check("(d) an unknown tool is allowed", verdict("WebFetch", {"url": "x"}, root, live), "allow")

    # --- C1: grouped punctuation must not swallow the next command ------------------------------------------
    for cmd in ("true;\ncat secret/notes.md", "true\n\ncat secret/notes.md", "(true);cat secret/notes.md", "true&&(cat secret/notes.md)",
                "(true)|cat secret/notes.md", "{ cat secret/notes.md; }", "if true; then cat secret/notes.md; fi", "true;(cat secret/notes.md)",
                "while true; do cat secret/notes.md; done", "! cat secret/notes.md", "time cat secret/notes.md", "(true)&&cat secret/notes.md"):
        check("C1 deny: %r" % cmd, verdict("Bash", {"command": cmd}, root, live), "deny")
    for sep in (";", ";\n", "\n\n", "&&(", ")|", "||", "|&", "&&", "|", "\n", ")&&(", ";;", " ; ( "):
        check("C1 property: A %r B scans B" % sep, verdict("Bash", {"command": "true" + sep + "cat secret/notes.md"}, root, live), "deny")
        check("C1 property: A %r B, B harmless" % sep, verdict("Bash", {"command": "true" + sep + "cat src/a.py"}, root, live), "allow")
    check("C1 (echo hi)>out.txt is a planning write", core.decide("Bash", {"command": "(echo hi)>out.txt"}, root, live)["reason"].startswith("qa-planning-write"), True)
    check("C1 grouped write is allowed inside the qa folder", verdict("Bash", {"command": "(echo hi)>.craftflow/qa/wf-qa-1/o.md"}, root, live), "allow")

    # --- C2: heredoc handling -------------------------------------------------------------------------------
    for cmd in ('echo "use <<EOF here"\ncat secret/notes.md', "echo '<<EOF'\ncat secret/notes.md", "echo hi # <<EOF\ncat secret/notes.md",
                "cat <<EOF\n$(cat secret/notes.md)\nEOF", "cat <<EOF\n`cat secret/notes.md`\nEOF", "cat <<EOF >o\nx\nEOF\ncat secret/notes.md"):
        check("C2 deny: %r" % cmd, verdict("Bash", {"command": cmd}, root, live), "deny")
    d = core.decide("Bash", {"command": "cat > .craftflow/qa/wf-qa-1/n.md <<EOF\nbody\ncat secret/notes.md"}, root, live)
    check("C2 an unterminated heredoc fails closed", (d["decision"], d["reason"].startswith("qa-unresolved-path")), ("deny", True))
    check("C2 a quoted-delimiter heredoc body with a substitution is text",
          verdict("Bash", {"command": "cat > .craftflow/qa/wf-qa-1/n.md <<'EOF'\n$(cat src/a.py)\nEOF\n"}, root, live), "allow")

    # --- H2/H3: the last-resort raw check -------------------------------------------------------------------
    for cmd in ("ls secret", "find secret -exec cat {} +", "jq . secret/notes.md", "tar cf - secret", "git show HEAD:secret/notes.md", "ln secret/notes.md x",
                "xargs -a secret/notes.md echo", "sudo -u root cat secret/notes.md", "nice -n 5 cat secret/notes.md", "timeout 5 cat secret/notes.md",
                "cat ';' secret/notes.md", "tool --file=secret/notes.md", "ls s*/deep", "cd src && cat ../secret/notes.md", "echo x; ls secret/deep", "ls 'secret'"):
        check("raw check deny: %r" % cmd, verdict("Bash", {"command": cmd}, root, live), "deny")
    check("raw check deny names the Denied reads path", "secret/" in core.decide("Bash", {"command": "ls secret"}, root, live)["reason"], True)
    for cmd in ("ls src", "git show HEAD:src/a.py", "echo secret-other", "tool --file=src/a.py", "timeout 5 cat src/a.py", "echo hello world", "ls src | wc -l"):
        check("raw check allow: %r" % cmd, verdict("Bash", {"command": cmd}, root, live), "allow")
    check("raw check: a here-string operand is text", verdict("Bash", {"command": "cat <<< hello"}, root, live), "allow")

    # --- round 2 ---------------------------------------------------------------------------------------------
    for cmd in ("echo $((1<<2))\ncat s*/notes.md\n2", "(( x = 1 << 2 ))\ncat s*/notes.md\n2", "echo $[1<<2]\ncat s*/notes.md\n2]",
                "echo ${x:-a #b}; cat s*/notes.md", "echo `echo hi #`; cat s*/notes.md",
                "cd /nonexistent; cat s*/notes.md", "(cd /tmp); cat s*/notes.md", "cd /tmp; cd -; cat s*/notes.md", "cd /tmp | cat s*/notes.md", "cd /tmp & cat s*/notes.md",
                "eval 'cat $X'", "su -c 'cat $X'", "watch 'cat $X'", "env -S 'cat $X'", "env --split-string='cat $X'", "ssh host 'cat $X'", "bash -c -- 'cat $X'",
                "eval 'cat s*/notes.md'", "tool 'a s*/notes.md'", "cat $'s\\x65cret/notes.md'", 'cat $"s*/notes.md"', "cat s{ecret,x}/notes.md", "cat {a,secret}/notes.md",
                "cat ~+/s*/notes.md", "cat ~-/s*/notes.md", 'echo "$(cat "s*/notes.md")"', "echo hi # secret/notes.md", 'echo "secret"', "ls ./secret",
                "cd src; cd ..; cat s*/notes.md"):
        check("round 2 deny: %r" % cmd, verdict("Bash", {"command": cmd}, root, live), "deny")
    for cmd in ("echo $((1<<2))", "echo $((1<<2)) && ls src", "(( x = 1 << 2 )); ls src", 'echo "$(echo "a")"', 'x="$(git rev-parse "HEAD")"', "eval 'echo hi'",
                "bash -c -- 'echo hi'", "ls src/{a,b}", "echo secret-other mysecret/x secrets", "echo ${x:-a #b}; ls src", "cat $'src/a.py'"):
        check("round 2 allow: %r" % cmd, verdict("Bash", {"command": cmd}, root, live), "allow")
    d = core.decide("Bash", {"command": "echo hi # secret/notes.md"}, root, live)
    check("backstop reason says to reword", (d["reason"].startswith("qa-denied-read"), "mentions the Denied reads path secret/" in d["reason"], "reword" in d["reason"]), (True, True, True))
    file_live = make_live(root, constraints=["Denied reads: docs/one.md — f", "Denied reads: /srv/data/tenant-b/ — abs"])
    check("backstop: a file root named in text", verdict("Bash", {"command": "echo docs/one.md"}, root, file_live), "deny")
    check("backstop: an absolute root named in text", verdict("Bash", {"command": "echo '/srv/data/tenant-b/x'"}, root, file_live), "deny")
    check("backstop: a file root with a longer name is allowed", verdict("Bash", {"command": "echo docs/one.md.bak docs/one.mdx"}, root, file_live), "allow")
    check("backstop: the absolute path of a relative root", verdict("Bash", {"command": "echo " + root + "/secret"}, root, live), "deny")
    check("backstop: only Bash is text-scanned (a Write body may name it)",
          verdict("Write", {"file_path": ".craftflow/qa/wf-qa-1/p.md", "content": "secret/"}, root, live), "allow")
    check("L-N1 a command over 64 KB is denied as unresolved", core.decide("Bash", {"command": "echo " + "a" * 65536}, root, live)["reason"].startswith("qa-unresolved-path"), True)
    big = " ".join(["ls src"] * 9000)
    t0 = time.perf_counter()
    check("L-N1 a 54 KB command is decided", verdict("Bash", {"command": big}, root, live), "allow")
    elapsed = time.perf_counter() - t0
    scale = max(float(os.environ.get("CRAFTFLOW_TIMING_BUDGET_SCALE", "1") or "1"), 1.0)
    check("L-N1 and in %.2f s, under 2 s x scale %.1f" % (elapsed, scale), elapsed < 2.0 * scale, True)

    # --- H5: an unknown phase is treated as planning --------------------------------------------------------
    for ph in sorted(core.QA_PHASES):
        want = "deny" if ph in core.PLANNING_PHASES else "allow"
        check("H5 known phase %s: write is %s" % (ph, want), verdict("Write", {"file_path": "src/a.py"}, root, make_live(root, phase=ph)), want)
    for ph in ("qa-future", "", None, 7, "QA-PLAN", "build"):
        d = core.decide("Write", {"file_path": "src/a.py"}, root, make_live(root, phase=ph))
        check("H5 unknown phase %r fails closed for a write" % (ph,),
              (d["decision"], d["reason"].startswith("qa-planning-write"), "not a known QA phase" in d["reason"]), ("deny", True, True))
    check("H5 unknown phase still allows the qa folder", verdict("Write", {"file_path": ".craftflow/qa/wf-qa-1/p.md"}, root, make_live(root, phase="qa-future")), "allow")
    check("H5 unknown phase still allows a read", verdict("Read", {"file_path": "src/a.py"}, root, make_live(root, phase="qa-future")), "allow")

    # --- M5: malformed and unresolvable Denied reads entries are surfaced -----------------------------------
    bad_live = make_live(root, constraints=["Denied reads: Denied reads: x — d", "Denied reads: secret/ — ok"])
    d = core.decide("Read", {"file_path": "src/a.py"}, root, bad_live)
    check("M5 an allow carries the malformed entry as a warning", (d["decision"], d.get("warnings")), ("allow", ["Denied reads: Denied reads: x — d"]))
    check("M5 a deny carries it too", core.decide("Read", {"file_path": "secret/notes.md"}, root, bad_live).get("warnings"), ["Denied reads: Denied reads: x — d"])
    check("M5 a clean constraint list has no warnings key", "warnings" in core.decide("Read", {"file_path": "src/a.py"}, root, live), False)
    d = core.decide("Read", {"file_path": "src/a.py"}, root, make_live(root, constraints=["Denied reads: a\x00b — nul"]))
    check("M5 an unresolvable root fails closed", (d["decision"], d["reason"].startswith("qa-unresolved-path")), ("deny", True))

# --- disengage: live=None allows everything (P2) -------------------------------------------------------------
check("live None allows a denied-looking read", verdict("Read", {"file_path": "secret/notes.md"}, "/", None), "allow")
check("live None allows a write", verdict("Write", {"file_path": "/etc/passwd"}, "/", None), "allow")
check("live None allows bash", verdict("Bash", {"command": "rm -rf / > $X"}, "/", None), "allow")
rng = random.Random(7)
TOOLS = ["Read", "Grep", "Glob", "Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "WebFetch", "", None, 5]
JUNK = ["secret/x", "/etc/passwd", "a\x00b", "", None, 7, "$X", "`x`", "'", "../../..", "> out", ["l"], {"d": 1}]
bad = []
for _ in range(220):
    ti = {rng.choice(["file_path", "path", "command", "pattern", "notebook_path", "x"]): rng.choice(JUNK) for _ in range(rng.randint(0, 3))}
    tool = rng.choice(TOOLS)
    cwd = rng.choice(["/", "", None, "relative", "/nonexistent/dir"])
    try:
        out = core.decide(tool, ti if rng.random() > 0.1 else rng.choice([None, [], "s", 3]), cwd, None)
    except Exception as exc:  # the property is that nothing escapes
        out = {"decision": "raised %r" % exc}
    if out["decision"] != "allow":
        bad.append((tool, ti, cwd, out))
check("200+ generated payloads with live=None all allow", bad, [])
# live set + junk: total (never raises), always a decision dict
crashed = []
live_junk = {"wf": "wf-x", "phase_cursor": "qa-plan", "constraints": ["Denied reads: s/"], "project_root": "/nonexistent-root", "qa_home": None}
for _ in range(220):
    ti = {rng.choice(["file_path", "path", "command", "pattern", "notebook_path"]): rng.choice(JUNK) for _ in range(rng.randint(0, 3))}
    try:
        out = core.decide(rng.choice(TOOLS), ti, rng.choice(["/", "", None, 4]), live_junk)
        if out.get("decision") not in ("allow", "deny") or not isinstance(out.get("reason"), str):
            crashed.append((ti, out))
    except Exception as exc:
        crashed.append((ti, repr(exc)))
check("decide is total when live (no exception escapes)", crashed, [])
check("a malformed live record denies", core.decide("Read", {"file_path": "a"}, "/", {"phase_cursor": "qa-plan"})["decision"], "deny")
check("a non-dict live record denies", core.decide("Read", {"file_path": "a"}, "/", "yes")["decision"], "deny")

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("PASS")
