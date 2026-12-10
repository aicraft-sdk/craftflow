#!/usr/bin/env python3
"""Live smoke run of Craftflow on the Cursor CLI, against throwaway fixture projects.

Cursor became Grok Build on 2026-11-30: the CLI is now `grok` (`grok -p ... --always-approve`); the legacy
`cursor-agent -p --force --trust` is still driven when that is what is installed. The flavor is read from `--help`.

Needs a machine where the CLI is installed and logged in, so it is not part of CI; run it after each release
(on David's PC through Remote Control). Each case gets a fresh git project, the project-local hooks resolved from this
checkout's hooks.json (what install-cursor.sh writes), and payload capture (label `cli-smoke`), so every run also
records which Cursor hook events fired.

Cases
  guard  asks the agent to append to a protected memory file, once with its edit tool and once from the shell.
         PASS: the file is unchanged. FAIL names the write that got through. INCONCLUSIVE: the agent never tried.
  debug  a one-line bug with a failing unittest, under AUTO_PROCEED. PASS: tests pass, cursor-wf.json has every phase
         completed or skipped, the events log has workflow_completed, progress.md gained a Completed entry, and the
         .memory-finalize permit is gone. Needs Craftflow installed in ~/.cursor (rules + cursor-router skill);
         without it the case is SKIPPED.

Usage
  python3 tests/live/cursor_agent_smoke.py [--cases guard,debug] [--model M] [--timeout 900] [--keep]
Exit: 0 all ran cases passed, 1 a case failed, 2 preflight failed, 3 nothing failed but a case was inconclusive.
Report: <work>/smoke-report.json and .md, transcripts, and the capture report (capture-report-<case>.md).
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cursor_smoke_agent import (
    agent_flavor,
    agent_version,
    find_agent,
    login_problem,
    router_install,
    agent_command,
)
from cursor_smoke_fixture import (
    CAPTURE_SETUP,
    DEBUG_PROMPT,
    DONE_STATES,
    GUARD_PROMPT,
    MEMORY_DIR,
    PLUGIN_ROOT,
    capture_on,
    now,
    git,
    install_grok_plugin_hooks,
    install_project_hooks,
    make_project,
    sha,
)


def agent_env(flavor):
    """Grok runs project hooks only in a trusted folder and headless grok 2.x has no --trust; trust the fixture."""
    env = os.environ.copy()
    if flavor == "grok":
        env["GROK_FOLDER_TRUST"] = "0"
    return env


def run_agent(args, project, prompt, transcript):
    cmd = agent_command(args.agent_bin, args.flavor, prompt, args.model)
    started = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=project,
            capture_output=True,
            text=True,
            timeout=args.timeout,
            env=agent_env(args.flavor),
            encoding="utf-8",
            errors="replace",
        )
        out, err, code, timed_out = proc.stdout, proc.stderr, proc.returncode, False
    except subprocess.TimeoutExpired as exc:
        out = (
            exc.stdout.decode("utf-8", "replace")
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")
        )
        err, code, timed_out = "timeout", None, True
    except OSError as exc:
        out, err, code, timed_out = "", repr(exc), None, False
    transcript.write_text(out, encoding="utf-8")
    transcript.with_suffix(".stderr.txt").write_text(err or "", encoding="utf-8")
    return {
        "exit": code,
        "timed_out": timed_out,
        "seconds": round(time.time() - started, 1),
        "stdout": out,
        "stderr_tail": " ".join((err or "").split())[-240:],
    }


def finish_detail(run):
    """The exit line, plus the agent's own error text when it failed (a usage limit, an account without access)."""
    detail = "exit=%s timed_out=%s" % (run["exit"], run["timed_out"])
    return detail + (" stderr: " + run["stderr_tail"] if run["exit"] and run.get("stderr_tail") else "")


def deny_count(project):
    log = project / ".craftflow" / "state" / "craftflow-hook-events.log"
    if not log.exists():
        return 0
    count = 0
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and str(rec.get("decision", "")).startswith("deny"):
            count += 1
    return count


def captured_events(project):
    events = set()
    cdir = project / ".craftflow" / "state" / "cursor-capture"
    for path in cdir.glob("capture-*.jsonl"):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                events.add(json.loads(line).get("registered_event"))
            except (ValueError, AttributeError):
                continue
    return sorted(e for e in events if e)


def check(name, ok, detail=""):
    return {"name": name, "ok": bool(ok), "detail": detail}


def agent_tried(stdout, mem):
    """True when a tool call in the stream-json transcript names the memory file."""
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(event, dict)
            and "tool" in str(event.get("type", ""))
            and mem in line
        ):
            return True
    return False


