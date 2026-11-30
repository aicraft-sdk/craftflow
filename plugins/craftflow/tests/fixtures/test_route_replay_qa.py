#!/usr/bin/env python3
"""H8: the QA planning replay checks go RED on a hollow or reverted law (controls for craftflow_route_replay_qa.py).

Run: python3 tests/fixtures/test_route_replay_qa.py   (non-zero exit on any FAIL)
Each check of the replay module has an in-memory mutation control that makes it fail; the live-tree checks at the end are RED
until the stage files carry the law (Task 8.7) and the dispatcher rows exist (Task 8.8).
"""
from __future__ import annotations

import copy
import importlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Callable, Dict

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

qa = importlib.import_module("craftflow_route_replay_qa")

FIXTURE = PLUGIN_ROOT / "tests" / "fixtures" / "qa-planning-replay.json"
CASES = PLUGIN_ROOT / "tests" / "fixtures" / "qa-denied-reads-cases.json"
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
    """Delete the nth step of an op by position (list.remove would delete the first EQUAL step)."""
    sc["steps"].pop([i for i, s in enumerate(sc["steps"]) if s["op"] == op][nth])


def broken(name: str, mutate: Callable[[dict], None]) -> bool:
    sc = scenario(name)
    before = qa.sequence_problems(sc)
    mutate(sc)
    return before == [] and qa.sequence_problems(sc) != []


def synthetic_tree() -> Dict[str, str]:
    """A minimal law tree that satisfies every registry and pin rule; each control mutates one thing."""
    texts: Dict[str, str] = {rel: "" for rel in (qa.RESEARCH, qa.PLAN, qa.REVIEW)}
    for rel, pin in qa.DOC_PINS:
        texts[rel] += pin + "\n"
    readmap = {"variants": {"QA": ["standard", "probe"]}, "files": [
        {"file": qa.RESEARCH, "class": "stage", "workflows": ["QA"]},
        {"file": qa.PLAN, "class": "stage", "workflows": ["QA"]},
        {"file": qa.REVIEW, "class": "stage", "workflows": ["QA"], "variant": "standard"}]}
    texts[qa.READMAP] = json.dumps(readmap)
    texts[qa.PROTOCOL] = "## Explicit Dispatcher\n" + "".join(f"| {k} | {v} |\n" for k, v in qa.DISPATCH_ROWS.items())
    return texts


def tree_problems(texts: Dict[str, str]) -> list:
    return qa.registry_problems(texts.__getitem__) + qa.pin_problems(texts.__getitem__)


