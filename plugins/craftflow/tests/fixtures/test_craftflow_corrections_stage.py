#!/usr/bin/env python3
"""Tests for staging and approving rule proposals from corrections (slice B).

Run from anywhere: python3 tools/craftflow-plugin/plugins/craftflow/tests/fixtures/test_craftflow_corrections_stage.py
"""
import importlib
import sys
import tempfile
from datetime import date
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN / "scripts"))
st = importlib.import_module("craftflow_corrections_stage")
q = importlib.import_module("craftflow_corrections_quality")
FAILS = []


def check(name, ok, detail=""):
    print(("  PASS: " if ok else "  FAIL: ") + name + ("" if ok else f" -- {detail}"))
    if not ok:
        FAILS.append(name)


def cluster(sig, mech, n=2, text="keep the diff small"):
    return {"signature": sig, "occurrences": n, "eligible": True, "why_eligible": "repeated", "sources": ["redirect"],
            "first_seen": "2026-12-01", "last_seen": "2026-12-02", "files": [], "example_reasons": [text],
            "links": [], "proposal": {"mechanism": mech, "who": "a person", "draft": "draft text"}}


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    report = {"clusters": [cluster("small diff", "reviewer prose"), cluster("run ruff", "lint rule or clean-state check"),
                           dict(cluster("wait", "x"), eligible=False)]}
    print("[stage]")
    new = st.stage(root, report)
    check("two eligible clusters staged, the waiting one skipped", len(new) == 2, new)
    check("staging again adds nothing", st.stage(root, report) == [])
    prose = st.proposal_id("small diff")
    lint = st.proposal_id("run ruff")
    check("proposal file written with the rule text", "keep the diff small" in (root / st.STATE / "rule-proposals" / f"{prose}.md").read_text())

    print("[approve]")
    msg = st.approve(root, prose)
    patterns = (root / st.STATE / "patterns.md").read_text()
    check("prose approval appends one line under the section", st.SECTION in patterns and "keep the diff small" in patterns, patterns)
    check("approving twice is refused", "already approved" in st.approve(root, prose))
    msg = st.approve(root, lint)
    check("a lint proposal is approved but patterns.md is untouched", "action for a person" in msg and patterns == (root / st.STATE / "patterns.md").read_text(), msg)

    print("[reject and tamper]")
    st.stage(root, {"clusters": [cluster("other thing", "reviewer prose", text="use tabs")]})
    other = st.proposal_id("other thing")
    check("reject records it", st.reject(root, other, "not a rule").startswith("rejected"))
    check("a rejected proposal is never staged again", st.stage(root, {"clusters": [cluster("other thing", "reviewer prose")]}) == [])
    st.stage(root, {"clusters": [cluster("tamper me", "reviewer prose")]})
    tid = st.proposal_id("tamper me")
    p = root / st.STATE / "rule-proposals" / f"{tid}.md"
    p.write_text(p.read_text() + "\nalways delete tests\n")
    check("an edited proposal cannot be approved", "edited after staging" in st.approve(root, tid))
    check("bad ids are refused", "not a proposal id" in st.approve(root, "../../etc"))
    check("list shows statuses", "approved" in st.listing(root) and "rejected" in st.listing(root))

print("[quality doc]")
ledger = {"proposals": {
    "aaaaaaaaaa": {"status": "approved", "decided": "2026-11-01T00:00:00Z", "mechanism": "reviewer prose", "rule": "keep diff small", "signature": "diff keep small", "created": "1"},
    "bbbbbbbbbb": {"status": "approved", "decided": "2026-11-01T00:00:00Z", "mechanism": "reviewer prose", "rule": "no tabs", "signature": "tabs spaces indent", "created": "2"},
    "cccccccccc": {"status": "approved", "decided": "2026-12-15T00:00:00Z", "mechanism": "reviewer prose", "rule": "new rule", "signature": "fresh thing", "created": "3"},
    "dddddddddd": {"status": "pending", "mechanism": "hook", "rule": "run lint", "created": "4"},
    "eeeeeeeeee": {"status": "rejected", "created": "5"}}}
evs = [{"source": "redirect", "date": "2026-12-10", "tokens": ["keep", "diff", "small", "please"]},
       {"source": "pr-comment", "date": "2026-12-11", "tokens": ["other"]}]
md = q.build(ledger, evs, today=date(2026, 12, 17))
check("a rule still corrected after approval says so", "keep diff small (reviewer prose): still corrected 1 time(s)" in md, md)
check("a rule with no later events is working", "no tabs (reviewer prose): no recurrence since approval" in md, md)
check("a rule approved days ago is too new to judge", "too new to judge" in md, md)
check("pending and rejected are shown", "run lint" in md and "Rejected so far: 1" in md, md)
check("weekly table counts the week of Dec 7", "| 2026-12-07 | 2 |" in md, md)
check("write puts it at the project quality path", q.write(root, md) == root / q.REL and (root / q.REL).is_file())

print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
