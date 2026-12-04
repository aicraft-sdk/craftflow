#!/usr/bin/env python3
"""H11 tests for the QA workflow machines (OD-2 Stage A, ADR-0086) and the two QA policy keys (OD-11).

config/machines/qa-standard.json and qa-probe.json model the QA graphs of references/qa-workflow.md: phases as states, agent
verdicts and user replies as events, the six QA gates and the two caps as counters (`qa_rebuild_rounds_max`,
`qa_preflight_redispatch_max`, both integer 1..2, default 2). Stage A only: nothing here wires the shadow log.

Run: python3 tests/fixtures/test_craftflow_machine_qa.py
"""
from __future__ import annotations

import copy
import importlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

PLUGIN = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN / "scripts"
sys.path.insert(0, str(SCRIPTS))

m = importlib.import_module("craftflow_machine")
pol = importlib.import_module("craftflow_policy")

KEYS = ("qa_rebuild_rounds_max", "qa_preflight_redispatch_max")
GATES = ("qa_test_plan_approval", "qa_grant_needed", "qa_preflight_human_prerequisites", "qa_source_contradiction",
         "qa_rebuild_cap", "qa_preflight_blocked_cap")
FIXTURES = ("qa-planning-replay.json", "qa-build-review-replay.json", "qa-happy-path.json")
SHIPPED = json.loads((PLUGIN / "config" / "policy.json").read_text(encoding="utf-8"))
_passes = 0
_errors: List[str] = []