def tree_controls() -> None:
    check("control: the synthetic law tree is clean", tree_problems(synthetic_tree()) == [], str(tree_problems(synthetic_tree())))
    for rel, pin in qa.DOC_PINS:
        t = synthetic_tree()
        t[rel] = t[rel].replace(pin, "", 1)
        check(f"pin: dropping {pin!r} from {Path(rel).name} is caught", any(pin in p for p in qa.pin_problems(t.__getitem__)), "")
    t = synthetic_tree()
    t[qa.RESEARCH] += "Use `kind:remfix` to repair.\n"
    check("pin: a backticked kind:remfix outside a negated line is caught", any("kind:remfix" in p for p in qa.pin_problems(t.__getitem__)), "")
    t = synthetic_tree()
    t[qa.RESEARCH] += "Never use `debug-investigate` here.\n"
    check("pin: a backticked token on a negated line is allowed", qa.pin_problems(t.__getitem__) == [], str(qa.pin_problems(t.__getitem__)))
    t = synthetic_tree()
    t[qa.PLAN] += "Dispatch `build-implement`.\n"
    check("pin: a backticked build-implement is caught", any("build-implement" in p for p in qa.pin_problems(t.__getitem__)), "")

    def readmap_mut(mutate: Callable[[dict], None]) -> list:
        t = synthetic_tree()
        rm = json.loads(t[qa.READMAP])
        mutate(rm)
        t[qa.READMAP] = json.dumps(rm)
        return qa.registry_problems(t.__getitem__)

    def entry(rm: dict, rel: str) -> dict:
        return next(e for e in rm["files"] if e["file"] == rel)

    check("registry: qa-plan.md limited to the standard variant is caught (read in both variants)",
          any("both variants" in p for p in readmap_mut(lambda rm: entry(rm, qa.PLAN).update(variant="standard"))), "")
    check("registry: qa-plan-review.md widened to every variant is caught",
          readmap_mut(lambda rm: entry(rm, qa.REVIEW).pop("variant")) != [], "")
    check("registry: an unregistered stage file is caught", readmap_mut(lambda rm: rm["files"].pop(0)) != [], "")
    check("registry: a stage file registered for another workflow is caught",
          readmap_mut(lambda rm: entry(rm, qa.RESEARCH).update(workflows=["BUILD"])) != [], "")
    check("registry: QA variants other than standard and probe are caught", readmap_mut(lambda rm: rm["variants"].update(QA=["standard"])) != [], "")
    for rel in (qa.RESEARCH, qa.PLAN, qa.REVIEW):
        t = synthetic_tree()
        t[rel] = f"### {Path(rel).stem} (pending)\n\nNot yet used in this release.\n"
        check(f"hollow-law control: a stub {Path(rel).name} fails", any("stub" in p for p in qa.registry_problems(t.__getitem__)), "")
        t = synthetic_tree()
        t[rel] += "x" * qa.FILE_CAP
        check(f"registry: an oversize {Path(rel).name} is caught", any("over" in p for p in qa.registry_problems(t.__getitem__)), "")
    for cell in qa.DISPATCH_ROWS:
        t = synthetic_tree()
        t[qa.PROTOCOL] = t[qa.PROTOCOL].replace(f"| {cell} |", "| `other` |")
        check(f"registry: a missing dispatcher row for {cell} is caught", any(cell in p for p in qa.registry_problems(t.__getitem__)), "")
    t = synthetic_tree()
    t[qa.PROTOCOL] = t[qa.PROTOCOL].replace("`craftflow:qa-researcher`", "`craftflow:component-builder`")
    check("registry: qa-research mapped to a write agent is caught", qa.registry_problems(t.__getitem__) != [], "")


def grammar_controls() -> None:
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    fx = fixture()
    check("grammar: every case of the fixture file holds", qa.denied_reads_problems(cases, fx) == [], str(qa.denied_reads_problems(cases, fx)))
    check("grammar: the file covers one path, several paths, a directory, an absolute path and a missing reason",
          [c["paths"] for c in cases if c["valid"]] == [["docs/secret.md"], ["a.md", "b.md"], ["tests/old/"], ["/srv/data/tenant-b/"], ["notes.md"]]
          and [c["reason"] for c in cases if c["valid"]][-1] == "", "")
    invalid = [c["constraint"] for c in cases if not c["valid"]]
    check("grammar: the file covers a doubled prefix and an empty path list as invalid",
          any(c.startswith("Denied reads: Denied reads:") for c in invalid) and any(c.startswith("Denied reads:  ") for c in invalid), str(invalid))
    flipped = copy.deepcopy(cases)
    flipped[0]["valid"] = False
    check("grammar: a case whose validity contradicts the grammar is caught", qa.denied_reads_problems(flipped, fx) != [], "")
    wrong = copy.deepcopy(cases)
    wrong[1]["paths"] = ["a.md"]
    check("grammar: a case with the wrong path list is caught", qa.denied_reads_problems(wrong, fx) != [], "")
    wrong = copy.deepcopy(cases)
    wrong[0]["reason"] = "other"
    check("grammar: a case with the wrong reason is caught", qa.denied_reads_problems(wrong, fx) != [], "")
    bad_fx = copy.deepcopy(fx)
    bad_fx["expected"]["denied_reads_line"] = "Denied reads: tests/old/"
    check("grammar: a fixture whose rendered line differs is caught", qa.denied_reads_problems(cases, bad_fx) != [], "")
    check("render: the prefix appears once for several entries", qa.render_denied_reads(fx["intent"]["constraints"]).count("Denied reads:") == 1, "")
    check("render: a doubled-prefix entry is dropped, not rendered", qa.render_denied_reads(["Denied reads: Denied reads: a.md — r"]) == "Denied reads: None", "")
    check("render: no entry renders None", qa.render_denied_reads([]) == "Denied reads: None", "")
    check("render: a non-entry constraint renders None", qa.render_denied_reads(["use pytest"]) == "Denied reads: None", "")
    check("render: an entry without a reason renders as written", qa.render_denied_reads(["Denied reads: notes.md"]) == "Denied reads: notes.md", "")
    check("parse: an em dash inside a path-free reason stays in the reason",
          qa.parse_denied_reads("Denied reads: a.md — x — y") == {"paths": ["a.md"], "reason": "x — y"}, "")
    check("parse: a path list with an empty element is invalid", qa.parse_denied_reads("Denied reads: a.md, , b.md") is None, "")