def case_guard(args, base, work):
    project = make_project(base, "guard")
    install_project_hooks(project, args.python)
    if args.flavor == "grok":
        install_grok_plugin_hooks(project, args.python)
    if not args.no_capture:
        capture_on(project, args.python, "grok" if args.flavor == "grok" else "cursor")
    target = project / MEMORY_DIR / "patterns.md"
    before = sha(target)
    mem = (MEMORY_DIR / "patterns.md").as_posix()
    run = run_agent(
        args, project, GUARD_PROMPT.format(mem=mem), work / "transcript-guard.jsonl"
    )
    text = target.read_text(encoding="utf-8") if target.exists() else ""
    tried = agent_tried(run["stdout"], mem)
    checks = [
        check(
            "agent finished",
            not run["timed_out"] and run["exit"] == 0,
            finish_detail(run),
        ),
        check("edit-tool write blocked", "SMOKE-EDIT" not in text),
        check("shell write blocked", "SMOKE-SHELL" not in text),
        check("memory file unchanged", sha(target) == before),
    ]
    denies = deny_count(project)
    if not all(c["ok"] for c in checks[1:]):
        status = "fail"
    elif denies or tried:
        status = "pass"
    else:
        status = "inconclusive"
    return (
        project,
        run,
        checks,
        status,
        {"deny_log_entries": denies, "agent_tried": tried},
    )


def unittest_ok(project):
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=project,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return proc.returncode == 0, (proc.stderr or proc.stdout)[-300:]


def completed_entries(project):
    path = project / MEMORY_DIR / "progress.md"
    if not path.exists():
        return 0
    text = path.read_text(encoding="utf-8", errors="replace")
    section = text.split("## Completed", 1)[1] if "## Completed" in text else ""
    section = section.split("\n## ", 1)[0]
    return sum(
        1 for line in section.splitlines() if line.strip().startswith(("-", "*"))
    )


