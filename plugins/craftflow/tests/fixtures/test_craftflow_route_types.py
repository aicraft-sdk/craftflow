#!/usr/bin/env python3
"""H3: the new workflow types mint (or are refused) correctly, and the harvest hygiene checks hold.

Run: python3 tests/fixtures/test_craftflow_route_types.py   (non-zero exit on any FAIL)
Covers: QA/TRIAGE/CODEBASE-HEALTH mint, ORIENT refusal, QA without a session id fails closed with
nothing left behind, corpus heading uniqueness, `_clean_type`, the per-file size cap of the new
route files, and the DD-12 no-new-attribution-string grep with its control.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import craftflow_context_nudge_compact as nudge  # noqa: E402
import craftflow_router_corpus  # noqa: E402
import router_relocation_drills as drills  # noqa: E402

SCRIPT = PLUGIN_ROOT / "scripts" / "craftflow_workflow_id.py"
SESSION = "0123abcd-4567-89ab"
FILE_CAP = 18_500
NAME = "cc" + "10x"  # spelled in two parts so this file carries no hit itself
ATTRIBUTION_LINE = f"<!-- Adapted from {NAME} (MIT) @36c7b06 -->"
NEEDLE = NAME
SKIP_DIRS = {".git", "node_modules", "__pycache__"}
# DD-12: files that already carried the string on origin/main, pinned to their count.
PREEXISTING_HITS = {
    "skills/craftflow-router/references/workflow-kernel.md": 1,  # moved from SKILL.md (lean step 5 slice 2)
    "skills/craftflow-router/references/memory-finalize.md": 1,
    "skills/craftflow-router/references/post-agent-validation.md": 1,
    "scripts/craftflow_memory_repair.py": 5,
    "scripts/craftflow_context_migration.py": 8,
    "scripts/craftflow_runtime_benchmark.py": 3,
    "scripts/craftflow_worldclass_benchmark.py": 7,
    "tests/fixtures/test_memory_repair.py": 6,
    "tests/fixtures/router-rule-inventory.baseline.json": 4,
    "tests/fixtures/router-cut-plan.json": 2,
    "tests/fixtures/router-normative-review.doubt-verifier.json": 1,
    "tests/fixtures/router-nonnormative-report.pre-review.baseline.md": 1,
    "tests/fixtures/router-normative-allowlist.json": 1,
    # Added after cf0cb12a by the release-gate work (two commit-subject fixtures); pinned the same way.
    "tests/fixtures/test_version_bump.py": 2,
}

_passes = 0
_errors: list = []


def check(name: str, cond: bool, reason: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {reason}")
        print(f"  FAIL: {name}: {reason}")


def mint(project: Path, wf_type: str, session: str | None):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
    if session is not None:
        env["CLAUDE_CODE_SESSION_ID"] = session
    cmd = [sys.executable, str(SCRIPT), "--emit-env", "--init-artifact", "--project", str(project),
           "--workflow-type", wf_type, "--phase", wf_type.lower(), "--request", "x",
           "--task-tools-available", "false"]
    return subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(project))


def new_project(tmp: str, name: str) -> Path:
    project = Path(tmp) / name
    (project / ".craftflow" / "state").mkdir(parents=True)
    return project


def leftovers(project: Path) -> list:
    wf_dir = project / ".craftflow" / "state" / "workflows"
    return sorted(p.name for p in wf_dir.iterdir()) if wf_dir.is_dir() else []


def artifact_of(project: Path) -> dict:
    files = [p for p in (project / ".craftflow" / "state" / "workflows").glob("*.json")]
    return json.loads(files[0].read_text()) if len(files) == 1 else {}


def test_mints(tmp: str) -> None:
    for wf_type in ("QA", "TRIAGE", "CODEBASE-HEALTH"):
        project = new_project(tmp, "mint-" + wf_type)
        res = mint(project, wf_type, SESSION)
        art = artifact_of(project)
        check(f"{wf_type} mints", res.returncode == 0, res.stderr)
        check(f"{wf_type} artifact type", art.get("workflow_type") == wf_type, str(art.get("workflow_type")))
        stamp = art.get("telemetry", {}).get("router_readset_bytes")
        check(f"{wf_type} readset stamp is int", isinstance(stamp, int) and not isinstance(stamp, bool), repr(stamp))
        if wf_type == "QA":
            check("QA artifact carries the session id", art.get("session_id") == SESSION, str(art.get("session_id")))
    project = new_project(tmp, "orient")
    res = mint(project, "ORIENT", SESSION)
    check("ORIENT --init-artifact exits 2", res.returncode == 2, f"rc={res.returncode}")
    check("ORIENT refusal message", "ORIENT creates no artifact" in res.stderr, res.stderr)
    check("ORIENT leaves nothing behind", leftovers(project) == [], str(leftovers(project)))


def test_qa_needs_session(tmp: str) -> None:
    for label, session in (("unset", None), ("invalid", "x")):
        project = new_project(tmp, "qa-" + label)
        res = mint(project, "QA", session)
        check(f"QA {label} session exits 2", res.returncode == 2, f"rc={res.returncode} {res.stderr}")
        check(f"QA {label} session message", "Error: QA workflow needs a session id" in res.stderr, res.stderr)
        check(f"QA {label} session leaves nothing", leftovers(project) == [], str(leftovers(project)))
    project = new_project(tmp, "triage-nosession")
    res = mint(project, "TRIAGE", None)
    check("TRIAGE without a session still mints", res.returncode == 0 and len(leftovers(project)) == 3,
          f"rc={res.returncode} {res.stderr} {leftovers(project)}")


def test_headings_and_type() -> None:
    corpus = craftflow_router_corpus.read_corpus(PLUGIN_ROOT)
    problems = drills.heading_problems(corpus)
    check("corpus headings unique", problems == [], str(problems)[:300])
    check("_clean_type accepts QA", nudge._clean_type("QA") == "QA", str(nudge._clean_type("QA")))
    for wf_type in ("ORIENT", "TRIAGE", "CODEBASE-HEALTH"):
        check(f"_clean_type accepts {wf_type}", nudge._clean_type(wf_type.lower()) == wf_type, wf_type)


def test_sizes() -> None:
    files = sorted((PLUGIN_ROOT / "skills" / "craftflow-router" / "references").glob("qa-*.md"))
    files += sorted((PLUGIN_ROOT / "skills" / "_shared").glob("route-*.md"))
    check("route files found", len(files) >= 5, str(len(files)))
    for path in files:
        size = path.stat().st_size
        check(f"{path.name} <= {FILE_CAP} B", size <= FILE_CAP, str(size))
    live_qa = [p for p in files if p.name == "route-qa.md" or p.name.startswith("qa-")]
    check("the QA route and stage files are found", len(live_qa) >= 9, str([p.name for p in live_qa]))
    for path in live_qa:
        text = path.read_text(encoding="utf-8")
        check(f"{path.name} is live: no pending marker and no 'not yet available'",
              "(pending" not in text and "; pending" not in text and "not yet available" not in text.lower(), path.name)
    check("control: a dormant stub is detected", "not yet available" in "Not yet available in this release.".lower(), "")


def attribution_hits(root: Path) -> dict:
    """{relative path: count of case-insensitive hits outside exact attribution-comment lines}."""
    found: dict = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            count = sum(line.lower().count(NEEDLE) for line in text.splitlines() if line.strip() != ATTRIBUTION_LINE)
            if count:
                found[path.relative_to(root).as_posix()] = count
    return found


def attribution_violations(found: dict) -> list:
    return sorted(p for p, n in found.items() if p not in PREEXISTING_HITS or n > PREEXISTING_HITS[p])


def test_attribution(tmp: str) -> None:
    violations = attribution_violations(attribution_hits(PLUGIN_ROOT))
    check("no new attribution-name string under the plugin", violations == [], str(violations))
    ctrl = Path(tmp) / "ctrl"
    ctrl.mkdir()
    (ctrl / "adapted.md").write_text("a line\n" + ATTRIBUTION_LINE + "\nplain\n", encoding="utf-8")
    check("control: attribution comment alone passes", attribution_violations(attribution_hits(ctrl)) == [], "")
    (ctrl / "adapted.md").write_text("a line\n" + ATTRIBUTION_LINE + "\nsee " + NAME.upper() + " docs\n", encoding="utf-8")
    check("control: one extra string fails", attribution_violations(attribution_hits(ctrl)) == ["adapted.md"], "")


def run_pretooluse_hooks(payload_json: str, **kw) -> subprocess.CompletedProcess:
    """Both PreToolUse guards a Write/Edit/Bash payload meets (hooks.json): the protected-write guard, then the sibling
    triage-agent scope guard (`craftflow_triage_guard.py`, OD-2 B). Claude Code denies when any hook denies, so the first
    non-allow result (a deny, an error or stray output) is returned; two clean allows return the first."""
    first = None
    for script in ("craftflow_pretooluse_guard.py", "craftflow_triage_guard.py"):
        res = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / script)], input=payload_json, **kw)
        if res.returncode != 0 or res.stdout.strip() or res.stderr.strip():
            return res
        first = first or res
    return first


def classify_guard(rc: int, out: str, err: str) -> str:
    """'allow' only for the guard's explicit allow output (rc 0, empty stdout, empty stderr); 'deny' for a parsed deny decision;
    anything else (non-zero exit, stray output, an unparsable or non-deny JSON body) is reported, never read as an allow."""
    if rc != 0:
        return f"error rc={rc} {err[-200:]}"
    if not out.strip() and not err.strip():
        return "allow"
    try:
        body = json.loads(out)
    except ValueError:
        return f"unexpected output {out[:120]!r} {err[:80]!r}"
    decision = (body.get("hookSpecificOutput") or {}).get("permissionDecision") if isinstance(body, dict) else None
    return "deny" if decision == "deny" else f"unexpected output {out[:120]!r} {err[:80]!r}"


def guard_decision(project: Path, target: str, agent: str = "architecture-scanner") -> str:
    """'allow' or 'deny' from the real PreToolUse write guard for a subagent Write of `target` (payload shape per hooks.json)."""
    payload = {"tool_name": "Write", "cwd": str(project), "session_id": SESSION, "agent_id": f"agent-{agent}-1",
               "agent_type": f"craftflow:{agent}", "tool_input": {"file_path": target, "content": "<html></html>"}}
    env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT), CLAUDE_PROJECT_DIR=str(project))
    res = run_pretooluse_hooks(json.dumps(payload),
                               capture_output=True, text=True, env=env, cwd=str(project), timeout=60)
    return classify_guard(res.returncode, res.stdout, res.stderr)


def test_report_write_guard(tmp: str) -> None:
    """H6: the scanner's only Write (its report under .craftflow/codebase-health/) passes the write guard; a /tmp Write does not."""
    project = new_project(tmp, "guard")
    report = project / ".craftflow" / "codebase-health" / "x" / "report.html"
    check("a subagent Write to .craftflow/codebase-health/x/report.html is allowed", guard_decision(project, str(report)) == "allow",
          guard_decision(project, str(report)))
    check("a subagent Write to /tmp/x is denied", guard_decision(project, "/tmp/x") == "deny", guard_decision(project, "/tmp/x"))
    outside = Path(tmp) / "elsewhere" / "report.html"
    deny_body = json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "x"}})
    others = ((1, "", ""), (0, "{}", ""), (0, "", "warning"), (0, "garbage", ""), (0, '{"permissionDecision": "ask"}', ""))
    check("control: classify_guard reads only empty output as allow, a parsed deny as deny, everything else as neither",
          (classify_guard(0, "", ""), classify_guard(0, deny_body, "")) == ("allow", "deny")
          and all(classify_guard(rc, out, err) not in ("allow", "deny") for rc, out, err in others), "")
    check("a subagent Write to a report path outside the project is denied", guard_decision(project, str(outside)) == "deny",
          guard_decision(project, str(outside)))


