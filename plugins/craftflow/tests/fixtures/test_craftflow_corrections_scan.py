#!/usr/bin/env python3
"""Tests for the correction miner (learn rules from user corrections, PR A: detector only, nothing is written).

Run from anywhere: python3 tools/craftflow-plugin/plugins/craftflow/tests/fixtures/test_craftflow_corrections_scan.py
"""
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN / "scripts"))
cs = importlib.import_module("craftflow_corrections_scan")
FAILS = []


def check(name, ok, detail=""):
    print(("  PASS: " if ok else "  FAIL: ") + name + ("" if ok else f" -- {detail}"))
    if not ok:
        FAILS.append(name)


def row(kind, text=None, day="2026-12-01", blocks=None):
    content = blocks if blocks is not None else [{"type": "text", "text": text}]
    return {"type": kind, "timestamp": f"{day}T10:00:00Z", "message": {"content": content}}


def session(path, turns):
    path.write_text("\n".join(json.dumps(t) for t in turns), encoding="utf-8")


print("[cue detection]")
for text, want in (("No, use the existing helper instead of a new one", True),
                   ("I said keep the changes small", True),
                   ("From now on always run the linter first", True),
                   ("looks good, thanks for the update", False),
                   ("/compact now please", False), ("no", False)):
    check(f"{text!r} -> {want}", cs.is_correction(text) is want)

print("[spanish, questions, wrapped turns]")
for text, want in (("No hagas commits sin que te lo pida", True), ("ya te dije que uses la rama main", True),
                   ("No aparece el auth para ponerlo", False), ("no puedes abrir chrome tu mismo?", False),
                   ("¿No entiendo, que falta?", False), ("Siempre corre el linter antes de commit", True),
                   ("we always lint after the build finishes", False), ("No, use the existing helper", True)):
    check(f"{text!r} -> {want}", cs.is_correction(text) is want)
wrapped = ('<coordinator-relay><relay><cited id="c1" author="user" name="D" at="t">No, keep the diff small please</cited>'
           '<note>x</note></relay></coordinator-relay>')
check("a cited user message is unwrapped", cs.unwrap(wrapped) == "No, keep the diff small please", cs.unwrap(wrapped))
esc = '&lt;wake&gt;&lt;message trigger="true" from="human" trust="principal"&gt;Stop, wrong file&lt;/message&gt;&lt;/wake&gt;'
check("an escaped human message is unwrapped", cs.unwrap(esc) == "Stop, wrong file", cs.unwrap(esc))
check("harness-only wrappers yield nothing", cs.unwrap("<system-reminder>do things</system-reminder>") == "")
check("plain text is untouched", cs.unwrap("No, plain") == "No, plain")
rej = cs.build([{"source": "reject", "session": s_, "date": "2026-12-01", "file": "", "text": "rejected Bash call",
                "tokens": ["rejected", "bash"]} for s_ in ("a", "b")])
check("a cluster of only rejected tool calls never proposes", rej["clusters"] == [], rej)

print("[transcripts]")
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    for i, day in enumerate(("2026-12-01", "2026-12-02")):
        session(d / f"s{i}.jsonl", [
            row("user", "add a retry to the fetcher"),
            row("assistant", "done", blocks=[{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]),
            row("user", "No, don't add new dependencies for the retry loop, use the stdlib", day),
            row("user", blocks=[{"type": "tool_result", "tool_use_id": "t1",
                                 "content": "The user doesn't want to proceed with this tool use."}]),
            row("user", "thanks that works nicely now"),
        ])
    session(d / "first.jsonl", [row("user", "No, wrong file, edit the other one"), row("assistant", "ok")])
    events = cs.scan_transcripts([d])
    redirects = [e for e in events if e["source"] == "redirect"]
    check("redirects found only after an agent turn", len(redirects) == 2, len(redirects))
    check("rejected tool call is an event named by tool", any(e["text"] == "rejected Bash call" for e in events), events)
    check("polite turn is not a correction", all("thanks" not in e["text"] for e in events))
    report = cs.build(events)
    top = report["clusters"][0]
    check("same redirect in two sessions clusters and is eligible",
          top["occurrences"] == 2 and top["eligible"] and top["why_eligible"] == "repeated", top)
    check("eligible cluster carries a mechanism", top["proposal"]["mechanism"], top["proposal"])

print("[gating]")
one = cs.build([{"source": "redirect", "session": "a", "date": "2026-12-01", "file": "",
                 "text": "rename that helper", "tokens": ["rename", "helper"]}], include_all=True)["clusters"][0]
check("one plain correction waits", not one["eligible"] and one["proposal"]["mechanism"] is None, one)
rule = cs.build([{"source": "redirect", "session": "a", "date": "2026-12-01", "file": "",
                  "text": "always run ruff before commit", "tokens": ["always", "run", "ruff", "commit"]}])["clusters"]
check("a stated rule is eligible at once", len(rule) == 1 and rule[0]["why_eligible"] == "stated as a rule", rule)
sev = cs.build([{"source": "redirect", "session": "a", "date": "2026-12-01", "file": "",
                 "text": "you deleted the prod config", "tokens": ["deleted", "prod", "config"]}])["clusters"]
check("a severe correction is eligible at once", len(sev) == 1 and sev[0]["why_eligible"] == "severe", sev)

print("[redaction]")
red = cs.redact("never print sk-abcdefghijklmnop1234 or token=abc123 ghp_" + "a" * 24 + "  ok")
check("secrets are stripped", "sk-abc" not in red and "abc123" not in red and "ghp_" not in red, red)
check("text is capped", len(cs.redact("x " * 500)) <= cs.TEXT_MAX)

print("[pr comments]")
comments = [
    {"user": {"login": "volkz", "type": "User"}, "body": "Please don't import from core here", "path": "a/x.ts",
     "created_at": "2026-12-03T00:00:00Z", "html_url": "u1"},
    {"user": {"login": "ci[bot]", "type": "Bot"}, "body": "Please don't import from core here"},
    {"user": {"login": "volkz", "type": "User"}, "body": "ok\n\n---\n_Generated by [Claude Code](https://claude.ai/code)_"},
]
ev = cs.scan_pr_comments(comments, pr="o/r#1")
check("only the human, non-footer comment is kept", len(ev) == 1 and ev[0]["file"] == "a/x.ts", ev)

print("[cli]")
with tempfile.TemporaryDirectory() as tmp:
    f = Path(tmp) / "pr7.json"
    f.write_text(json.dumps(comments + [dict(comments[0], created_at="2026-12-04T00:00:00Z")]), encoding="utf-8")
    one_pr = subprocess.run([sys.executable, str(PLUGIN / "scripts" / "craftflow_corrections_scan.py"),
                             "--pr-json", str(f)], capture_output=True, text=True)
    out = json.loads(one_pr.stdout)
    check("cli reports PR comments as one cluster", one_pr.returncode == 0 and out["events"] == 2, one_pr.stderr or out)
    check("same session twice is one occurrence, so it waits", out["clusters"] == [], out["clusters"])

print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
