#!/usr/bin/env python3
"""H9: the QA harness build and review replay checks go RED on a hollow or reverted law (controls for craftflow_route_replay_qa_build.py).

Run: python3 tests/fixtures/test_route_replay_qa_build.py   (non-zero exit on any FAIL)
Each transcript rule has an in-memory mutation control that makes exactly that rule fail; the live checks at the end read
`qa-build-and-review.md`.
"""
from __future__ import annotations

import copy
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

b = importlib.import_module("craftflow_route_replay_qa_build")
dispatch_table = importlib.import_module("craftflow_dispatch_table")

FIXTURE = PLUGIN_ROOT / "tests" / "fixtures" / "qa-build-review-replay.json"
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


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def scenario(name: str) -> dict:
    return copy.deepcopy(next(sc for sc in fixture()["scenarios"] if sc["name"].startswith(name)))


def step(sc: dict, op: str, nth: int = 0) -> dict:
    return [s for s in sc["steps"] if s["op"] == op][nth]


def drop(sc: dict, op: str, nth: int = 0) -> None:
    sc["steps"].pop([i for i, s in enumerate(sc["steps"]) if s["op"] == op][nth])


def at(sc: dict, op: str, nth: int = 0) -> int:
    return [i for i, s in enumerate(sc["steps"]) if s["op"] == op][nth]


def broken(name: str, mutate: Callable[[dict], None], expectation: bool = False) -> bool:
    """The mutation makes the check fail. By default the failure must come from the rule under test, not from the scenario's
    `expected` block no longer matching (that comparison has its own controls, `expectation=True`)."""
    sc = scenario(name)
    before = b.sequence_problems(sc)
    mutate(sc)
    return before == [] and any(("fixture expectation:" in p) == expectation for p in b.sequence_problems(sc))


def shape_controls() -> None:
    fx = fixture()
    check("shape: the shipped fixture is well formed", b.shape(fx) == [], str(b.shape(fx)))
    no_next = copy.deepcopy(fx)
    del no_next["expected"]["next_action"]
    check("shape: a fixture without expected.next_action is caught (the machine check would skip it silently)", b.shape(no_next) != [], "")
    for label, mut in (("workflow_type", lambda f: f.update(workflow_type="BUILD")), ("no scenarios", lambda f: f.update(scenarios=[])),
                       ("an unknown op", lambda f: f["scenarios"][0]["steps"].append({"op": "bogus"})),
                       ("a mistyped step", lambda f: f["scenarios"][0]["steps"][0].update(sha=1))):
        bad = copy.deepcopy(fx)
        mut(bad)
        check(f"shape: {label} is caught", b.shape(bad) != [], "")
    for label, keep in (("every probe scenario", lambda sc: sc["variant"] != "probe"), ("every standard scenario", lambda sc: sc["variant"] != "standard"),
                        ("every JUST_GO scenario", lambda sc: not sc["just_go"])):
        thin = copy.deepcopy(fx)
        thin["scenarios"] = [sc for sc in thin["scenarios"] if keep(sc)]
        check(f"shape: a fixture without {label} is caught (scenario floor)", b.shape(thin) != [] and thin["scenarios"] != [], "")


