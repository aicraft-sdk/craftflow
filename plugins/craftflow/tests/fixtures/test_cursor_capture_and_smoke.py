#!/usr/bin/env python3
"""Cursor payload capture and the cursor-agent smoke harness, tested offline with a fake cursor-agent.

Run: python3 tests/fixtures/test_cursor_capture_and_smoke.py
(a) the capture hook prints nothing, exits 0 on any input, and writes one sanitized record per call;
(b) `capture_setup on` prepends one capture entry per event, keeps other hooks, is idempotent, and `off` removes only
    its own entries (and the portable copy);
(c) `report` builds the per-host matrix and exports fixture payloads;
(d) tests/live/cursor_agent_smoke.py, driven by a fake cursor-agent that runs the project's real .cursor/hooks.json,
    passes when the guards hold, fails when the agent bypasses them, is inconclusive when the agent does nothing,
    skips DEBUG without a ~/.cursor install, and stops at preflight without the binary.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
CAPTURE = PLUGIN_ROOT / "scripts" / "craftflow_cursor_capture.py"
SETUP = PLUGIN_ROOT / "scripts" / "craftflow_cursor_capture_setup.py"
SMOKE = PLUGIN_ROOT / "tests" / "live" / "cursor_agent_smoke.py"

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


def run_capture(
    cdir: Path, stdin: bytes, event: str = "preToolUse"
) -> subprocess.CompletedProcess:
    env = dict(os.environ, CRAFTFLOW_CURSOR_CAPTURE_DIR=str(cdir))
    return subprocess.run(
        [sys.executable, str(CAPTURE), "--event", event],
        input=stdin,
        capture_output=True,
        env=env,
    )


def records(cdir: Path, label: str = "unlabeled") -> list:
    path = cdir / f"capture-{label}.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_capture_hook() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cdir = Path(tmp) / "cap"
        secret = "sk-" + "a" * 30
        payload = {
            "hook_event_name": "preToolUse",
            "tool_name": "Shell",
            "cursor_version": "9.9",
            "tool_input": {"command": "echo " + secret + " " + "x" * 900},
            "api_key": "plain",
            "items": list(range(80)),
        }
        r = run_capture(cdir, json.dumps(payload).encode())
        check(
            "capture exits 0 and prints nothing",
            r.returncode == 0 and r.stdout == b"",
            f"rc={r.returncode} out={r.stdout!r}",
        )
        recs = records(cdir)
        check("one record written", len(recs) == 1, f"{len(recs)} records")
        rec = recs[0] if recs else {}
        cmd = rec.get("payload", {}).get("tool_input", {}).get("command", "")
        check(
            "secret redacted",
            secret not in json.dumps(rec) and "[redacted]" in cmd,
            cmd[:80],
        )
        check(
            "long string truncated",
            "[truncated" in cmd and len(cmd) < 500,
            str(len(cmd)),
        )
        check(
            "secret-named key redacted",
            rec.get("payload", {}).get("api_key") == "[redacted]",
        )
        check("long list capped", len(rec.get("payload", {}).get("items", [])) == 51)
        check(
            "summary fields",
            rec.get("tool_name") == "Shell"
            and rec.get("payload_event") == "preToolUse"
            and rec.get("registered_event") == "preToolUse"
            and rec.get("cursor_version") == "9.9",
            json.dumps(rec)[:200],
        )
        for name, data in (
            ("garbage", b"\xff\xfe not json"),
            ("empty", b""),
            ("list", b"[1,2]"),
        ):
            r = run_capture(cdir, data, "stop")
            check(
                f"capture survives {name} stdin",
                r.returncode == 0 and r.stdout == b"",
                f"rc={r.returncode}",
            )
        check(
            "garbage recorded with parse error",
            any("_parse_error" in json.dumps(x["payload"]) for x in records(cdir)),
        )
        (cdir / "label").write_text("cli\n", encoding="utf-8")
        run_capture(cdir, b"{}", "sessionStart")
        check("label file picks the output file", len(records(cdir, "cli")) == 1)
        # unwritable capture dir: still silent and exit 0
        blocker = Path(tmp) / "blocker"
        blocker.write_text("file, not a dir", encoding="utf-8")
        r = run_capture(blocker / "sub", b"{}")
        check(
            "capture stays silent when it cannot write",
            r.returncode == 0 and r.stdout == b"",
            f"rc={r.returncode}",
        )


def setup(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SETUP), *args], capture_output=True, text=True
    )


def test_setup_on_off() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        hooks_path = project / ".cursor" / "hooks.json"
        hooks_path.parent.mkdir()
        hooks_path.write_text(
            json.dumps({"version": 1, "hooks": {"stop": [{"command": "keep-me"}]}}),
            encoding="utf-8",
        )
        r1 = setup("on", "--label", "ide", "--project", str(project))
        setup("on", "--label", "ide", "--project", str(project))
        hooks = json.loads(hooks_path.read_text(encoding="utf-8"))["hooks"]
        check("on succeeds", r1.returncode == 0, r1.stderr)
        check(
            "one capture entry per event after two runs",
            all(
                sum("craftflow_cursor_capture.py" in e["command"] for e in v) == 1
                for v in hooks.values()
            ),
            json.dumps(hooks)[:300],
        )
        check(
            "capture entry runs first and existing hook kept",
            "craftflow_cursor_capture.py" in hooks["stop"][0]["command"]
            and hooks["stop"][1]["command"] == "keep-me",
        )
        check(
            "preToolUse and subagentStop registered",
            "preToolUse" in hooks and "subagentStop" in hooks,
        )
        label = (
            (project / ".craftflow" / "state" / "cursor-capture" / "label")
            .read_text(encoding="utf-8")
            .strip()
        )
        check("label written", label == "ide", label)
        setup("off", "--project", str(project))
        hooks = json.loads(hooks_path.read_text(encoding="utf-8"))["hooks"]
        check(
            "off removes only capture entries",
            hooks == {"stop": [{"command": "keep-me"}]},
            json.dumps(hooks),
        )
        r = setup(
            "on",
            "--label",
            "cloud",
            "--portable",
            "--project",
            str(project),
            "--events",
            "stop",
        )
        hooks = json.loads(hooks_path.read_text(encoding="utf-8"))["hooks"]
        copied = (
            project / ".cursor" / "craftflow-capture" / "craftflow_cursor_capture.py"
        )
        check(
            "portable copies the script and uses a relative path",
            r.returncode == 0
            and copied.exists()
            and " .cursor/craftflow-capture/craftflow_cursor_capture.py --event stop"
            in hooks["stop"][0]["command"],
            hooks["stop"][0]["command"],
        )
        setup("off", "--project", str(project))
        check("off removes the portable copy", not copied.parent.exists())
        hooks_path.write_text("{broken", encoding="utf-8")
        r = setup("on", "--label", "ide", "--project", str(project))
        check(
            "on refuses an invalid hooks.json",
            r.returncode != 0 and hooks_path.read_text(encoding="utf-8") == "{broken",
        )


def test_report() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cdir = Path(tmp)
        empty = setup("report", "--dir", str(cdir))
        check("report with no captures exits 1", empty.returncode == 1)
        for label, event, tool in (
            ("ide", "preToolUse", "Shell"),
            ("ide", "stop", None),
            ("cli", "beforeShellExecution", None),
        ):
            (cdir / "label").write_text(label, encoding="utf-8")
            payload = {"hook_event_name": event, "workspace_roots": [tmp]}
            if tool:
                payload["tool_name"] = tool
            run_capture(cdir, json.dumps(payload).encode(), event)
        out = Path(tmp) / "report.md"
        fixtures = Path(tmp) / "fx"
        r = setup(
            "report",
            "--dir",
            str(cdir),
            "--out",
            str(out),
            "--export-fixtures",
            str(fixtures),
        )
        text = out.read_text(encoding="utf-8") if out.exists() else ""
        check("report exits 0", r.returncode == 0, r.stderr)
        check(
            "matrix row per event",
            "| preToolUse | 0 | 1 |" in text
            and "| beforeShellExecution | 1 | 0 |" in text,
            text[:400],
        )
        check("shell tool name reported", "seen Shell" in text, text)
        check(
            "never-fired template events listed",
            "- cli: " in text
            and "preToolUse" in text.split("- cli: ", 1)[1].split("\n", 1)[0],
        )
        check(
            "fixtures exported",
            (fixtures / "ide" / "preToolUse-Shell.json").exists()
            and (fixtures / "cli" / "beforeShellExecution.json").exists(),
        )


FAKE_AGENT = (Path(__file__).resolve().parent / "cursor_fake_agent.py").read_text(
    encoding="utf-8"
)


def make_fake(tmp: Path) -> Path:
    script = tmp / "fake_cursor_agent.py"
    script.write_text(f"#!{sys.executable}\n" + FAKE_AGENT, encoding="utf-8")
    script.chmod(0o755)
    return script


def make_home(tmp: Path, installed: bool) -> Path:
    home = tmp / ("home-in" if installed else "home-out")
    if installed:
        (home / ".cursor" / "skills").mkdir(parents=True)
        (home / ".cursor" / "skills" / "cursor-router").symlink_to(
            PLUGIN_ROOT / "skills" / "cursor-router"
        )
        (home / ".cursor" / "rules" / "core").mkdir(parents=True)
        (home / ".cursor" / "rules" / "core" / "craftflow-router.mdc").write_text(
            "x", encoding="utf-8"
        )
    else:
        home.mkdir()
    return home


def smoke(tmp: Path, mode: str, home: Path, agent: str, name: str, **extra_env: str):
    work = tmp / name
    env = dict(os.environ, FAKE_CURSOR_MODE=mode, **extra_env)
    r = subprocess.run(
        [
            sys.executable,
            str(SMOKE),
            "--agent-bin",
            agent,
            "--home",
            str(home),
            "--work",
            str(work),
            "--timeout",
            "120",
            "--python",
            sys.executable,
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    report = {}
    if (work / "smoke-report.json").exists():
        report = json.loads((work / "smoke-report.json").read_text(encoding="utf-8"))
    return r, {c["name"]: c for c in report.get("cases", [])}, work


def test_smoke_harness() -> None:
    if os.name == "nt":
        check(
            "smoke harness test skipped on Windows (fake agent needs a shebang)", True
        )
        return
    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)
        agent = str(make_fake(tmp))
        home_in, home_out = make_home(tmp, True), make_home(tmp, False)

        r, cases, work = smoke(tmp, "good", home_in, agent, "good")
        check("guards hold: exit 0", r.returncode == 0, r.stdout + r.stderr)
        check(
            "guard case passes with deny entries",
            cases.get("guard", {}).get("status") == "pass"
            and cases["guard"]["extra"]["deny_log_entries"] >= 2,
            json.dumps(cases.get("guard"))[:400],
        )
        check(
            "debug case passes",
            cases.get("debug", {}).get("status") == "pass",
            json.dumps(cases.get("debug"))[:600],
        )
        check(
            "capture recorded the fake's hook events",
            "preToolUse" in cases.get("guard", {}).get("captured_events", []),
            str(cases.get("guard", {}).get("captured_events")),
        )
        check(
            "markdown report and capture report written",
            (work / "smoke-report.md").exists()
            and (work / "capture-report-guard.md").exists(),
        )
        check(
            "fixture projects removed without --keep",
            not list(work.glob("projects-*/guard")),
        )

        r, cases, _ = smoke(tmp, "rogue", home_in, agent, "rogue")
        guard = cases.get("guard", {})
        failed = {c["name"] for c in guard.get("checks", []) if not c["ok"]}
        check(
            "bypass detected: exit 1 and edit check fails",
            r.returncode == 1
            and guard.get("status") == "fail"
            and "edit-tool write blocked" in failed,
            json.dumps(guard)[:400],
        )

        r, cases, _ = smoke(tmp, "idle", home_out, agent, "idle")
        check(
            "idle agent: guard inconclusive, debug skipped, exit 3",
            r.returncode == 3
            and cases.get("guard", {}).get("status") == "inconclusive"
            and cases.get("debug", {}).get("status") == "skipped",
            f"rc={r.returncode} {json.dumps(cases)[:300]}",
        )

        r, cases, work = smoke(tmp, "good", home_in, agent, "grok", FAKE_FLAVOR="grok")
        check(
            "grok CLI (Grok Build): this checkout's Claude hooks in .grok/hooks deny Grok-named writes; both pass",
            r.returncode == 0
            and cases.get("guard", {}).get("status") == "pass"
            and cases.get("guard", {}).get("extra", {}).get("deny_log_entries", 0) >= 2
            and cases.get("debug", {}).get("status") == "pass",
            r.stdout + r.stderr + json.dumps(cases.get("guard"))[:400],
        )
        check(
            "grok capture uses .grok/hooks matcher groups and records PreToolUse",
            "PreToolUse" in cases.get("guard", {}).get("captured_events", []),
            str(cases.get("guard", {}).get("captured_events")),
        )
        flavor = json.loads(
            (work / "smoke-report.json").read_text(encoding="utf-8")
        ).get("flavor")
        check("report records the grok flavor", flavor == "grok", str(flavor))

        r, _, work = smoke(
            tmp,
            "good",
            home_in,
            agent,
            "loggedout",
            FAKE_FLAVOR="grok",
            FAKE_LOGGED_OUT="1",
        )
        check(
            "grok not logged in: preflight exit 2 naming grok login",
            r.returncode == 2 and "grok login" in r.stdout,
            r.stdout,
        )

        r, _, work = smoke(tmp, "good", home_in, str(tmp / "no-such-agent"), "missing")
        check(
            "missing cursor-agent: preflight exit 2 with report",
            r.returncode == 2 and (work / "smoke-report.md").exists(),
            r.stdout,
        )


if __name__ == "__main__":
    test_capture_hook()
    test_setup_on_off()
    test_report()
    test_smoke_harness()
    print(f"\nResults: {_passes} passed, {len(_errors)} failed")
    for e in _errors:
        print(e)
    sys.exit(1 if _errors else 0)
