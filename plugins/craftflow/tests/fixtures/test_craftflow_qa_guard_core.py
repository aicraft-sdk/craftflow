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
    check("(a) bash heredoc body is not a read", verdict("Bash", {"command": "cat > .craftflow/qa/wf-qa-1/n.md <<EOF\ncat secret/notes.md\nEOF\n"}, root, live), "allow")
    check("(a) bash python -c is a documented blind spot", verdict("Bash", {"command": "python3 -c \"print(open('secret/notes.md').read())\""}, root, live), "allow")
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