def base_and_rounds() -> None:
    for sc in fixture()["scenarios"]:
        check(f"transcript: {sc['name']} is clean", b.sequence_problems(sc) == [], str(b.sequence_problems(sc)))
    clean, floor, block, hunt, cap = "clean-build", "floor-unmet", "blocking-review", "blocking-hunt", "third-round"
    check("BASE: a qa-build dispatch without the recorded base is caught", broken(clean, lambda sc: drop(sc, "base")), "")
    check("BASE: a re-qa-build dispatch without a fresh base is caught", broken(floor, lambda sc: drop(sc, "base", 1)), "")
    check("BASE: one base shared by two dispatches is caught",
          broken(cap, lambda sc: sc["steps"].pop(at(sc, "base", 2))), "")
    check("build task: blocked on something other than preflight is caught", broken(clean, lambda sc: step(sc, "create_task").update(blocked_by=["qa-plan"])), "")
    check("build task: blocked on preflight and the plan reviews is caught",
          broken(clean, lambda sc: step(sc, "create_task").update(blocked_by=["qa-preflight", "qa-plan-review"])), "")
    check("build task: dispatched before it was created is caught", broken(clean, lambda sc: drop(sc, "create_task")), "")
    check("build task: created twice is caught", broken(clean, lambda sc: sc["steps"].insert(1, copy.deepcopy(step(sc, "create_task")))), "")
    check("round: origin router is caught", broken(floor, lambda sc: step(sc, "remfix").update(origin="router")), "")
    check("round: origin as the finding agent is caught", broken(block, lambda sc: step(sc, "remfix").update(origin="code-reviewer")), "")
    check("round: a free-text scope is caught", broken(block, lambda sc: step(sc, "remfix").update(scope="spec axis finding")), "")
    check("round: a reason source outside the finding agents is caught",
          broken(block, lambda sc: (step(sc, "remfix").update(reason_source="qa-executor"))), "")
    check("return: a return for another phase than the dispatched one is caught", broken(clean, lambda sc: step(sc, "return").update(phase="re-qa-build")), "")
    check("round: a reason naming the wrong finding source is caught", broken(hunt, lambda sc: step(sc, "remfix").update(reason_source="code-reviewer")), "")
    check("round: a mutation-floor reason for a review finding is caught", broken(block, lambda sc: step(sc, "remfix").update(reason_source="mutation_floor")), "")
    check("round: a remfix with no unmet floor or blocking finding is caught", broken(clean, lambda sc: sc["steps"].insert(
        3, {"op": "remfix", "origin": "qa-harness-builder", "scope": "N/A", "reason_source": "mutation_floor", "history": True, "changed_input": True})), "")
    check("round: no remediation_history append is caught", broken(floor, lambda sc: step(sc, "remfix").update(history=False)), "")
    check("round: an unchanged input is caught", broken(floor, lambda sc: step(sc, "remfix").update(changed_input=False)), "")
    check("round: a re-qa-build dispatched without a remfix task is caught", broken(floor, lambda sc: drop(sc, "remfix")), "")
    third = {"op": "remfix", "origin": "qa-harness-builder", "scope": "N/A", "reason_source": "mutation_floor", "history": True, "changed_input": True}

    def third_round(sc: dict) -> None:
        met = dict(copy.deepcopy(step(sc, "return", 0)), phase="re-qa-build")
        sc["steps"].__setitem__(slice(-1, None), [third, {"op": "base", "sha": "a4"}, {"op": "dispatch", "phase": "re-qa-build"}, met,
                                                  copy.deepcopy(step(sc, "review_pair")), {"op": "unblock", "task": "qa-execute"}])

    check("cap: a third round instead of the stop is caught", broken(cap, third_round), "")
    check("cap: the stop under another name is caught", broken(cap, lambda sc: step(sc, "stop").update(gate="qa_build_failed")), "")
    check("cap: the stop after one round is caught", broken(block, lambda sc: sc["steps"].__setitem__(slice(at(sc, "base", 1), None), [
        {"op": "stop", "gate": "qa_rebuild_cap"}])), "")
    check("cap: a stop with nothing failing is caught", broken(clean, lambda sc: sc["steps"].__setitem__(slice(-1, None), [
        {"op": "stop", "gate": "qa_rebuild_cap"}])), "")
    check("transcript: ending without unblock or stop is caught", broken(clean, lambda sc: sc["steps"].pop()), "")
    check("transcript: steps after the unblock are caught", broken(clean, lambda sc: sc["steps"].append(copy.deepcopy(step(sc, "base")))), "")


