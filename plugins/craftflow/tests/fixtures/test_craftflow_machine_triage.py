#!/usr/bin/env python3
"""T3 tests for the TRIAGE workflow machine (config/machines/triage.json, H7) and its Stage B shadow wiring.

The machine models skills/_shared/route-triage.md: one agent state for every phase:triage pass, the five triage gates,
and the one-grill cap as a `const:1` counter. The shadow maps a TRIAGED result with NEXT_ACTION grill to GRILL and
judges TRIAGE workflows instead of logging them as an unmodeled route.

Run: python3 tests/fixtures/test_craftflow_machine_triage.py
"""
from __future__ import annotations

import copy
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

PLUGIN = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN / "scripts"
sys.path.insert(0, str(SCRIPTS))

m = importlib.import_module("craftflow_machine")
shadow = importlib.import_module("craftflow_machine_shadow")

POLICY = json.loads((PLUGIN / "config" / "policy.json").read_text(encoding="utf-8"))
MACHINE = json.loads((PLUGIN / "config" / "machines" / "triage.json").read_text(encoding="utf-8"))
MACHINES = m.load_all()
GATES = ("needs_info", "wontfix_confirm", "needs_grilling", "triage_grill_cap", "triage_agent_failed")
LAW = (PLUGIN / "skills" / "_shared" / "route-triage.md").read_text(encoding="utf-8")
CURSOR = (PLUGIN / "skills" / "cursor-router" / "references" / "routes.md").read_text(encoding="utf-8")
_passes = 0
_errors: List[str] = []


