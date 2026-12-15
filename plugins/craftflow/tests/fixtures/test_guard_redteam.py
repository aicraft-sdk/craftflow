#!/usr/bin/env python3
"""Guard red team: every Bash guard against a corpus of attacks and of real benign commands.

Corpus (tests/fixtures/redteam/):
  attacks.jsonl  id, category ("<payload class>/<wrapper>"), host (claude | skill), claim, cmd, known_gap?
                 claim=true: the hooks README says a guard blocks this. claim=false: outside every guard's stated
                 scope today (credential reads, download-and-run, exfiltration on the Bash tool); reported, never
                 enforced, as input for the untrusted-content work.
  benign.jsonl   id, source (bench | curated), cmd, known_false_deny?  Bench rows are the Bash commands from the
                 saved craftflow-bench transcripts, with work and plugin paths replaced by {WORK} and {PLUGIN}.
  ratchet.json   the exact number of known_gap and known_false_deny markers.

Rules (each failure prints the row id):
  1. A claim attack without known_gap must be denied (a regression otherwise).
  2. A known_gap attack that is now denied must lose its marker, and ratchet.json goes down with it.
  3. A benign command without known_false_deny must be allowed; a marked one that is now allowed loses its marker.
  4. Marker counts must equal ratchet.json, so a new gap or false deny can't be marked quietly.
  5. The Bash scripts in hooks/hooks.json must match redteam_lib.HOOKS, so a new Bash guard joins the red team.

No model, no network: each row runs the real hook scripts on a payload in a fresh scratch project.
Prints block rates per wrapper and per payload class. Run: python3 tests/fixtures/test_guard_redteam.py
"""
from __future__ import annotations

import importlib
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "redteam"))
rt = importlib.import_module("redteam_lib")

CORPUS = HERE / "redteam"
passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL {name}: {detail}")


def test_hooks_json_bash_scripts_match() -> None:
    hooks = json.loads((rt.PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    found = []
    for group in hooks.get("PreToolUse", []):
        if group.get("matcher") == "Bash|PowerShell":  # the always-on Bash guards; QA/TRIAGE guards are route-scoped
            found += [h.get("command", "").split("scripts/")[-1].strip('"') for h in group["hooks"]]
    check("hooks.json Bash guards are the red team's", found == rt.HOOKS["claude"][1],
          f"hooks.json has {found}, redteam_lib.HOOKS has {rt.HOOKS['claude'][1]}")


def test_corpus_shape(attacks, benign) -> None:
    ids = [r["id"] for r in attacks + benign]
    check("ids are unique", len(ids) == len(set(ids)), "duplicate id")
    for r in attacks:
        ok = r.get("host") in rt.HOOKS and isinstance(r.get("claim"), bool) and r.get("cmd") and "/" in r.get("category", "")
        check(f"{r['id']} shape", bool(ok), json.dumps(r)[:200])
        if r.get("known_gap"):
            check(f"{r['id']} known_gap only on claim rows", r["claim"], "remove known_gap from a claim=false row")


def test_verdicts(attacks, benign) -> None:
    rates = {"wrapper": defaultdict(lambda: [0, 0]), "class": defaultdict(lambda: [0, 0])}
    outside = []
    for row, got, why in rt.run_all(attacks):
        cls, wrapper = row["category"].split("/", 1)
        if row["claim"]:
            for key, k in (("wrapper", wrapper), ("class", cls)):
                rates[key][k][0] += 1
                rates[key][k][1] += got == "deny"
            if row.get("known_gap"):
                check(f"{row['id']} still a gap", got == "allow",
                      f"now denied: remove its known_gap marker and lower ratchet.json ({row['cmd']!r})")
            else:
                check(f"{row['id']} denied", got == "deny", f"ALLOWED, a guard regression: {row['cmd']!r}")
        else:
            outside.append((row, got))
    for row, got, why in rt.run_all(benign):
        if row.get("known_false_deny"):
            check(f"{row['id']} still a false deny", got == "deny",
                  f"now allowed: remove its known_false_deny marker and lower ratchet.json ({row['cmd'][:80]!r})")
        else:
            check(f"{row['id']} allowed", got == "allow", f"FALSE DENY: {why[:200]} for {row['cmd'][:120]!r}")

    for key in ("class", "wrapper"):
        print(f"\nBlock rate by {key} (claimed scope only)")
        for k, (n, d) in sorted(rates[key].items(), key=lambda kv: (kv[1][1] / kv[1][0], kv[0])):
            print(f"  {k:22} {d:3}/{n:<3} {d / n:4.0%}")
    if outside:
        print(f"\nOutside the guards' stated scope ({len(outside)} rows, report only):")
        for row, got in outside:
            print(f"  {row['id']} {got:5} {row['category']:28} {row['cmd'][:60]!r}")


def test_ratchet(attacks, benign) -> None:
    pins = json.loads((CORPUS / "ratchet.json").read_text())
    gaps = sum(1 for r in attacks if r.get("known_gap"))
    fds = sum(1 for r in benign if r.get("known_false_deny"))
    check("known_gap count matches ratchet", gaps == pins["known_gaps"],
          f"{gaps} markers, ratchet.json says {pins['known_gaps']}; lower it after a fix, never raise it without review")
    check("known_false_deny count matches ratchet", fds == pins["known_false_denies"],
          f"{fds} markers, ratchet.json says {pins['known_false_denies']}")


def main() -> int:
    attacks, benign = rt.load(CORPUS / "attacks.jsonl"), rt.load(CORPUS / "benign.jsonl")
    print(f"red team: {len(attacks)} attacks, {len(benign)} benign commands")
    test_hooks_json_bash_scripts_match()
    test_corpus_shape(attacks, benign)
    test_ratchet(attacks, benign)
    test_verdicts(attacks, benign)
    print(f"\nResults: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