def review_controls() -> None:
    clean, floor, block, mino = "clean-build", "floor-unmet", "blocking-review", "minors-are-deferred"
    check("review: a pair with only the spec axis is caught", broken(clean, lambda sc: step(sc, "review_pair").update(axes=["spec"])), "")
    check("review: a pair with a combined axis is caught", broken(clean, lambda sc: step(sc, "review_pair").update(axes=["spec", "standards", "both"])), "")
    check("review: a pair without the hunt is caught", broken(clean, lambda sc: step(sc, "review_pair").update(hunt=False)), "")
    check("review: dispatches in two messages are caught", broken(clean, lambda sc: step(sc, "review_pair").update(messages=2)), "")
    check("review: a missing Review Base is caught", broken(clean, lambda sc: step(sc, "review_pair").update(review_base=False)), "")
    check("review: a missing Denied reads line is caught", broken(clean, lambda sc: step(sc, "review_pair").update(denied_reads=False)), "")
    check("review: a pair before the build returned is caught", broken(clean, lambda sc: sc["steps"].insert(at(sc, "dispatch"), copy.deepcopy(step(sc, "review_pair")))), "")
    check("review: a pair while the floor is unmet is caught", broken(clean, lambda sc: step(sc, "return").update(floor="unmet")), "")
    check("review: a pair on a failed build is caught", broken(clean, lambda sc: step(sc, "return").update(status="FAIL")), "")
    check("review: a second pair without a rebuild is caught", broken(clean, lambda sc: sc["steps"].insert(at(sc, "review_pair") + 1, copy.deepcopy(step(sc, "review_pair")))), "")
    check("review: no pair before qa-execute is caught", broken(clean, lambda sc: drop(sc, "review_pair")), "")
    check("review: a finding outside an open pair is caught", broken(block, lambda sc: sc["steps"].insert(at(sc, "base", 1), copy.deepcopy(step(sc, "finding")))), "")
    check("review: a finding on an axis its agent does not own is caught", broken(block, lambda sc: step(sc, "finding").update(axis="hunt")), "")
    check("consequence: execute unblocked over a blocking finding is caught", broken(block, lambda sc: sc["steps"].__setitem__(slice(at(sc, "remfix"), None), [
        {"op": "unblock", "task": "qa-execute"}])), "")
    check("consequence: execute unblocked over an unmet floor is caught", broken(floor, lambda sc: sc["steps"].__setitem__(slice(at(sc, "remfix"), None), [
        {"op": "unblock", "task": "qa-execute"}])), "")
    check("consequence: a rebuild that reuses the old pair is caught", broken(block, lambda sc: sc["steps"].pop(at(sc, "review_pair", 1))), "")
    for loop in b.SHARED_LOOP:
        check(f"consequence: the shared {loop} loop after a rebuild is caught",
              broken(block, lambda sc, op=loop: sc["steps"].insert(at(sc, "return", 1) + 1, {"op": op})), "")
    check("deferred: Minors not deferred before execute are caught", broken(mino, lambda sc: drop(sc, "defer")), "")
    check("deferred: a wrong defer count is caught", broken(mino, lambda sc: (step(sc, "defer").update(count=1), step(sc, "report").update(deferred=1))), "")
    check("deferred: Minors never surfaced with the report are caught", broken(mino, lambda sc: drop(sc, "report")), "")
    check("deferred: a report with the wrong count is caught", broken(mino, lambda sc: step(sc, "report").update(deferred=1)), "")
    check("deferred: a report before execute was unblocked is caught", broken(mino, lambda sc: sc["steps"].insert(at(sc, "defer") + 1, {"op": "report", "deferred": 2})), "")
    check("transcript: an expected value the transcript does not derive is caught", broken(block, lambda sc: sc["expected"].update(pairs=1), True), "")
    for key in ("rounds", "pairs", "stop", "deferred", "escalated", "offers"):
        check(f"transcript: a scenario whose expected lacks `{key}` is caught", broken(block, lambda sc, k=key: sc["expected"].pop(k), True), "")


def escalation_controls() -> None:
    clean, offer, scope, denied, keep = "clean-build", "testability", "probe-escalates-on-scope", "probe-escalates-on-harness", "probe-keeps"
    check("offer: a missing BUILD offer after TESTABILITY_BLOCKERS is caught", broken(offer, lambda sc: drop(sc, "offer")), "")
    check("offer: an automatic offer (not through the handoff law) is caught", broken(offer, lambda sc: step(sc, "offer").update(via="auto")), "")
    check("offer: an offer for another target is caught", broken(offer, lambda sc: step(sc, "offer").update(target="DEBUG")), "")
    check("offer: an offer when nothing asked for it is caught", broken(clean, lambda sc: sc["steps"].insert(
        at(sc, "return") + 1, {"op": "offer", "target": "BUILD", "via": "handoff"})), "")
    check("escalation: a probe run with SCOPE_INCREASES that stays probe is caught", broken(scope, lambda sc: drop(sc, "escalate")), "")
    check("escalation: a probe run with a harness blocked item that stays probe is caught", broken(denied, lambda sc: drop(sc, "escalate")), "")
    check("escalation: escalating to another scope is caught", broken(scope, lambda sc: step(sc, "escalate").update(to="probe")), "")
    check("escalation: escalating a standard run is caught", broken(offer, lambda sc: (sc["steps"].insert(
        at(sc, "return") + 1, {"op": "escalate", "to": "standard"}))), "")
    check("escalation: a denied grant alone escalates is caught", broken(keep, lambda sc: sc["steps"].insert(
        at(sc, "return", 1) + 1, {"op": "escalate", "to": "standard"})), "")
    check("escalation: a preflight BLOCKED_ITEMS entry escalates is caught", broken(keep, lambda sc: sc["steps"].insert(
        at(sc, "return") + 1, {"op": "escalate", "to": "standard"})), "")
    check("escalation: a denied grant listed beside another blocked item still escalates", not broken(denied, lambda sc: None), "")


