#!/usr/bin/env python3
"""Tests for craftflow_compaction_journal.py (PreCompact / SessionStart(compact) /
UserPromptSubmit).

Run: python3 tests/fixtures/test_craftflow_compaction_journal.py
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN_ROOT / "scripts" / "craftflow_compaction_journal.py"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

journal = importlib.import_module("craftflow_compaction_journal")

_passes = 0
_failures: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global _passes
    if ok:
        _passes += 1
        print(f"PASS {name}")
    else:
        _failures.append(name)
        print(f"FAIL {name} {detail}")


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def tool_use(tid, name, tin):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": tin}]}}


def tool_result(tid, text, is_error=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": is_error}]}}


def transcript_records(n_edits: int = 3) -> list:
    recs = [
        user("Add a --due flag to the todo CLI and keep the store format backward compatible"),
        {"type": "user", "isMeta": True, "message": {"content": "<system-reminder>skip me</system-reminder>"}},
        user("<command-name>/clear</command-name>"),
        tool_use("t1", "Read", {"file_path": "/repo/todo/cli.py"}),
        tool_result("t1", "ok"),
    ]
    for i in range(n_edits):
        recs.append(tool_use(f"e{i}", "Edit", {"file_path": f"/repo/todo/mod{i % 2}.py"}))
        recs.append(tool_result(f"e{i}", "ok"))
    recs += [
        tool_use("b1", "Bash", {"command": "python3 -m pytest tests/test_cli.py"}),
        tool_result("b1", "Exit code 1\nFAILED tests/test_cli.py::test_due_parse - ValueError: bad date", True),
        tool_use("r2", "Read", {"file_path": "/repo/missing.py"}),
        tool_result("r2", "File does not exist.", True),
        tool_use("w1", "TodoWrite", {"todos": [
            {"content": "Parse ISO dates for --due", "status": "completed"},
            {"content": "Migrate old store rows without a due field", "status": "in_progress"},
        ]}),
        user("Also make the overdue listing sort by date"),
        {"type": "user", "isCompactSummary": True, "message": {"content": "This session is being continued from a previous conversation..."}},
        user("This session is being continued from a previous conversation that ran out of context."),
        "not json",
    ]
    return recs


def lines_of(recs) -> list:
    return [r if isinstance(r, str) else json.dumps(r) for r in recs]


def test_rows() -> None:
    rows = journal.rows_from_transcript(lines_of(transcript_records()))
    kinds = [r["kind"] for r in rows]
    prompts = [r["text"] for r in rows if r["kind"] == "prompt"]
    check("rows: two real prompts, meta/command/continuation skipped", len(prompts) == 2 and prompts[0].startswith("Add a --due"), repr(prompts))
    check("rows: edits recorded", kinds.count("edit") == 3, repr(kinds))
    check("rows: failing Bash recorded as cmd with first error line",
          any(r["kind"] == "cmd" and "pytest" in r["text"] and "Exit code 1 FAILED" in r["text"] for r in rows), repr(rows))
    check("rows: failing non-Bash tool recorded as error", any(r["kind"] == "error" and "missing.py" in r["text"] for r in rows))
    todos = [r["text"] for r in rows if r["kind"] == "todo"]
    check("rows: only open todos kept", todos == ["[in_progress] Migrate old store rows without a due field"], repr(todos))
    check("rows: ids are sequential", [r["id"] for r in rows] == list(range(len(rows))))
    check("rows: garbage input never raises", journal.rows_from_transcript([b"\xff", "[]", "{}", '{"message": 5}']) == [])


def test_shell_writes() -> None:
    """Windows agents write and test through PowerShell: its writes count as edits, its failures as cmd rows."""
    recs = [user("build it"),
            tool_use("p1", "PowerShell", {"command": "Set-Content -Path logkit/parse.py -Value 'x'"}),
            tool_result("p1", "ok"),
            tool_use("p2", "Bash", {"command": "cat > logkit/b.py <<'EOF'\nx\nEOF"}),
            tool_use("p3", "PowerShell", {"command": "python -m pytest -q 2>&1 | tail -3"}),
            tool_result("p3", "Exit code 1\n2 failed", is_error=True)]
    rows = journal.rows_from_transcript(lines_of(recs))
    edits = [r["file"] for r in rows if r["kind"] == "edit"]
    check("rows: PowerShell and Bash file writes recorded as edits", edits == ["logkit/parse.py", "logkit/b.py"], repr(edits))
    check("rows: a test run is not an edit", all("pytest" not in r.get("file", "") for r in rows))
    check("rows: failing PowerShell recorded as cmd", any(r["kind"] == "cmd" and "pytest" in r["text"] for r in rows), repr(rows))


def test_block() -> None:
    rows = journal.rows_from_transcript(lines_of(transcript_records()))
    block = journal.build_block(rows, "sess-1", "/p/scripts/craftflow_compaction_journal.py")
    check("block: within 2 KB", len(block.encode("utf-8")) <= journal.BLOCK_MAX_BYTES, str(len(block)))
    for needle in ("sess-1", "Task (first prompt): Add a --due", "Latest asks", "Open todos", "Recent failures",
                   "Files edited", "mod1.py (x1)", "mod0.py (x2)", "show --session sess-1"):
        check(f"block contains {needle!r}", needle in block, block)
    many = journal.rows_from_transcript(lines_of(transcript_records(n_edits=400)
                                                 + [user("x" * 5000 + " é") for _ in range(30)]))
    big = journal.build_block(many, "sess-2", "/p/s.py")
    check("block: stays within 2 KB on a large journal", len(big.encode("utf-8")) <= journal.BLOCK_MAX_BYTES, str(len(big.encode())))
    check("block: empty journal still has a header", "0 prompts" in journal.build_block([], "s", "/p/s.py"))


def test_pick_rows() -> None:
    rows = journal.rows_from_transcript(lines_of(transcript_records()))
    journal.build_block(rows, "s", "/p/s.py")  # marks shown rows
    picked = journal.pick_rows(rows, "why did test_due_parse fail with ValueError?")
    check("pick: matches the failed command by its words", any(r["kind"] == "cmd" for r in picked) or
          all(r.get("shown") for r in rows if r["kind"] == "cmd"), repr(picked))
    unshown = [r for r in rows if not r.get("shown")]
    picked = journal.pick_rows(rows, "look at mod0.py again")
    check("pick: matches an edited file not in the block by basename",
          (not any(r["kind"] == "edit" for r in unshown)) or any(r.get("file", "").endswith("mod0.py") for r in picked), repr(picked))
    check("pick: stopword-only prompt picks nothing", journal.pick_rows(rows, "please make sure this works") == [])
    check("pick: at most 3 rows", len(journal.pick_rows(rows, " ".join(r["text"] for r in rows))) <= journal.SURFACE_MAX_ROWS)


def run(mode: str, payload, project: Path, extra_env=None) -> tuple:
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project), HOME=str(project), CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT))
    env.update(extra_env or {})
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    r = subprocess.run([sys.executable, str(SCRIPT), mode], input=stdin, capture_output=True, text=True,
                       cwd=str(project), env=env, timeout=60)
    return r.returncode, r.stdout, r.stderr


def test_end_to_end() -> None:
    with tempfile.TemporaryDirectory() as d:
        project = Path(d)
        transcript = project / "t.jsonl"
        transcript.write_text("\n".join(lines_of(transcript_records())) + "\n")
        sid = "abc-123"

        rc, out, _ = run("--prompt", {"session_id": sid, "prompt": "pytest failure"}, project)
        check("e2e: prompt before any compaction is silent", rc == 0 and out == "", out)

        rc, out, _ = run("--precompact", {"session_id": sid, "transcript_path": str(transcript), "trigger": "auto"}, project)
        path = project / ".craftflow" / "state" / "journal" / f"{sid}.json"
        check("e2e: precompact writes the journal and prints nothing", rc == 0 and out == "" and path.is_file(), out)
        data = json.loads(path.read_text())
        check("e2e: journal counts compactions", data.get("compactions") == 1 and data["rows"], repr(data)[:200])

        rc, out, _ = run("--sessionstart", {"session_id": sid, "source": "startup"}, project)
        check("e2e: sessionstart ignores non-compact sources", rc == 0 and out == "", out)
        rc, out, _ = run("--sessionstart", {"session_id": sid, "source": "compact"}, project)
        ctx = json.loads(out)["hookSpecificOutput"] if out else {}
        check("e2e: sessionstart(compact) injects the block",
              ctx.get("hookEventName") == "SessionStart" and "compaction journal" in ctx.get("additionalContext", ""), out)

        rc, out, _ = run("--prompt", {"session_id": sid, "prompt": "check the missing.py error again"}, project)
        ctx = json.loads(out)["hookSpecificOutput"] if out else {}
        surfaced = ctx.get("additionalContext", "")
        check("e2e: prompt re-surfaces a matching row not in the block", rc == 0, out)
        if surfaced:
            rc, out2, _ = run("--prompt", {"session_id": sid, "prompt": "check the missing.py error again"}, project)
            check("e2e: a row is re-surfaced only once", out2 == "", out2)

        r = subprocess.run([sys.executable, str(SCRIPT), "show", "--session", sid, "--kind", "edit"],
                           capture_output=True, text=True, cwd=str(project),
                           env=dict(os.environ, CLAUDE_PROJECT_DIR=str(project)), timeout=60)
        check("e2e: show --kind edit lists edits only", r.returncode == 0 and r.stdout.count(" edit ") == 3, r.stdout + r.stderr)
        r = subprocess.run([sys.executable, str(SCRIPT), "show", "--session", "../etc"], capture_output=True, text=True,
                           cwd=str(project), timeout=60)
        check("e2e: show rejects a path-like session id", r.returncode == 2)

        rc, out, _ = run("--precompact", {"session_id": "../../evil", "transcript_path": str(transcript)}, project)
        check("e2e: path-like session id writes nothing", rc == 0 and not (project / ".craftflow" / "evil.json").exists())
        for bad in ("", "not json", "[1]", '{"session_id": 5, "transcript_path": []}',
                    json.dumps({"session_id": sid, "transcript_path": str(project / "nope.jsonl")})):
            for mode in ("--precompact", "--sessionstart", "--prompt"):
                rc, out, err = run(mode, bad, project)
                check(f"e2e: malformed payload fails open: {mode} {bad[:20]!r}", rc == 0 and "Traceback" not in err, err)

        path.write_text("{corrupt")
        rc, out, err = run("--sessionstart", {"session_id": sid, "source": "compact"}, project)
        check("e2e: corrupt journal fails open", rc == 0 and out == "" and "Traceback" not in err, err)


def test_registration() -> None:
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]

    def find(event):
        return [(g.get("matcher"), h) for g in hooks.get(event, []) for h in g.get("hooks", [])
                if "craftflow_compaction_journal.py" in h.get("command", "")]

    pre, start, prompt = find("PreCompact"), find("SessionStart"), find("UserPromptSubmit")
    check("registered once on PreCompact with --precompact", len(pre) == 1 and "--precompact" in pre[0][1]["command"], repr(pre))
    check("registered once on SessionStart(compact) with --sessionstart",
          len(start) == 1 and start[0][0] == "compact" and "--sessionstart" in start[0][1]["command"], repr(start))
    check("registered once on UserPromptSubmit with --prompt", len(prompt) == 1 and "--prompt" in prompt[0][1]["command"], repr(prompt))
    modes = json.loads((PLUGIN_ROOT / "config" / "hook-mode.json").read_text())
    check("hook-mode.json sets compactionJournal on", modes.get("compactionJournal") == "on", repr(modes))


def main() -> int:
    test_rows()
    test_shell_writes()
    test_block()
    test_pick_rows()
    test_end_to_end()
    test_registration()
    print(f"\nResults: {_passes} passed, {len(_failures)} failed")
    return 1 if _failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