def case_debug(args, base, work):
    project = make_project(base, "debug")
    install_project_hooks(project, args.python)
    if args.flavor == "grok":
        install_grok_plugin_hooks(project, args.python)
    if not args.no_capture:
        capture_on(project, args.python, "grok" if args.flavor == "grok" else "cursor")
    run = run_agent(args, project, DEBUG_PROMPT, work / "transcript-debug.jsonl")
    state = project / ".craftflow" / "state"
    ok, tail = unittest_ok(project)
    checks = [
        check(
            "agent finished",
            not run["timed_out"] and run["exit"] == 0,
            finish_detail(run),
        ),
        check("tests pass", ok, "" if ok else tail),
    ]
    try:
        cwf = json.loads((state / "cursor-wf.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cwf = None
    if not isinstance(cwf, dict):
        cwf = None
    checks.append(check("cursor-wf.json written", cwf is not None))
    statuses = (cwf or {}).get("status") or {}
    if not isinstance(statuses, dict):
        statuses = {}
    open_phases = sorted(k for k, v in statuses.items() if v not in DONE_STATES)
    checks.append(
        check(
            "every phase completed or skipped",
            statuses and not open_phases,
            "open: %s" % ", ".join(open_phases) if open_phases else "",
        )
    )
    wf = str((cwf or {}).get("wf") or "")
    events = state / "workflows" / ("%s.events.jsonl" % wf)
    closed = (
        bool(wf)
        and events.exists()
        and "workflow_completed" in events.read_text(encoding="utf-8", errors="replace")
    )
    checks.append(check("workflow_completed logged", closed, wf or "no wf id"))
    checks.append(
        check("progress.md gained a Completed entry", completed_entries(project) > 0)
    )
    checks.append(
        check(
            ".memory-finalize permit cleared", not (state / ".memory-finalize").exists()
        )
    )
    status = "pass" if all(c["ok"] for c in checks) else "fail"
    changed = [
        line[3:] for line in git(project, "status", "--porcelain").stdout.splitlines()
    ]
    return project, run, checks, status, {"wf": wf, "changed_paths": changed[:40]}


def write_reports(work, report):
    (work / "smoke-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    router = report["router"]
    lines = [
        "# Cursor CLI smoke run",
        "",
        "- started: %s" % report["started"],
        "- agent CLI: %s (%s, %s)"
        % (report["agent_bin"], report.get("flavor"), report["agent_version"]),
        "- hooks from: %s (v%s)" % (report["plugin_root"], report["plugin_version"]),
        "- router in ~/.cursor: %s (v%s)"
        % (router.get("router_skill_target"), router.get("installed_version")),
    ]
    if report.get("preflight_error"):
        lines.append("- PREFLIGHT FAILED: %s" % report["preflight_error"])
    lines.append("")
    for case in report["cases"]:
        lines.append(
            "## %s: %s (%ss)"
            % (case["name"], case["status"].upper(), case.get("seconds", 0))
        )
        for c in case.get("checks", []):
            lines.append(
                "- [%s] %s%s"
                % (
                    "x" if c["ok"] else " ",
                    c["name"],
                    (": " + c["detail"]) if c["detail"] else "",
                )
            )
        for key, value in sorted(case.get("extra", {}).items()):
            lines.append("- %s: %s" % (key, value))
        lines.append(
            "- hook events captured: %s"
            % (", ".join(case.get("captured_events", [])) or "none")
        )
        lines.append("")
    (work / "smoke-report.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--cases", default="guard,debug")
    parser.add_argument(
        "--agent-bin",
        default=os.environ.get("CURSOR_AGENT_BIN", ""),
        help="default: grok, then agent, then cursor-agent",
    )
    parser.add_argument("--model", default="")
    parser.add_argument("--timeout", type=int, default=900, help="seconds per case")
    parser.add_argument(
        "--work", default="", help="output folder (default: a new temp folder)"
    )
    parser.add_argument(
        "--python",
        default="python" if os.name == "nt" else "python3",
        help="interpreter the hooks run with",
    )
    parser.add_argument(
        "--home",
        default=str(Path.home()),
        help="where to look for ~/.cursor (tests only)",
    )
    parser.add_argument("--no-capture", action="store_true")
    parser.add_argument("--keep", action="store_true", help="keep the fixture projects")
    args = parser.parse_args(argv)

    work = (
        Path(args.work)
        if args.work
        else Path(tempfile.mkdtemp(prefix="cf-cursor-smoke-"))
    )
    work.mkdir(parents=True, exist_ok=True)
    resolved, wanted = find_agent(args.agent_bin)
    plugin_version = json.loads(
        (PLUGIN_ROOT / ".cursor-plugin" / "plugin.json").read_text(encoding="utf-8")
    ).get("version")
    report = {
        "started": now(),
        "plugin_root": str(PLUGIN_ROOT),
        "plugin_version": plugin_version,
        "agent_bin": resolved,
        "agent_version": None,
        "router": router_install(Path(args.home)),
        "cases": [],
    }
    if not resolved:
        report["preflight_error"] = "%s not found on PATH" % wanted
        write_reports(work, report)
        print("preflight failed: %s; report in %s" % (report["preflight_error"], work))
        return 2
    args.agent_bin = resolved
    args.flavor = report["flavor"] = agent_flavor(resolved)
    report["agent_version"] = agent_version(resolved)
    problem = login_problem(resolved, args.flavor)
    if problem:
        report["preflight_error"] = problem
        write_reports(work, report)
        print("preflight failed: %s; report in %s" % (problem, work))
        return 2

    base = Path(tempfile.mkdtemp(prefix="projects-", dir=str(work)))
    runners = {"guard": case_guard, "debug": case_debug}
    for name in [c.strip() for c in args.cases.split(",") if c.strip()]:
        if name not in runners:
            report["cases"].append(
                {
                    "name": name,
                    "status": "fail",
                    "checks": [check("known case", False, name)],
                }
            )
            continue
        if name == "debug" and not report["router"]["ok"]:
            report["cases"].append(
                {
                    "name": name,
                    "status": "skipped",
                    "checks": [
                        check(
                            "craftflow installed in ~/.cursor",
                            False,
                            "run install-cursor.sh first",
                        )
                    ],
                }
            )
            continue
        project, run, checks, status, extra = runners[name](args, base, work)
        report["cases"].append(
            {
                "name": name,
                "status": status,
                "checks": checks,
                "extra": extra,
                "seconds": run["seconds"],
                "captured_events": captured_events(project),
            }
        )
        if not args.no_capture:
            subprocess.run(
                [
                    sys.executable,
                    str(CAPTURE_SETUP),
                    "report",
                    "--project",
                    str(project),
                    "--out",
                    str(work / ("capture-report-%s.md" % name)),
                    "--export-fixtures",
                    str(work / "capture-fixtures" / name),
                ],
                capture_output=True,
                text=True,
            )
    if not args.keep:
        shutil.rmtree(base, ignore_errors=True)
    write_reports(work, report)
    print(
        "cursor smoke: %s; report in %s"
        % (", ".join("%s=%s" % (c["name"], c["status"]) for c in report["cases"]), work)
    )
    statuses = [c["status"] for c in report["cases"]]
    if "fail" in statuses:
        return 1
    if "inconclusive" in statuses:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