def pin_controls() -> None:
    texts = {b.BUILD: "\n".join(b.DOC_PINS) + "\n"}
    check("pins: a synthetic law with every pin is clean", b.pin_problems(texts.__getitem__) == [], str(b.pin_problems(texts.__getitem__)))
    for pin in b.DOC_PINS:
        mutated = {b.BUILD: texts[b.BUILD].replace(pin, "", 1)}
        check(f"pin: dropping {pin!r} is caught", any(repr(pin)[1:-1] in p for p in b.pin_problems(mutated.__getitem__)), "")
    check("pin: a stub file is caught",
          any("stub" in p for p in b.pin_problems({b.BUILD: "### qa-build-and-review (pending)\n\nNot yet used in this release.\n"}.__getitem__)), "")
    check("pin: an oversize file is caught", any("over" in p for p in b.pin_problems({b.BUILD: texts[b.BUILD] + "x" * b.FILE_CAP}.__getitem__)), "")


def synthetic_wiring() -> dict:
    rows = "".join(f"| {k} | {v} |\n" for k, v in b.DISPATCH_ROWS.items())
    return {b.PROTOCOL: "## Explicit Dispatcher\n| a | b |\n" + rows + "\n## Next\n" + "\n".join(b.SCAFFOLD_LINES) + "\n",
            b.KERNEL: "## 10. Research\n\n- x\n\n## 11. Re-Review Loop\n\n- See the block.\n\n" + b.CARVE_OUT + "\n\n## 12. Chain\n"}


def wiring_controls() -> None:
    clean = synthetic_wiring()
    check("wiring: the synthetic protocol and kernel are clean", b.wiring_problems(clean.__getitem__) == [], str(b.wiring_problems(clean.__getitem__)))
    for cell in b.DISPATCH_ROWS:
        t = dict(clean)
        t[b.PROTOCOL] = t[b.PROTOCOL].replace(f"| {cell} |", "| `other` |")
        check(f"wiring: a missing dispatcher row for {cell} is caught", any(cell in p for p in b.wiring_problems(t.__getitem__)), "")
    t = dict(clean)
    t[b.PROTOCOL] = t[b.PROTOCOL].replace("`craftflow:qa-harness-builder` |\n| `qa-review`", "`craftflow:component-builder` |\n| `qa-review`")
    check("wiring: a QA phase row mapped to a product builder is caught", b.wiring_problems(t.__getitem__) != [], "")
    for line in b.SCAFFOLD_LINES:
        t = dict(clean)
        t[b.PROTOCOL] = t[b.PROTOCOL].replace(line + "\n", "")
        check(f"wiring: a missing scaffold line ({line[:24]}...) is caught", any(line in p for p in b.wiring_problems(t.__getitem__)), "")
    t = dict(clean)
    t[b.PROTOCOL] = t[b.PROTOCOL].replace("\n".join(b.SCAFFOLD_LINES), "\n".join(reversed(b.SCAFFOLD_LINES)))
    check("wiring: the scaffold lines in the wrong order are caught", any("precede" in p for p in b.wiring_problems(t.__getitem__)), "")
    t = dict(clean)
    t[b.KERNEL] = t[b.KERNEL].replace(b.CARVE_OUT, "")
    check("wiring: a kernel without the carve-out is caught", any("carve-out" in p for p in b.wiring_problems(t.__getitem__)), "")
    t = dict(clean)
    t[b.KERNEL] = t[b.KERNEL].replace(b.CARVE_OUT, "").replace("## 12. Chain\n", "## 12. Chain\n\n" + b.CARVE_OUT + "\n")
    check("wiring: a carve-out placed outside section 11 is caught", any("carve-out" in p for p in b.wiring_problems(t.__getitem__)), "")
    t = dict(clean)
    t[b.KERNEL] = t[b.KERNEL].replace(b.CARVE_OUT, "### QA\n\n" + b.CARVE_OUT)
    check("wiring: a new heading in section 11 is caught", any("heading" in p for p in b.wiring_problems(t.__getitem__)), "")
    composite = dict(clean, **{b.PROTOCOL: clean[b.PROTOCOL].replace("\n## Next", "| `kind:remfix` + `origin:code-reviewer|router` | `craftflow:component-builder` |\n\n## Next")})
    check("wiring: a composite row with a pipe inside backticks is a two-cell row, not dropped", b.wiring_problems(composite.__getitem__) == [],
          str(b.wiring_problems(composite.__getitem__)))
    t = dict(clean, **{b.PROTOCOL: clean[b.PROTOCOL].replace("\n## Next", "| `kind:remfix` + origin:a|b | `craftflow:x` |\n\n## Next")})
    check("wiring: a row that splits into more than two cells is reported, not silently dropped",
          any("cells" in p for p in b.wiring_problems(t.__getitem__)), str(b.wiring_problems(t.__getitem__)))
    dup = dict(clean, **{b.PROTOCOL: clean[b.PROTOCOL].replace("\n## Next", "| `qa-review` | `craftflow:component-builder` |\n\n## Next")})
    check("wiring: a second row for a required cell with another agent is caught", b.wiring_problems(dup.__getitem__) != [], "")
    right_row = "| `qa-review` | `craftflow:code-reviewer` |\n"
    wrong_first = clean[b.PROTOCOL].replace(right_row, "| `qa-review` | `craftflow:component-builder` |\n" + right_row, 1)
    t = dict(clean, **{b.PROTOCOL: wrong_first})
    check("wiring: a wrong first row then the right row for one key is a duplicate, not last-row-wins",
          any("twice" in p for p in b.wiring_problems(t.__getitem__)), str(b.wiring_problems(t.__getitem__)))
    check("wiring: the duplicate helper lists repeated first cells", dispatch_table.duplicate_cells([["a", "x"], ["b", "y"], ["a", "z"]]) == ["a"], "")
    check("wiring: the carve-out stays within its byte cap", len(b.CARVE_OUT.encode("utf-8")) <= b.CARVE_OUT_CAP, str(len(b.CARVE_OUT.encode("utf-8"))))
    live = b.wiring_problems(lambda rel: (PLUGIN_ROOT / rel).read_text(encoding="utf-8"))
    check("live: the dispatcher rows, scaffold lines and kernel carve-out are in place", live == [], "; ".join(live[:3]))