def check(name: str, cond: bool, reason: Any = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {reason}")
        print(f"  FAIL: {name}: {reason}")


def walk(events: str, machine: Dict[str, Any] = MACHINE) -> List[str]:
    return [step["state"] for step in m.simulate(machine, events.split(","), POLICY)]


def triage_reply(status: str, next_action: str) -> str:
    return f"verdict:\n  STATUS: {status}\n  STATE: ready-for-human\n  NEEDS_GRILLING: {str(next_action == 'grill').lower()}\n" \
           f"  NEXT_ACTION: {next_action}\nrationale:\n  SUMMARY: x\n"


def run(results: List[Tuple[str, str]], machines: Dict[str, dict] = MACHINES) -> List[dict]:
    state: dict = {}
    rows = []
    for agent, verdict in results:
        row, state = shadow.observe(machines, POLICY, state, "TRIAGE", None, agent, verdict)
        rows.append(row)
    return rows


def machine_checks() -> None:
    print("[machine: shape and validation]")
    check("triage.json validates", m.validate(MACHINE, POLICY) == [], m.validate(MACHINE, POLICY))
    check("craftflow_machine.py validate passes for every machine",
          subprocess.run([sys.executable, str(SCRIPTS / "craftflow_machine.py"), "validate"], capture_output=True).returncode == 0)
    check("the machine is the TRIAGE route's", MACHINE["route"] == "TRIAGE" and MACHINE["initial"] == "triage")
    gates = sorted(s["gate"] for s in MACHINE["states"].values() if s.get("type") == "gate")
    check("the machine has exactly the five triage gates", gates == sorted(GATES), gates)
    for gate in GATES:
        check(f"gate {gate} is known to the engine", gate in m.KNOWN_GATES)
        check(f"gate {gate} is named by the shared route law or the Cursor routes", gate in LAW or gate in CURSOR)
    phases = sorted(p for s in MACHINE["states"].values() for p in s.get("phases", []))
    check("the only phase tokens are triage and memory-finalize", phases == ["memory-finalize", "triage"], phases)
    check("every pass is one triage-agent state",
          [n for n, s in MACHINE["states"].items() if s.get("agent")] == ["triage"]
          and MACHINE["states"]["triage"]["agent"] == "triage-agent")
    check("the grill cap is const:1 on the triage_grill_cap gate",
          MACHINE["counters"] == {"grill": {"cap": "const:1", "on_cap": "triage-grill-cap"}}, MACHINE["counters"])

    print("[engine: const:<n> caps]")
    for bad in ("const:0", "const:x", "const:", "const:-1", "fixed:1"):
        mut = copy.deepcopy(MACHINE)
        mut["counters"]["grill"]["cap"] = bad
        errs = m.validate(mut, POLICY)
        check(f"control: cap {bad!r} is a validation error", any("counter grill" in e for e in errs), errs)
    mut = copy.deepcopy(MACHINE)
    mut["counters"]["grill"]["cap"] = "const:2"
    check("control: const:2 lets a second grill through (the cap bites)",
          m.validate(mut, POLICY) == [] and walk("GRILL,DESIGN_SAVED,GRILL", mut)[-1] == "grill")
    mut = copy.deepcopy(MACHINE)
    mut["states"]["triage"]["on"]["TRIAGED"] = "done"
    check("control: an exit to done that skips memory-finalize is a validation error",
          any("without memory-finalize" in e for e in m.validate(mut, POLICY)))

    print("[machine: the five outcomes and the caps]")
    check("TRIAGED (ready-for-agent or ready-for-human) finalizes memory", walk("TRIAGED,DONE") == ["memory-finalize", "done"])
    check("NEEDS_INFO pauses, a reply runs another pass", walk("NEEDS_INFO,USER_REPLY,TRIAGED")
          == ["needs-info", "triage", "memory-finalize"])
    check("NEEDS_INFO then end is terminal", walk("NEEDS_INFO,END")[-1] == "memory-finalize")
    check("WONTFIX asks yes/no and re-asks on anything else", walk("WONTFIX,OTHER,OTHER,YES")
          == ["wontfix-confirm", "wontfix-confirm", "wontfix-confirm", "memory-finalize"])
    check("WONTFIX answered no is terminal", walk("WONTFIX,NO")[-1] == "memory-finalize")
    check("the first GRILL opens the grill gate, a saved design runs the second pass",
          walk("GRILL,DESIGN_SAVED,TRIAGED") == ["grill", "triage", "memory-finalize"])
    check("a grill with no design file is terminal", walk("GRILL,NO_DESIGN")[-1] == "memory-finalize")
    check("a second GRILL goes to triage_grill_cap, no third grill",
          walk("GRILL,DESIGN_SAVED,GRILL") == ["grill", "triage", "triage-grill-cap"])
    check("triage_grill_cap: a reply runs the final pass, end ends",
          walk("GRILL,DESIGN_SAVED,GRILL,USER_REPLY,TRIAGED")[-1] == "memory-finalize"
          and walk("GRILL,DESIGN_SAVED,GRILL,END")[-1] == "memory-finalize")
    check("a failed pass asks retry or end", walk("FAILED,RETRY,TRIAGED") == ["triage-failed", "triage", "memory-finalize"]
          and walk("FAILED,END")[-1] == "memory-finalize")
    try:
        walk("TRIAGED,TRIAGED")
        ok = False
    except m.MachineError:
        ok = True
    check("control: an event the state does not handle raises", ok)


def shadow_checks() -> None:
    print("[shadow: verdicts and judging]")
    check("TRIAGE maps to the triage machine", shadow.machine_for("TRIAGE", None) == "triage")
    check("a grill result is the grill verdict", shadow.verdict_of(triage_reply("TRIAGED", "grill")) == shadow.GRILL_VERDICT)
    check("a presented result stays TRIAGED", shadow.verdict_of(triage_reply("TRIAGED", "present")) == "TRIAGED")
    check("NEEDS_INFO with pause stays NEEDS_INFO", shadow.verdict_of(triage_reply("NEEDS_INFO", "pause")) == "NEEDS_INFO")
    check("control: NEXT_ACTION grill on another status is not the grill verdict",
          shadow.verdict_of(triage_reply("WONTFIX", "grill")) == "WONTFIX")
    rows = run([("craftflow:triage-agent", shadow.GRILL_VERDICT), ("triage-agent", shadow.GRILL_VERDICT),
                ("triage-agent", "TRIAGED")])
    check("grill, second grill, final pass: judged and agreeing",
          [r["agree"] for r in rows] == [None, True, True]
          and [r["next"] for r in rows] == ["grill", "triage-grill-cap", "memory-finalize"]
          and all(r["note"] is None for r in rows) and rows[0]["machine"] == "triage", rows)
    rows = run([("triage-agent", "NEEDS_INFO"), ("triage-agent", "WONTFIX")])
    check("a pass after needs_info is expected", rows[1]["agree"] is True and rows[1]["next"] == "wontfix-confirm", rows)
    rows = run([("triage-agent", "TRIAGED"), ("code-reviewer", "APPROVE")])
    check("an agent the triage machine never names stays unmodeled", rows[1]["note"] == "unmodeled agent 'code-reviewer'", rows)
    rows = run([("triage-agent", "PASS")])
    check("a verdict the triage state does not handle stays unmodeled", rows[0]["note"].startswith("unmodeled verdict"), rows)
    bare = {k: v for k, v in MACHINES.items() if k != "triage"}
    check("control: without the machine a TRIAGE row is an unmodeled route",
          run([("triage-agent", "TRIAGED")], bare)[0]["note"] == "unmodeled route 'TRIAGE'")

    print("[shadow: rejudge of TRIAGE rows logged before the machine]")
    log = Path(tempfile.mkdtemp()) / "hook.log"
    old = [{"ts": f"2026-12-06T10:0{i}:00+00:00", "event": "machine_shadow", "workflow": "wf-triage", "machine": None,
            "agree": None, "note": "unmodeled route 'TRIAGE'", "agent": "triage-agent", "verdict": v}
           for i, v in enumerate(["NEEDS_INFO", "TRIAGED"])]
    log.write_text("".join(json.dumps(r) + "\n" for r in old), encoding="utf-8")
    dry = shadow.rejudge(log, MACHINES, POLICY)
    check("rejudge replays a TRIAGE workflow clean", dry["rejudged_workflows"] == 1 and dry["still_unmodeled_workflows"] == 0
          and dry["dry_run"]["agree_rows"] == 1 and dry["dry_run"]["disagree_rows"] == 0, dry)
    check("control: rejudge without the machine leaves it unmodeled",
          shadow.rejudge(log, {k: v for k, v in MACHINES.items() if k != "triage"}, POLICY)["still_unmodeled_workflows"] == 1)


def main() -> int:
    machine_checks()
    shadow_checks()
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