def check(name: str, cond: bool, reason: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {reason}")
        print(f"  FAIL: {name}: {reason}")


def load(name: str) -> Dict[str, Any]:
    return json.loads((PLUGIN / "config" / "machines" / f"{name}.json").read_text(encoding="utf-8"))


def states_of(machine: Dict[str, Any]) -> List[str]:
    return list(machine["states"])


def main() -> int:
    standard, probe = load("qa-standard"), load("qa-probe")
    for name, machine in (("qa-standard", standard), ("qa-probe", probe)):
        check(f"{name} validates against the shipped policy", m.validate(machine, SHIPPED) == [], str(m.validate(machine, SHIPPED)))
        check(f"{name} is a QA machine", machine["route"] == "QA", str(machine["route"]))
        gates = {s["gate"] for s in machine["states"].values() if s.get("type") == "gate"}
        check(f"{name} models gates from the QA set only and each of the six", set(GATES) <= gates, str(sorted(gates)))
        counters = machine["counters"]
        check(f"{name} caps rebuild and preflight from the two policy keys",
              counters["rebuild"] == {"cap": "policy:qa_rebuild_rounds_max", "on_cap": "qa-rebuild-cap"}
              and counters["preflight"] == {"cap": "policy:qa_preflight_redispatch_max", "on_cap": "qa-preflight-blocked-cap"}, str(counters))
        check(f"{name} has no state shaped like a write agent",
              all(s.get("agent") not in ("component-builder", "bug-investigator") for s in machine["states"].values()), "")
    check("the standard graph has the plan-review states and the review state", {"qa-plan-review", "qa-re-plan", "qa-plan-review-2", "qa-review"} <= set(states_of(standard)), "")
    check("the probe graph has none of the plan-review, review or hunt states",
          not ({"qa-plan-review", "qa-re-plan", "qa-plan-review-2", "qa-review"} & set(states_of(probe))), str(states_of(probe)))

    happy = ["DONE", "DONE", "PASS", "APPROVE", "READY", "BUILT", "CLEAN", "PASS", "DONE"]
    trace = m.simulate(standard, happy, SHIPPED)
    check("the standard happy path reaches memory-finalize and done",
          [t["state"] for t in trace] == ["qa-plan", "qa-plan-review", "qa-test-plan-approval", "qa-preflight", "qa-build",
                                          "qa-review", "qa-execute", "memory-finalize", "done"], str([t["state"] for t in trace]))
    check("only memory-finalize finalizes memory", [t["state"] for t in trace if t["effects"]] == ["memory-finalize"], "")
    ptrace = m.simulate(probe, ["DONE", "DONE", "APPROVE", "READY", "BUILT", "PASS", "DONE"], SHIPPED)
    check("the probe happy path reaches done without a review state",
          [t["state"] for t in ptrace] == ["qa-plan", "qa-test-plan-approval", "qa-preflight", "qa-build", "qa-execute",
                                           "memory-finalize", "done"], str([t["state"] for t in ptrace]))
    check("a FAIL or BLOCKED execute return is a result: it goes to memory, not to a failure gate",
          all(m.simulate(standard, happy[:7] + [ev], SHIPPED)[-1]["state"] == "memory-finalize" for ev in ("FAIL", "BLOCKED")), "")

    loop = ["DONE", "DONE", "PASS", "APPROVE", "READY", "BUILT"]
    rounds = m.simulate(standard, loop + ["FINDINGS", "BUILT"] * 2 + ["FINDINGS"], SHIPPED)
    check("the third rebuild round stops at qa-rebuild-cap", rounds[-1]["state"] == "qa-rebuild-cap" and rounds[-1]["counters"] == {"rebuild": 2},
          str(rounds[-1]))
    check("the first two rebuild rounds go back to qa-build",
          [t["state"] for t in rounds[6:]] == ["qa-build", "qa-review", "qa-build", "qa-review", "qa-rebuild-cap"], str([t["state"] for t in rounds[6:]]))
    harness = m.simulate(standard, loop + ["CLEAN", "HARNESS_ISSUES"], SHIPPED)
    check("an executor HARNESS_ISSUES return is a counted rebuild round", harness[-1]["state"] == "qa-build" and harness[-1]["counters"] == {"rebuild": 1}, str(harness[-1]))
    blocked = m.simulate(standard, ["DONE", "DONE", "PASS", "APPROVE"] + ["BLOCKED", "USER_REPLY"] * 2 + ["BLOCKED"], SHIPPED)
    check("the third preflight BLOCKED stops at qa-preflight-blocked-cap", blocked[-1]["state"] == "qa-preflight-blocked-cap" and blocked[-1]["counters"] == {"preflight": 2},
          str(blocked[-1]))
    check("the first two preflight BLOCKED returns ask the human prerequisites gate",
          [blocked[4]["state"], blocked[6]["state"]] == ["qa-preflight-prerequisites"] * 2, str([t["state"] for t in blocked]))
    cap_one = dict(SHIPPED, qa_rebuild_rounds_max=1)
    one = m.simulate(standard, loop + ["FINDINGS", "BUILT", "FINDINGS"], cap_one)
    check("control: with the cap at 1 the second round stops", one[-1]["state"] == "qa-rebuild-cap", str(one[-1]))

    broken = copy.deepcopy(standard)
    broken["counters"]["rebuild"]["cap"] = "policy:qa_no_such_key"
    check("control: a cap naming a missing key is invalid", any("qa_no_such_key" in e for e in m.validate(broken, SHIPPED)), "")
    nogate = copy.deepcopy(standard)
    nogate["states"]["qa-rebuild-cap"]["gate"] = "qa_made_up_gate"
    check("control: an unknown QA gate name is invalid", any("qa_made_up_gate" in e for e in m.validate(nogate, SHIPPED)), "")
    uncapped = copy.deepcopy(standard)
    uncapped["states"]["qa-review"]["on"]["FINDINGS"] = "qa-build"
    check("control: a rebuild loop with no counter is invalid", any("uncapped loop" in e for e in m.validate(uncapped, SHIPPED)), "")
    stale = {k: v for k, v in SHIPPED.items() if k not in KEYS}
    check("control: a policy without the two keys makes both machines invalid",
          all(m.validate(mach, stale) != [] for mach in (standard, probe)), "")

    report = m.check_fixtures(m.load_all(), PLUGIN / "tests" / "fixtures")
    check("fixtures: every QA fixture's next action is one the QA machines can take",
          all(d["route"] != "QA" for d in report["disagreements"]) and report["disagreements"] == [], str(report["disagreements"]))
    check("fixtures: no QA fixture is without a machine", not [n for n in report["no_machine"] if n in FIXTURES], str(report["no_machine"]))
    with_machine = m.check_fixtures({"qa-standard": standard}, PLUGIN / "tests" / "fixtures")
    check("fixtures: the QA fixtures are counted as checked", with_machine["checked"] >= len(FIXTURES) and not [n for n in with_machine["no_machine"] if n in FIXTURES],
          str(with_machine))
    renamed = copy.deepcopy(standard)
    renamed["states"]["qa-execute-x"] = renamed["states"].pop("qa-execute")
    gone = m.check_fixtures({"qa-standard": renamed}, PLUGIN / "tests" / "fixtures")
    check("control: dropping the qa-execute state disagrees with qa-build-review-replay.json",
          any(d["fixture"] == "qa-build-review-replay.json" for d in gone["disagreements"]), str(gone["disagreements"]))

    for key in KEYS:
        check(f"{key} ships in config/policy.json as 2", SHIPPED.get(key) == 2, str(SHIPPED.get(key)))
        check(f"{key} defaults to 2", pol.DEFAULTS.get(key) == 2, str(pol.DEFAULTS.get(key)))
        schema = json.loads((SCRIPTS / "schemas" / "policy.json").read_text(encoding="utf-8"))
        check(f"{key} is integer 1..2 in the schema",
              schema["properties"].get(key) == {"type": "integer", "minimum": 1, "maximum": 2}, str(schema["properties"].get(key)))
        for value, valid in ((1, True), (2, True), (0, False), (3, False), ("2", False), (True, False), (2.0, False)):
            errors = pol.validate_policy(dict(SHIPPED, **{key: value}), schema)
            check(f"{key}={value!r} is {'valid' if valid else 'invalid'}", (errors == []) == valid, str(errors))
    check("the shipped policy validates", pol.validate_policy(SHIPPED, schema) == [], str(pol.validate_policy(SHIPPED, schema)))
    table = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_policy.py"), "--print-table"], capture_output=True, text=True)
    rows = {line.split("|")[1].strip(" `"): line for line in table.stdout.splitlines() if line.startswith("| `")}
    check("--print-table has one row per QA key: value 2, enforced by craftflow_machine.py",
          table.returncode == 0 and all(k in rows and "| `2` | `craftflow_machine.py` |" in rows[k] for k in KEYS), table.stdout[-400:])
    check("control: the machine reads each QA cap through a literal policy_value reader",
          sorted(m.QA_CAPS) == sorted(KEYS) and all(m.QA_CAPS[k]({k: 1}) == 1 for k in KEYS), str(sorted(m.QA_CAPS)))
    try:
        m.QA_CAPS["qa_rebuild_rounds_max"]({})
        absent = "no error"
    except KeyError:
        absent = "KeyError"
    check("control: an absent QA cap key raises KeyError in the reader and validate reports it", absent == "KeyError"
          and any("qa_rebuild_rounds_max" in e for e in m.validate(standard, {"qa_preflight_redispatch_max": 2})), absent)
    valid = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_policy.py"), "--validate"], capture_output=True, text=True)
    check("--validate exits 0", valid.returncode == 0, valid.stdout + valid.stderr)
    cli = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_machine.py"), "validate"], capture_output=True, text=True)
    check("the machine CLI validates every shipped machine", cli.returncode == 0, cli.stdout + cli.stderr)

    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