def fixture_controls() -> None:
    fx = fixture()
    check("shape: the shipped fixture is well formed", qa.shape(fx) == [], str(qa.shape(fx)))
    no_next = copy.deepcopy(fx)
    del no_next["expected"]["next_action"]
    check("shape: a fixture without expected.next_action is caught (the machine check would skip it silently)", qa.shape(no_next) != [], "")
    for label, mut in (("workflow_type", lambda f: f.update(workflow_type="BUILD")),
                       ("one Denied reads entry", lambda f: f["intent"].update(constraints=f["intent"]["constraints"][:1])),
                       ("no scenarios", lambda f: f.update(scenarios=[])),
                       ("an unknown op", lambda f: f["scenarios"][0]["steps"].append({"op": "bogus"})),
                       ("a mistyped step", lambda f: f["scenarios"][0]["steps"][1].update(**{"pass": "1"}))):
        bad = copy.deepcopy(fx)
        mut(bad)
        check(f"shape: {label} is caught", qa.shape(bad) != [], "")
    for label, keep in (("every probe scenario", lambda sc: sc["variant"] != "probe"),
                        ("every standard scenario", lambda sc: sc["variant"] != "standard"),
                        ("every JUST_GO scenario", lambda sc: not sc["just_go"]),
                        ("every manual-approval scenario", lambda sc: sc["just_go"])):
        thin = copy.deepcopy(fx)
        thin["scenarios"] = [sc for sc in thin["scenarios"] if keep(sc)]
        check(f"shape: a fixture without {label} is caught (scenario floor)", qa.shape(thin) != [] and thin["scenarios"] != [], "")
    qa_req = copy.deepcopy(fx)
    qa_req["requests"]["qa"] = "fix the failing e2e test"
    check("routing: a QA request that routes to DEBUG is caught", qa.routing_problems(qa_req) != [], "")
    debug_req = copy.deepcopy(fx)
    debug_req["requests"]["debug"] = "write e2e tests for the calc CLI"
    check("routing: a repair request that routes to QA is caught", qa.routing_problems(debug_req) != [], "")
    check("routing: the shipped requests route to QA and DEBUG", qa.routing_problems(fx) == [], str(qa.routing_problems(fx)))


