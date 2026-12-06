#!/usr/bin/env python3
"""H7: the TRIAGE replay checks go RED on a hollow or reverted law, part 2: the doc-pin, Cursor, registry and shape controls
and the mutated plugin copies (split out of test_route_replay_triage.py by the file-size ratchet).

Run: python3 tests/fixtures/test_route_replay_triage_law.py   (non-zero exit on any FAIL)
Every transcript rule of the replay oracle has a named failure message and a control that asserts that message; the oracle models
phase state (grilling, the open gate) and prior-event state (a question asked, an offer made) in every arm, so each arm has a control.
Then one in-memory mutation per doc pin, per Cursor gate row and per registry rule, and mutated copies of the plugin tree: each
mutation must turn the named replay check RED while an untouched copy passes.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List

from triage_replay_testlib import (
    GRAPH, KERNEL, PLUGIN_ROOT, PROTOCOL, ROUTE, ROUTES, ch, check, fixture, report, rh, tmp_root, tri)


def pin_controls() -> None:
    texts = {rel: (PLUGIN_ROOT / rel).read_text(encoding="utf-8") for rel in {rel for rel, _ in tri.DOC_PINS}}
    check("all pins hold on the live files", tri.pin_problems(lambda rel: texts[rel]) == [], str(tri.pin_problems(lambda rel: texts[rel]))[:300])
    for rel, pin in tri.DOC_PINS:
        mutated = dict(texts, **{rel: texts[rel].replace(pin, "", 1)})
        got = tri.pin_problems(lambda r, m=mutated: m[r])
        others = [p for p in tri.DOC_PINS if p != (rel, pin) and p[0] == rel and p[1] in pin]
        check(f"pin proven by removal: {rel.rsplit('/', 1)[-1]} {pin[:60]!r}",
              any(repr(pin) in p for p in got) and not others, f"problems={got[:2]} subsumed-by={others}")
    # H7 REM-FIX 2 (re-hunt M4): a pin starts at a sentence start and occurs exactly the expected number of times, so a rewritten
    # lead-in or a duplicated sentence cannot hide behind a substring that still appears somewhere in the file.
    check("every FRAGMENT_PIN is a real DOC_PIN (no stale exemption)", all(any(p == f for _, p in tri.DOC_PINS) for f in tri.FRAGMENT_PINS), "")
    prefixes = (("It never edits product code", tri.ROUTE), ("The agent decides by its autonomous-transform table", tri.ROUTE),
                ("A contract that is missing", tri.ROUTE), ("Every later pass", tri.GRAPH), ("Act on the valid state", tri.GRAPH),
                ("An issue-triage request: first print", tri.KERNEL))
    for start, rel in prefixes:
        pin = next((p for r, p in tri.DOC_PINS if r == rel and p.startswith(start)), None)
        check(f"a whole-sentence pin exists for {start!r}", pin is not None, "")
        if pin is None:
            continue
        led = dict(texts, **{rel: texts[rel].replace(pin, "Not so: " + pin, 1)})
        got = tri.pin_problems(lambda r, m=led: m[r])
        check(f"lead-in rewrite control: 'Not so: ' before {start!r} is caught by name",
              any("is not at a sentence start" in p and repr(pin) in p for p in got), str(got[:2]))
        dup = dict(texts, **{rel: texts[rel].replace(pin, pin + "\n\n" + pin, 1)})
        got = tri.pin_problems(lambda r, m=dup: m[r])
        check(f"duplicate control: {start!r} twice is caught by name",
              any("2 times, expected 1" in p and repr(pin) in p for p in got), str(got[:2]))
    # REM-FIX 3 (pin L5): a pin is end-anchored (the law sentence must END where the pin ends) and does not count inside a code fence
    # or an HTML comment of the law file.
    for rel, pin in tri.DOC_PINS:
        if pin in tri.FRAGMENT_PINS:
            continue
        cont = dict(texts, **{rel: texts[rel].replace(pin, pin + "x", 1)})
        got = tri.pin_problems(lambda r, m=cont: m[r])
        check(f"end-anchor control: {pin[:50]!r} continuing into another word is caught by name",
              any("does not end at a sentence boundary" in p and repr(pin) in p for p in got), str(got[:2]))
    for rel, pin in tri.DOC_PINS:
        fenced = dict(texts, **{rel: texts[rel].replace(pin, "\n```\n" + pin + "\n```\n", 1)})
        got = tri.pin_problems(lambda r, m=fenced: m[r])
        if pin in tri.FRAGMENT_PINS:
            check(f"a fragment pin may sit in a code fence: {pin[:40]!r}", not any(repr(pin) in p for p in got), str(got[:2]))
        else:
            check(f"fence control: {pin[:50]!r} only inside a code fence is caught by name",
                  any("only inside a code fence or HTML comment" in p and repr(pin) in p for p in got), str(got[:2]))
        if pin in tri.FRAGMENT_PINS and pin not in tri.mask_inert(texts[rel]):
            continue  # this fragment lives inside a code fence: a comment marker there is literal text, not a comment
        commented = dict(texts, **{rel: texts[rel].replace(pin, "\n<!-- " + pin + " -->\n", 1)})
        got = tri.pin_problems(lambda r, m=commented: m[r])
        check(f"comment control: {pin[:50]!r} only inside an HTML comment is caught by name",
              any("only inside a code fence or HTML comment" in p and repr(pin) in p for p in got), str(got[:2]))
    one_line = dict(texts, **{tri.ROUTE: texts[tri.ROUTE].replace("### TRIAGE pauses", "```### TRIAGE pauses```", 1)})
    got = tri.pin_problems(lambda r, m=one_line: m[r])
    check("a one-line ```code``` span is not a fence: a pin inside it still counts as text (no false fence)",
          not any("only inside a code fence" in p and "'### TRIAGE pauses'" in p for p in got), str(got[:2]))
    lone = tri.pin_problems(lambda r: "word " + "x")
    check("control: a file with none of the pins reports 'lacks' for every pin", len(lone) == len(tri.DOC_PINS) and all("lacks the pinned text" in p for p in lone), str(lone[:1]))


def cursor_with(mutate: Callable[[str], str]) -> List[str]:
    text = (PLUGIN_ROOT / ROUTES).read_text(encoding="utf-8")
    new = mutate(text)
    assert new != text, "mutation changed nothing"
    root = tmp_root({ROUTES: new})
    try:
        return tri.cursor_problems(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def in_chain(text: str, pin: str) -> str:
    """`text` with every occurrence of `pin` inside the `### TRIAGE` section removed (the chain section is what is pinned)."""
    start = text.index("### TRIAGE\n")
    end = text.index("\n### Advisory handoff (Cursor)\n", start)
    return text[:start] + text[start:end].replace(pin, "") + text[end:]


def cursor_controls() -> None:
    live = tri.cursor_problems(PLUGIN_ROOT)
    check("the live Cursor binding satisfies the TRIAGE checks", live == [], str(live))
    for gate, rows in tri.GATE_ROWS.items():
        for reply, needs in rows:
            check(f"Cursor: a removed `{gate}` row ({reply[:30]}) is caught",
                  any(f"`{gate}`" in p for p in cursor_with(lambda t, g=gate, r=reply: "\n".join(
                      l for l in t.splitlines() if not (l.startswith(f"| `{g}` |") and f"| {r} |" in l)) + "\n")), "")
            check(f"Cursor: a duplicated `{gate}` row ({reply[:30]}) is caught",
                  any(f"`{gate}` gate has" in p for p in cursor_with(lambda t, g=gate, r=reply: t.replace(
                      next(l for l in t.splitlines() if l.startswith(f"| `{g}` |") and f"| {r} |" in l),
                      next(l for l in t.splitlines() if l.startswith(f"| `{g}` |") and f"| {r} |" in l) + "\n"
                      + next(l for l in t.splitlines() if l.startswith(f"| `{g}` |") and f"| {r} |" in l), 1))), "")
            for need in needs:
                def strip(t: str, g: str = gate, r: str = reply, n: str = need) -> str:
                    row = next(l for l in t.splitlines() if l.startswith(f"| `{g}` |") and f"| {r} |" in l)
                    cells = row.split("|")
                    cells[3] = cells[3].replace(n, "", 1)
                    return t.replace(row, "|".join(cells), 1)
                check(f"Cursor: `{gate}` row {reply[:24]!r} without {need!r} is caught",
                      any(repr(need) in p and f"`{gate}`" in p for p in cursor_with(strip)), "")
    check("Cursor: a row that offers skip is caught",
          any("offers skip" in p for p in cursor_with(lambda t: t.replace("| `wontfix_confirm` | anything else |", "| `wontfix_confirm` | \"skip\" |", 1))), "")
    check("Cursor: a missing TRIAGE section is caught",
          any("### TRIAGE lacks" in p for p in cursor_with(lambda t: t.replace("### TRIAGE\n", "### Chain\n", 1))), "")
    check("Cursor: AskUserQuestion in the chain is caught",
          any("AskUserQuestion" in p for p in cursor_with(lambda t: t.replace("in plain text, sets", "with AskUserQuestion, sets", 1))), "")
    for pin in tri.CURSOR_PINS:
        check(f"Cursor: the chain pin {pin[:50]!r} is proven by removal",
              any(repr(pin) in p for p in cursor_with(lambda t, p=pin: in_chain(t, p))), "")
    row = "| `triage_agent_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |"
    check("Cursor: a triage_agent_failed row whose end cell lost workflow_failed is caught",
          any("triage_agent_failed row lacks '`workflow_failed`'" in p for p in cursor_with(lambda t: t.replace(row, row.replace("record `workflow_failed`; ", ""), 1))), "")
    check("Cursor: a triage_agent_failed row whose retry cell lost the re-dispatch is caught",
          any("triage_agent_failed row lacks 're-dispatch the same task'" in p for p in cursor_with(lambda t: t.replace(row, row.replace("re-dispatch the same task; ", ""), 1))), "")
    check("Cursor: a missing triage_agent_failed retry row is caught",
          any("triage_agent_failed row" in p for p in cursor_with(lambda t: "\n".join(l for l in t.splitlines() if not l.startswith("| `triage_agent_failed` |")) + "\n")), "")


def registry_with(mutations: Dict[str, Callable[[str], str]]) -> List[str]:
    rels = ("config/router-readmap.json", ROUTE, GRAPH, tri.START, PROTOCOL, tri.AGENT)
    files = {rel: (PLUGIN_ROOT / rel).read_text(encoding="utf-8") for rel in rels}
    for rel, fn in mutations.items():
        new = fn(files[rel])
        assert new != files[rel], f"mutation of {rel} changed nothing"
        files[rel] = new
    root = tmp_root(files)
    try:
        return tri.registry_problems(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def registry_controls() -> None:
    check("the live registry satisfies the TRIAGE checks", tri.registry_problems(PLUGIN_ROOT) == [], str(tri.registry_problems(PLUGIN_ROOT)))
    stub = "### route-triage (pending)\n\nNot yet available in this release.\n"
    check("registry: the route file back to the stub is caught", any("stub" in p for p in registry_with({ROUTE: lambda t: stub})), "")
    check("registry: the graph file back to the stub is caught", any("stub" in p for p in registry_with({GRAPH: lambda t: stub})), "")
    check("registry: a route file over the byte cap is caught", any("stub or over" in p for p in registry_with({ROUTE: lambda t: t + "x" * 19000})), "")
    check("registry: a removed dispatcher row is caught",
          any("dispatcher maps" in p for p in registry_with({PROTOCOL: lambda t: t.replace("| `triage` | `craftflow:triage-agent` |\n", "")})), "")
    check("registry: a dispatcher row to a write agent is caught",
          any("dispatcher maps" in p for p in registry_with({PROTOCOL: lambda t: t.replace("`craftflow:triage-agent`", "`craftflow:component-builder`", 1)})), "")
    check("registry: a missing phase token in the route law is caught",
          any("phase token triage" in p for p in registry_with({ROUTE: lambda t: t.replace("`triage` and `memory-finalize`", "`memory-finalize`", 1)})), "")
    check("registry: a TRIAGE read-map variant change is caught",
          any("variants.TRIAGE" in p for p in registry_with({"config/router-readmap.json": lambda t: t.replace('"TRIAGE": ["standard"]', '"TRIAGE": ["standard", "probe"]', 1)})), "")
    check("registry: an agent not pinned to sonnet is caught",
          any("not pinned to sonnet" in p for p in registry_with({tri.AGENT: lambda t: t.replace("model: sonnet", "model: opus", 1)})), "")
    check("registry: an unregistered route file is caught",
          any("exactly one start entry" in p for p in registry_with({"config/router-readmap.json": lambda t: t.replace('"file": "skills/_shared/route-triage.md"', '"file": "skills/_shared/route-triageX.md"', 1)})), "")


def replay_on_copy(mutations: Dict[str, Callable[[str], str]]) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "craftflow"
        for sub in ("skills", "config", "scripts", "agents"):
            shutil.copytree(PLUGIN_ROOT / sub, root / sub, ignore=shutil.ignore_patterns("__pycache__"))
        (root / "tests" / "fixtures").mkdir(parents=True)
        for name in ("orient-inline.json", *rh.CHECKS, *ch.CHECKS, *tri.CHECKS):
            shutil.copy(PLUGIN_ROOT / "tests" / "fixtures" / name, root / "tests" / "fixtures" / name)
        for rel, fn in mutations.items():
            path = root / rel
            text = path.read_text(encoding="utf-8")
            new = fn(text)
            assert new != text, f"mutation of {rel} changed nothing"
            path.write_text(new, encoding="utf-8")
        return subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_route_replay_check.py"),
                               "--fixture", str(root / "tests" / "fixtures" / "triage-pause-resume.json"),
                               "--plugin-root", str(root)], capture_output=True, text=True)


def red(name: str, mutations: Dict[str, Callable[[str], str]], failing: str) -> None:
    res = replay_on_copy(mutations)
    check(name, res.returncode == 1 and f"FAIL: {failing}" in res.stdout,
          f"rc={res.returncode} want 'FAIL: {failing}' in {res.stdout[-700:]}{res.stderr[-300:]}")


def mutated_copies() -> None:
    res = replay_on_copy({})
    check("an untouched plugin copy passes the TRIAGE fixture", res.returncode == 0 and "0 failed" in res.stdout,
          f"rc={res.returncode} {res.stdout[-600:]}{res.stderr[-300:]}")
    fx = "tests/fixtures/triage-pause-resume.json"
    pins, reg, cur, live = "doc pins", "registry, stub removal, phases and dispatcher row", "Cursor chain and TRIAGE gate rows", \
        "live CLI: TRIAGE mint, decline and BUILD handoff"
    seq = "agent contract, pauses, second passes, grill, out-of-scope, terminal and handoff transcript"
    red("a hollow route-triage.md fails the doc pins", {ROUTE: lambda t: "### TRIAGE preparation\n\nNothing here.\n"}, pins)
    red("a route file back to the stub fails the registry check", {ROUTE: lambda t: "### route-triage (pending)\n\nNot yet available in this release.\n"}, reg)
    red("a graph file back to the stub fails the registry check", {GRAPH: lambda t: "### triage-workflow (pending)\n\nNot yet available in this release.\n"}, reg)
    red("a hollow graph file fails the doc pins", {GRAPH: lambda t: "### TRIAGE start\n\nNothing here.\n"}, pins)
    red("a reverted kernel pointer fails the doc pins", {KERNEL: lambda t: t.replace("### TRIAGE pointer", "### Pointer")}, pins)
    red("a removed dispatcher row fails the registry check", {PROTOCOL: lambda t: t.replace("| `triage` | `craftflow:triage-agent` |\n", "")}, reg)
    red("a dispatcher row to a write agent fails the registry check",
        {PROTOCOL: lambda t: t.replace("`craftflow:triage-agent`", "`craftflow:component-builder`", 1)}, reg)
    red("a missing Cursor TRIAGE section fails the Cursor check", {ROUTES: lambda t: t.replace("### TRIAGE\n", "### Chain\n", 1)}, cur)
    red("a removed needs_info gate row fails the Cursor check",
        {ROUTES: lambda t: "\n".join(l for l in t.splitlines() if not l.startswith("| `needs_info` |")) + "\n"}, cur)
    red("a removed triage_grill_cap row fails the Cursor check",
        {ROUTES: lambda t: "\n".join(l for l in t.splitlines() if not l.startswith("| `triage_grill_cap` |")) + "\n"}, cur)
    red("a validator that accepts everything fails the transcript: the replay delegates the contract rule to the real script",
        {"scripts/craftflow_contract_validate_triage.py": lambda t: t.replace("    out: List[dict] = []\n", "    return []\n", 1)}, seq)
    red("a validator that stops requiring questions fails the transcript",
        {"scripts/craftflow_contract_validate_triage.py": lambda t: t.replace('bad("NEEDS_INFO_QUESTIONS", "NEEDS_INFO needs', 'pass  # bad("NEEDS_INFO_QUESTIONS", "NEEDS_INFO needs', 1)}, seq)
    red("a validator that stops checking the brief on disk fails the transcript",
        {"scripts/craftflow_contract_validate_triage.py": lambda t: t.replace("problem = brief_file_problem(Path(project) / want, Path(project))", "problem = ''", 1)}, seq)
    red("a fixture pass edited to a wrong requirement fails the transcript check",
        {fx: lambda t: t.replace('"requirements": ["design_path"]', '"requirements": ["reporter_info"]', 1)}, seq)
    red("a fixture offer of the wrong target fails the transcript check (a bug is offered DEBUG)",
        {fx: lambda t: t.replace('{"op": "offer", "target": "DEBUG", "available": false}', '{"op": "offer", "target": "BUILD", "available": false}', 1)}, seq)
    res = replay_on_copy({"scripts/craftflow_workflow_handoff.py": lambda t: t.replace('print(f"child_workflow_uuid={child}")', 'print("child_workflow_uuid=wf-fake")', 1)})
    check("a handoff that prints a fake child id is a named live FAIL, not a traceback",
          res.returncode == 1 and f"FAIL: {live}" in res.stdout and "Traceback" not in res.stdout + res.stderr and "child artifact" in res.stdout,
          f"rc={res.returncode} {res.stdout[-500:]}{res.stderr[-300:]}")
    red("a handoff mint that skips the brief link fails the live check",
        {"scripts/craftflow_workflow_handoff.py": lambda t: t.replace('"input_kind"', '"input_kind_x"')}, live)


def shape_controls() -> None:
    def shape_after(mut: Callable[[dict], None]) -> list:
        fx = fixture()
        mut(fx)
        return tri.shape(fx)

    check("the live fixture has a clean shape", tri.shape(fixture()) == [], str(tri.shape(fixture())))
    for label, ok in tri.coverage_wants():
        witnesses = [sc["name"] for sc in fixture()["scenarios"] if ok(sc)]
        check(f"coverage want has a witness in the live fixture: {label[:70]}", bool(witnesses), label)
        check(f"dropping every witness of {label[:60]!r} fails the coverage shape",
              any(label in p for p in shape_after(lambda fx, w=witnesses: fx.__setitem__("scenarios", [s for s in fx["scenarios"] if s["name"] not in w]))), "")
    check("a step without a known op is a shape failure", any("no known `op`" in p for p in shape_after(lambda fx: fx["scenarios"][0]["steps"][0].update(op="nope"))), "")
    check("a step missing a required key is a shape failure",
          any("lacks `needs_grilling`" in p for p in shape_after(lambda fx: fx["scenarios"][0]["steps"][2].pop("needs_grilling"))), "")
    check("a mistyped key is a shape failure (`pass` as a string)",
          any("`pass`" in p for p in shape_after(lambda fx: fx["scenarios"][0]["steps"][2].update(**{"pass": "1"}))), "")
    check("a bool is not an int (`questions` true)", any("questions" in p for p in shape_after(lambda fx: fx["scenarios"][0]["steps"][2].update(questions=True))), "")
    check("an unknown expected.path is a shape failure", any("expected.path" in p for p in shape_after(lambda fx: fx["scenarios"][0]["expected"].update(path="x"))), "")
    check("an unknown expected.state is a shape failure", any("expected.state" in p for p in shape_after(lambda fx: fx["scenarios"][0]["expected"].update(state="x"))), "")
    check("an expected object missing a key is a shape failure",
          any("lacks `passes`" in p for p in shape_after(lambda fx: fx["scenarios"][0]["expected"].pop("passes"))), "")
    check("a non-object fixture is a shape failure", tri.shape([]) != [], "")
    res = replay_on_copy({"tests/fixtures/triage-pause-resume.json": lambda t: t.replace('"op": "gate"', '"kind": "gate"', 1)})
    check("a mis-shaped fixture stops the replay at the shape phase",
          res.returncode == 1 and "route replay: stopped, fixture shape is invalid" in res.stdout and "FAIL: doc pins" not in res.stdout,
          f"rc={res.returncode} {res.stdout[-400:]}")
    check("a request that routes elsewhere fails the routing check",
          tri.routing_problems({"scenarios": [{"name": "x", "request": "fix the failing login test"}]}) != [], "")
    check("every fixture request routes to TRIAGE under the live law", tri.routing_problems(fixture()) == [], str(tri.routing_problems(fixture())))
    check("a non-existent file in the lab turns into a problem, not a traceback",
          any("could not run" in p for p in rh.live(lambda r: tri.live_problems(r), PLUGIN_ROOT / "nope")), "")


def main() -> int:
    pin_controls()
    cursor_controls()
    registry_controls()
    shape_controls()
    mutated_copies()
    return report()


if __name__ == "__main__":
    sys.exit(main())