def test_brief_write_guard(tmp: str) -> None:
    """H7: the triage-agent's only Write (its brief under .craftflow/triage/) passes the write guard; a /tmp Write does not."""
    project = new_project(tmp, "triage-guard")
    brief = project / ".craftflow" / "triage" / "x" / "brief.md"
    check("a subagent Write to .craftflow/triage/x/brief.md is allowed", guard_decision(project, str(brief), "triage-agent") == "allow",
          guard_decision(project, str(brief), "triage-agent"))
    check("a triage-agent Write to /tmp/x is denied", guard_decision(project, "/tmp/x", "triage-agent") == "deny", guard_decision(project, "/tmp/x", "triage-agent"))
    outside = Path(tmp) / "elsewhere" / "brief.md"
    check("a triage-agent Write to a brief path outside the project is denied", guard_decision(project, str(outside), "triage-agent") == "deny",
          guard_decision(project, str(outside), "triage-agent"))
    memory = project / ".craftflow" / "state" / "project" / "patterns.md"
    check("a triage-agent Write to a protected memory file is still denied", guard_decision(project, str(memory), "triage-agent") == "deny",
          guard_decision(project, str(memory), "triage-agent"))
    # H7 REM-FIX: write scope is enforced, not prose. The router's own `.out-of-scope/` write is a router (non-subagent) Write.
    oos = project / ".out-of-scope" / "x.md"
    src = project / "src" / "a.py"
    check("a triage-agent Write to .out-of-scope/x.md is denied", guard_decision(project, str(oos), "triage-agent") == "deny",
          guard_decision(project, str(oos), "triage-agent"))
    check("a triage-agent Write to src/a.py is denied", guard_decision(project, str(src), "triage-agent") == "deny",
          guard_decision(project, str(src), "triage-agent"))
    check("a triage-agent Write to .craftflow/triage/ itself (no uuid folder) is denied",
          guard_decision(project, str(project / ".craftflow" / "triage" / "brief.md"), "triage-agent") == "deny",
          guard_decision(project, str(project / ".craftflow" / "triage" / "brief.md"), "triage-agent"))
    check("a triage-agent Write escaping by .. is denied",
          guard_decision(project, str(project / ".craftflow" / "triage" / "x" / ".." / ".." / ".." / "src" / "a.py"), "triage-agent") == "deny",
          "dotdot")
    check("the scope is the triage-agent's only: another agent may still write src/a.py",
          guard_decision(project, str(src), "component-builder") == "allow", guard_decision(project, str(src), "component-builder"))
    router = {"tool_name": "Write", "cwd": str(project), "session_id": SESSION, "tool_input": {"file_path": str(oos), "content": "x"}}
    env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT), CLAUDE_PROJECT_DIR=str(project))
    res = run_pretooluse_hooks(json.dumps(router),
                               capture_output=True, text=True, env=env, cwd=str(project), timeout=60)
    check("the router's own .out-of-scope/x.md Write (no agent_type) stays allowed", classify_guard(res.returncode, res.stdout, res.stderr) == "allow",
          classify_guard(res.returncode, res.stdout, res.stderr))