def cap_controls() -> None:
    law = (PLUGIN_ROOT / b.BUILD).read_text(encoding="utf-8")
    check("cap: the round cap is read from the Cap sentence of the law", b.round_cap(law) == 2, str(b.round_cap(law)))
    check("cap: a law with no Cap sentence yields no cap", b.round_cap("no cap here") is None, "")
    nine = law.replace("**Cap 2 rounds,", "**Cap 9 rounds,", 1)
    check("cap: a second conflicting Cap sentence yields no cap (exactly one is required)", b.round_cap(law + "\n- **Cap 9 rounds, then x**\n") is None, "")
    check("cap: a Cap 0 rounds sentence yields no cap (the cap is at least 1)", b.round_cap(law.replace("**Cap 2 rounds,", "**Cap 0 rounds,", 1)) is None, "")
    check("cap: the control edit changed the law", nine != law and b.round_cap(nine) == 9, str(b.round_cap(nine)))
    with tempfile.TemporaryDirectory() as tmp:
        for rel in (b.BUILD, b.PROTOCOL, b.KERNEL):
            dest = Path(tmp) / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text((PLUGIN_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
        clean = [p for _, problems in b.check_build(fixture(), Path(tmp)) for p in problems]
        (Path(tmp) / b.BUILD).write_text(nine, encoding="utf-8")
        changed = [p for _, problems in b.check_build(fixture(), Path(tmp)) for p in problems]
    check("cap: a copy of the live law replays clean", clean == [], str(clean[:2]))
    check("cap: changing the law to Cap 9 rounds fails the replay", changed != [], "")
    stop = scenario("third-round")
    check("cap: the cap-stop transcript fails against a cap of 9", b.sequence_problems(stop, cap=9) != [], "")


def live_checks() -> None:
    sys.stdout.flush()
    live = b.pin_problems(lambda rel: (PLUGIN_ROOT / rel).read_text(encoding="utf-8"))
    check("live: every build and review pin holds and the file is not a stub", live == [], "; ".join(live[:4]) + (" ..." if len(live) > 4 else ""))
    proc = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_route_replay_check.py"), "--fixture", str(FIXTURE)],
                          capture_output=True, text=True)
    check("live: craftflow_route_replay_check.py exits 0 on the QA build and review fixture", proc.returncode == 0,
          proc.stdout.strip().splitlines()[-1] if proc.stdout else proc.stderr)
    machine = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_machine.py"), "validate"], capture_output=True, text=True)
    check("live: craftflow_machine.py validate exits 0 with the new fixture present", machine.returncode == 0,
          (machine.stdout + machine.stderr).strip().splitlines()[-1] if (machine.stdout + machine.stderr).strip() else "")


def main() -> int:
    for fn in (shape_controls, base_and_rounds, review_controls, escalation_controls, pin_controls, wiring_controls, cap_controls, live_checks):
        print(f"\n[{fn.__name__}]")
        fn()
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