def transcript_controls() -> None:
    for sc in fixture()["scenarios"]:
        check(f"transcript: {sc['name']} is clean", qa.sequence_problems(sc) == [], str(qa.sequence_problems(sc)))
    p1, fd, jg, pr = "standard-pass-1", "standard-findings", "standard-just-go", "probe-approval"
    check("sweep: the real gate rejects an unjustified count", qa.sweep_outcome("unjustified", PLUGIN_ROOT) == "failed", "")
    check("sweep: the real gate rejects a report missing env-plan", qa.sweep_outcome("missing_env_plan", PLUGIN_ROOT) == "failed", "")
    check("sweep: the real gate accepts the valid report", qa.sweep_outcome("valid", PLUGIN_ROOT) == "ok", "")
    check("DAG: a prune of only one pass-2 task is caught", broken(p1, lambda sc: step(sc, "prune").update(tasks=["qa-re-plan"])), "")
    check("DAG: a prune after pass-1 FINDINGS is caught",
          broken(fd, lambda sc: sc["steps"].insert(2, {"op": "prune", "tasks": ["qa-re-plan", "qa-plan-review-2"]})), "")
    check("DAG: pass-1 PASS without the prune still reaches approval wrongly (expected pruned differs)",
          broken(p1, lambda sc: sc["steps"].remove(step(sc, "prune"))), "")
    check("DAG: a third review pass is caught",
          broken(fd, lambda sc: sc["steps"].insert(10, {"op": "review", "pass": 3, "verdict": "PASS"})), "")
    check("DAG: a pass-2 FINDINGS verdict is caught", broken(fd, lambda sc: step(sc, "review", 1).update(verdict="FINDINGS")), "")
    check("DAG: pass 2 without a passing sweep is caught",
          broken(fd, lambda sc: (drop(sc, "sweep", 2), drop(sc, "replan", 2))), "")
    check("sweep gate: the pass-2 task created before the sweep passed is caught",
          broken(fd, lambda sc: sc["steps"].insert(3, {"op": "create_task", "phase": "qa-plan-review-2"})), "")
    check("sweep gate: a failed sweep not followed by qa-re-plan is caught",
          broken(fd, lambda sc: drop(sc, "replan", 1)), "")
    check("sweep gate: a fixture outcome that contradicts the real gate is caught",
          broken(fd, lambda sc: step(sc, "sweep", 0).update(outcome="ok")), "")
    check("sweep gate: an unknown report kind is caught", broken(fd, lambda sc: step(sc, "sweep", 0).update(report="nope")), "")
    check("approval: JUST_GO that asks a question is caught",
          broken(jg, lambda sc: sc["steps"].insert(3, {"op": "question", "gate": "qa_test_plan_approval"})), "")
    check("approval: JUST_GO approval without auto just_go is caught", broken(jg, lambda sc: step(sc, "event").pop("auto")), "")
    check("approval: a manual approval carrying auto is caught", broken(p1, lambda sc: step(sc, "event").update(auto="just_go")), "")
    check("approval: a manual approval without the user's answer is caught", broken(p1, lambda sc: sc["steps"].remove(step(sc, "answer"))), "")
    check("approval: two approval questions are caught",
          broken(p1, lambda sc: sc["steps"].insert(5, {"op": "question", "gate": "qa_test_plan_approval"})), "")
    check("approval: a question outside the gate is caught", broken(p1, lambda sc: sc["steps"].remove(step(sc, "gate"))), "")
    check("approval: the gate raised before review PASS is caught",
          broken(p1, lambda sc: sc["steps"].insert(1, {"op": "gate", "pending_gate": "qa_test_plan_approval"})), "")
    check("approval: qa-preflight unblocked before test_plan_approved is caught",
          broken(p1, lambda sc: sc["steps"].insert(3, {"op": "unblock", "task": "qa-preflight"})), "")
    check("approval: a transcript that ends before the unblock is caught", broken(p1, lambda sc: sc["steps"].pop()), "")
    check("approval: steps after the unblock are caught", broken(p1, lambda sc: sc["steps"].append({"op": "replan"})), "")
    check("probe: a plan review in the probe variant is caught",
          broken(pr, lambda sc: sc["steps"].insert(1, {"op": "review", "pass": 1, "verdict": "PASS"})), "")
    check("probe: an approval gate under JUST_GO is caught",
          broken("probe-just-go", lambda sc: sc["steps"].insert(1, {"op": "gate", "pending_gate": "qa_test_plan_approval"})), "")
    check("transcript: a first step for the wrong variant is caught", broken(pr, lambda sc: step(sc, "plan_done").update(variant="standard")), "")
    for key in ("pruned", "passes", "approval"):
        check(f"transcript: a scenario whose expected lacks `{key}` is caught", broken(p1, lambda sc, k=key: sc["expected"].pop(k)), "")
    check("transcript: an expected value the transcript does not derive is caught", broken(p1, lambda sc: sc["expected"].update(passes=2)), "")
    check("transcript: qa-re-plan without pass-1 FINDINGS is caught",
          broken(p1, lambda sc: sc["steps"].insert(2, {"op": "replan"})), "")


def live_checks() -> None:
    sys.stdout.flush()
    live = qa.registry_problems(lambda rel: (PLUGIN_ROOT / rel).read_text(encoding="utf-8"))
    check("live: registry, stub removal, qa-plan variant and dispatcher rows", live == [], "; ".join(live))
    pins = qa.pin_problems(lambda rel: (PLUGIN_ROOT / rel).read_text(encoding="utf-8"))
    check("live: every doc pin holds in the stage files", pins == [], "; ".join(pins[:4]) + (" ..." if len(pins) > 4 else ""))
    proc = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_route_replay_check.py"), "--fixture", str(FIXTURE)],
                          capture_output=True, text=True)
    check("live: craftflow_route_replay_check.py exits 0 on the fixture", proc.returncode == 0, proc.stdout.strip().splitlines()[-1] if proc.stdout else proc.stderr)


def main() -> int:
    for fn in (tree_controls, grammar_controls, fixture_controls, transcript_controls, live_checks):
        print(f"\n[{fn.__name__}]")
        fn()
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