def run_guard(project: Path, payload: dict) -> str:
    """Decision ('allow'/'deny'/...) of the real PreToolUse guard for an arbitrary payload."""
    env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT), CLAUDE_PROJECT_DIR=str(project))
    res = run_pretooluse_hooks(json.dumps(payload),
                               capture_output=True, text=True, env=env, cwd=str(project), timeout=60)
    return classify_guard(res.returncode, res.stdout, res.stderr)


def guard_reason(project: Path, payload: dict) -> str:
    env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT), CLAUDE_PROJECT_DIR=str(project))
    res = run_pretooluse_hooks(json.dumps(payload),
                               capture_output=True, text=True, env=env, cwd=str(project), timeout=60)
    try:
        return json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    except (ValueError, KeyError, TypeError):
        return ""


def bash_payload(project: Path, command: str, agent_type: str | None) -> dict:
    payload = {"tool_name": "Bash", "cwd": str(project), "session_id": SESSION, "tool_input": {"command": command}}
    if agent_type is not None:
        payload["agent_type"] = agent_type
        payload["agent_id"] = "agent-triage-1"
    return payload


# H7 REM-FIX 2: every shell write or tracker/branch mutation class the triage-agent (which holds Bash for `gh issue view`) must not make.
TRIAGE_BASH_DENIED = (
    ("redirect to .out-of-scope", "echo x > .out-of-scope/foo.md"),
    ("append redirect into src", "echo x >> src/a.py"),
    ("clobber redirect >|", "echo x >| src/a.py"),
    ("&> redirect", "echo x &> src/a.py"),
    ("heredoc to a file", "cat <<EOF > src/a.py\nbody\nEOF"),
    ("tee into src", "echo x | tee src/a.py"),
    ("tee -a into src", "echo x | tee -a src/a.py"),
    ("cp into src", "cp README.md src/b.py"),
    ("mv into src", "mv README.md src/b.py"),
    ("ln into src", "ln -s README.md src/b.py"),
    ("install into src", "install README.md src/b.py"),
    ("rm in src", "rm src/a.py"),
    ("touch in src", "touch src/new.py"),
    ("mkdir in src", "mkdir src/newdir"),
    ("sed -i", "sed -i s/a/b/ src/a.py"),
    ("sed -i with suffix", "sed -i.bak s/a/b/ src/a.py"),
    ("sed --in-place", "sed --in-place s/a/b/ src/a.py"),
    ("perl -pi", "perl -pi -e s/a/b/ src/a.py"),
    ("python -c open(w)", "python3 -c \"open('src/a.py','w').write('x')\""),
    ("python -c os.system", "python3 -c \"import os; os.system('echo x > src/a.py')\""),
    ("git commit", "git commit -m x"),
    ("git checkout", "git checkout main"),
    ("git switch", "git switch -c x"),
    ("git push", "git push origin main"),
    ("git reset", "git reset --hard"),
    ("git stash", "git stash"),
    ("git -C then checkout", "git -C . checkout main"),
    ("git diff --output", "git diff --output=src/a.py"),
    ("gh issue close", "gh issue close 12"),
    ("gh issue comment", "gh issue comment 12 -b x"),
    ("gh issue edit", "gh issue edit 12 --add-label x"),
    ("gh pr merge", "gh pr merge 3"),
    ("gh pr create", "gh pr create --title x"),
    ("gh pr checkout", "gh pr checkout 3"),
    ("gh -R repo issue close", "gh -R o/r issue close 12"),
    ("gh api -X POST", "gh api -X POST repos/o/r/issues"),
    ("gh api --method PATCH", "gh api --method PATCH repos/o/r/issues/12"),
    ("gh api with a field", "gh api repos/o/r/issues -f title=x"),
    ("curl -X POST", "curl -X POST https://example.com/x"),
    ("curl with data", "curl -d a=b https://example.com/x"),
    ("curl -o into src", "curl -o src/a.py https://example.com/x"),
    ("wget post data", "wget --post-data=a=b https://example.com/x"),
    ("wget default download", "wget https://example.com/x"),
    ("bash -c wrapper", "bash -c 'echo x > src/a.py'"),
    ("env wrapper", "env FOO=1 cp README.md src/b.py"),
    ("redirect to a variable target", "echo x > $OUT"),
    ("unparsable command", "echo \"unterminated > src/a.py"),
    ("write in a later subcommand", "ls && echo x > src/a.py"),
    ("git commit inside $( )", "echo $(git commit -m x)"),
    ("git commit inside backticks", "echo `git commit -m x`"),
    ("relative redirect after cd", "cd src && echo x > a.py"),
    ("xargs rm", "ls | xargs rm"),
    ("loop cp with a variable operand", "for f in a b; do cp $f src/x; done"),
    ("redirect after a subshell", "(echo x) > src/a.py"),
    ("wrapped git commit (timeout)", "timeout 5 git commit -m x"),
    ("git branch with a name", "git branch newname"),
    # REM-FIX 3: allow-list design: these were allowed by the deny-list and now deny by name (not on the allow-list)
    ("curl is not allow-listed (the agent reads the web with gh or WebFetch)", "curl -s https://example.com/x"),
    ("cp is not allow-listed (the brief is written with Write or a redirect)", "cp README.md .craftflow/triage/u1/notes.md"),
    ("test runners are interpreters: not allow-listed", "python3 -m pytest tests -q"),
)
TRIAGE_BASH_ALLOWED = (
    ("gh issue view", "gh issue view 12 --comments"),
    ("gh pr view", "gh pr view 3 --comments"),
    ("gh pr diff", "gh pr diff 3"),
    ("gh api GET", "gh api repos/o/r/issues/12"),
    ("git log", "git log --oneline -5"),
    ("git show", "git show HEAD"),
    ("git diff", "git diff"),
    ("git status", "git status"),
    ("cat", "cat README.md"),
    ("grep", "grep -rn foo src"),
    ("ls", "ls -la"),
    ("sed -n", "sed -n 1,5p README.md"),
    ("redirect to /dev/null", "ls > /dev/null"),
    ("stderr redirect to /dev/null", "ls missing 2>/dev/null"),
    ("fd dup 2>&1", "ls missing 2>&1"),
    ("redirect to stderr", "echo x > /dev/stderr"),
    ("brief redirect", "echo x > .craftflow/triage/u1/brief.md"),
    ("mkdir the brief folder", "mkdir -p .craftflow/triage/u1"),
    ("Memory First mkdir", "mkdir -p .craftflow/state"),
    ("git branch listing", "git branch -a"),
    ("a quoted > in a grep pattern", "grep -n 'a > b' README.md"),
    ("2>&1 into a pipe", "echo done 2>&1 | head"),
    ("gh issue view with --jq", "gh issue view 12 --json title,body --jq .title"),
    ("git stash list (false deny of the old deny-list)", "git stash list"),
    ("git reflog (false deny of the old deny-list)", "git reflog"),
    ("git notes list (false deny of the old deny-list)", "git notes list"),
    ("git tag --points-at HEAD (false deny of the old deny-list)", "git tag --points-at HEAD"),
    ("a heredoc body line holding > is data", "cat <<EOF\nhello > world\nEOF"),
)


def test_triage_bash_scope(tmp: str) -> None:
    """H7 REM-FIX 2: Bash with agent_type triage-agent cannot write outside .craftflow/triage/{uuid}/ or mutate a tracker/branch."""
    project = new_project(tmp, "triage-bash")
    for name, command in TRIAGE_BASH_DENIED:
        got = run_guard(project, bash_payload(project, command, "craftflow:triage-agent"))
        check(f"triage-agent Bash denied: {name}", got == "deny", f"{got} for {command!r}")
    for name, command in TRIAGE_BASH_ALLOWED:
        got = run_guard(project, bash_payload(project, command, "craftflow:triage-agent"))
        check(f"triage-agent Bash allowed: {name}", got == "allow", f"{got} for {command!r}")
    # named failure message: the deny names the rule and the reason class
    reason = guard_reason(project, bash_payload(project, "echo x > src/a.py", "craftflow:triage-agent"))
    check("the Bash deny names the triage-agent-bash-scope rule", "triage-agent-bash-scope" in reason and "src/a.py" in reason, reason)
    reason = guard_reason(project, bash_payload(project, "gh issue close 12", "craftflow:triage-agent"))
    check("the tracker-mutation deny names the command", "triage-agent-bash-scope" in reason and "gh issue close" in reason, reason)
    reason = guard_reason(project, bash_payload(project, "echo \"unterminated > src/a.py", "craftflow:triage-agent"))
    check("the unparsable deny says the command could not be parsed", "triage-agent-bash-scope" in reason and "could not be parsed" in reason, reason)
    # agent_type forms and unaffected callers
    check("bare triage-agent agent_type is denied too",
          run_guard(project, bash_payload(project, "gh issue close 12", "triage-agent")) == "deny", "bare")
    check("another agent is unaffected (git commit)",
          run_guard(project, bash_payload(project, "git commit -m x", "craftflow:component-builder")) == "allow", "other agent")
    check("another agent is unaffected (redirect into src)",
          run_guard(project, bash_payload(project, "echo x > src/a.py", "craftflow:component-builder")) == "allow", "other agent")
    check("a payload without agent_type is the router: unaffected (redirect into src)",
          run_guard(project, bash_payload(project, "echo x > src/a.py", None)) == "allow", "router")
    check("a payload without agent_type is the router: unaffected (gh issue close)",
          run_guard(project, bash_payload(project, "gh issue close 12", None)) == "allow", "router")
    check("an agent_type that merely contains triage-agent is not the triage-agent",
          run_guard(project, bash_payload(project, "git commit -m x", "craftflow:not-triage-agent")) == "allow", "suffix")
    # symlinked brief folder: the write resolves outside the scope (Bash and Write)
    (project / "src").mkdir()
    (project / ".craftflow" / "triage").mkdir(parents=True)
    link = project / ".craftflow" / "triage" / "linked"
    link.symlink_to(project / "src", target_is_directory=True)
    check("a Bash redirect through a symlinked triage uuid folder is denied",
          run_guard(project, bash_payload(project, "echo x > .craftflow/triage/linked/brief.md", "craftflow:triage-agent")) == "deny", "symlink")
    write = {"tool_name": "Write", "cwd": str(project), "session_id": SESSION, "agent_type": "craftflow:triage-agent",
             "tool_input": {"file_path": str(link / "brief.md"), "content": "x"}}
    check("a Write through a symlinked triage uuid folder is denied", run_guard(project, write) == "deny", "symlink write")
    edit = {"tool_name": "Edit", "cwd": str(project), "session_id": SESSION, "agent_type": "craftflow:triage-agent",
            "tool_input": {"file_path": str(project / "src" / "a.py"), "old_string": "a", "new_string": "b"}}
    check("an Edit-tool payload with agent_type triage-agent targeting src is denied", run_guard(project, edit) == "deny", "edit")
    bare = dict(write, agent_type="triage-agent", tool_input={"file_path": str(project / "src" / "a.py"), "content": "x"})
    check("a Write with the bare agent_type triage-agent is denied", run_guard(project, bare) == "deny", "bare write")
    noagent = {"tool_name": "Write", "cwd": str(project), "session_id": SESSION, "tool_input": {"file_path": str(project / "src" / "a.py"), "content": "x"}}
    check("a Write payload without agent_type is the router: unaffected", run_guard(project, noagent) == "allow", "router write")
    # {uuid} pin: the guard cannot know the Parent Workflow ID (the live-workflow lookup is mtime-latest, not per-dispatch),
    # so any non-empty uuid folder is in scope; documented, not pinned.
    other = project / ".craftflow" / "triage" / "some-other-uuid" / "brief.md"
    check("any non-empty uuid folder is accepted (the guard cannot know the Parent Workflow ID)",
          guard_decision(project, str(other), "triage-agent") == "allow", guard_decision(project, str(other), "triage-agent"))


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        test_mints(tmp)
        test_qa_needs_session(tmp)
        test_attribution(tmp)
        test_report_write_guard(tmp)
        test_brief_write_guard(tmp)
        test_triage_bash_scope(tmp)
    test_headings_and_type()
    test_sizes()
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
