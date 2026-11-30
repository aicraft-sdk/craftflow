#!/usr/bin/env python3
"""CLI tests for craftflow_qa_topology.py against temp git repos and a temp --home.

    python3 tests/fixtures/test_craftflow_qa_topology_cli.py
"""
import argparse
import glob
import importlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(HERE, "..", "..", "scripts", "craftflow_qa_topology.py")
FAILS = []

ENV_PLAN = """# Env plan
## 1. Services
| web | :3000 |
| leak | TOKEN=abcdef123456789 |
### Wiring
web -> db
## 4. Startup order
db then web
## 5. Data stores
postgres
## 7. Secrets
| Variable | Source |
| --- | --- |
| DB_PASSWORD | vault |
"""


def check(name, got, want):
    if got == want:
        print("PASS " + name)
    else:
        FAILS.append(name)
        print("FAIL %s\n  got:  %r\n  want: %r" % (name, got, want))


def run(args, env_extra=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "CRAFTFLOW_QA_HOME"}
    env.update(env_extra or {})
    p = subprocess.run([sys.executable, CLI] + args, capture_output=True, text=True, env=env)
    lines = p.stdout.strip().splitlines()
    return p.returncode, (json.loads(lines[-1]) if lines else None), p.stderr


def git_repo(root, name, remote):
    path = os.path.join(root, name)
    os.makedirs(path)
    subprocess.run(["git", "-C", path, "init", "-q"], check=True)
    if remote:
        subprocess.run(["git", "-C", path, "remote", "add", "origin", remote], check=True)
    return path


with tempfile.TemporaryDirectory() as tmp:
    home = os.path.join(tmp, "home")
    a = git_repo(tmp, "a", "git@github.com:Org/A.git")
    b = git_repo(tmp, "b", "https://github.com/org/b.git")
    plan = os.path.join(tmp, "env-plan.md")
    open(plan, "w").write(ENV_PLAN)

    code, out, _ = run(["resolve", "--repos", a, "--home", home])
    check("resolve with no record is none, derives a slug", (code, out["match"], out["derived_slug"]), (0, "none", "github.com--org--a"))

    code, out, _ = run(["write", "github.com--org--a", "--from", plan, "--status", "confirmed", "--repos", a, "--home", home])
    check("write exits 0 and names the member", (code, out["members"]), (0, ["github.com/org/a"]))
    check("write refuses the secret-shaped line", [(r["section"], r["shape"]) for r in out["refused"]], [("1. Services", "assignment")])
    record = os.path.join(home, "topology", "github.com--org--a", "topology.md")
    text = open(record).read()
    check("record exists under <home>/topology/<slug>/", os.path.isfile(record), True)
    check("secret value never written", "abcdef123456789" in text, False)
    check("secret name is written, value-free", "- `DB_PASSWORD`" in text, True)

    code, out, _ = run(["resolve", "--repos", a, b, "--home", home])
    check("superset run resolves to the one record", (code, out["match"], out["records"]), (0, "superset", ["github.com--org--a"]))
    code, out, _ = run(["write", "github.com--org--a", "--from", plan, "--status", "executed", "--repos", a, b, "--home", home])
    check("members are added, never removed", out["members"], ["github.com/org/a", "github.com/org/b"])
    code, out, _ = run(["write", "github.com--org--a", "--from", plan, "--status", "executed", "--repos", a, "--home", home])
    check("a later smaller run keeps both members", out["members"], ["github.com/org/a", "github.com/org/b"])
    check("still one record on disk", len(glob.glob(os.path.join(home, "topology", "*", "topology.md"))), 1)

    code, out, _ = run(["verify", "github.com--org--a", "--repos", a, b, "--home", home])
    check("verify of an unchanged repo keeps status", (code, out["status"], out["mismatched"]), (0, "executed", []))
    open(os.path.join(a, "package.json"), "w").write("{}")
    run(["write", "github.com--org--a", "--from", plan, "--status", "confirmed", "--repos", a, "--home", home])
    open(os.path.join(a, "package.json"), "w").write('{"changed": 1}')
    code, out, _ = run(["verify", "github.com--org--a", "--repos", a, "--home", home])
    check("verify flips a changed fingerprint to unverified", (out["status"], out["mismatched"]), ("unverified", [{"member": "github.com/org/a", "file": "package.json"}]))

    # corrupt record: renamed and reported; resolve skips with a warning
    open(record, "w").write("not a record")
    code, out, _ = run(["resolve", "--repos", a, "--home", home])
    check("corrupt record is skipped by resolve with a warning", (out["match"], len(out["warnings"])), ("none", 1))
    code, out, _ = run(["write", "github.com--org--a", "--from", plan, "--status", "confirmed", "--repos", a, "--home", home])
    check("write renames the corrupt record and reports it", (code, bool(out["corrupt_renamed"]), os.path.isfile(out["corrupt_renamed"] or "")), (0, True, True))

    # usage errors exit 2 with one JSON line
    code, out, err = run(["write", "../evil", "--from", plan, "--status", "confirmed", "--repos", a, "--home", home])
    check("a path-traversal slug exits 2", (code, "refused slug" in out["error"]), (2, True))
    check("no traceback on usage error", "Traceback" in err, False)
    code, out, _ = run(["verify", "nope", "--repos", a, "--home", home])
    check("verify of an unknown slug exits 2", code, 2)
    code, out, _ = run(["resolve"])
    check("missing --repos exits 2", code, 2)
    bare = git_repo(tmp, "bare", None)
    code, out, _ = run(["write", "x", "--from", plan, "--status", "confirmed", "--repos", bare, "--home", home])
    check("a run with no parseable remote cannot be written (exit 2)", code, 2)

    # home precedence: --home > $CRAFTFLOW_QA_HOME
    envhome = os.path.join(tmp, "envhome")
    run(["write", "github.com--org--a", "--from", plan, "--status", "confirmed", "--repos", a], {"CRAFTFLOW_QA_HOME": envhome})
    check("$CRAFTFLOW_QA_HOME is used when --home is absent", os.path.isfile(os.path.join(envhome, "topology", "github.com--org--a", "topology.md")), True)

# a fingerprints map that lacks a listed member must not verify clean
with tempfile.TemporaryDirectory() as tmp:
    home = os.path.join(tmp, "home")
    a = git_repo(tmp, "a", "git@github.com:Org/A.git")
    plan = os.path.join(tmp, "env-plan.md")
    open(plan, "w").write(ENV_PLAN)
    open(os.path.join(a, "package.json"), "w").write("{}")
    run(["write", "github.com--org--a", "--from", plan, "--status", "confirmed", "--repos", a, "--home", home])
    record = os.path.join(home, "topology", "github.com--org--a", "topology.md")
    lines = open(record).read().split("\n")
    first, second = [i for i, line in enumerate(lines) if line.strip() == "---"][:2]
    front = json.loads("\n".join(lines[first + 1:second]))
    front["fingerprints"] = {}
    lines[first + 1:second] = [json.dumps(front, sort_keys=True)]
    open(record, "w").write("\n".join(lines))
    code, out, _ = run(["verify", "github.com--org--a", "--repos", a, "--home", home])
    check(
        "a missing fingerprint entry for a listed member is a mismatch, not a clean verify",
        (code, out["status"], [m["member"] for m in out["mismatched"]]),
        (0, "unverified", ["github.com/org/a"]),
    )

# unreadable files stay inside the contract: skip or mark unverified, never exit 1
sys.path.insert(0, os.path.join(HERE, "..", "..", "scripts"))
T = importlib.import_module("craftflow_qa_topology")


def failing_read(real, needle, method):
    def wrapper(self, *args, **kwargs):
        if needle in str(self):
            raise PermissionError(13, "denied", str(self))
        return real(self, *args, **kwargs)
    wrapper.__name__ = method
    return wrapper


with tempfile.TemporaryDirectory() as tmp:
    home = os.path.join(tmp, "home")
    a = git_repo(tmp, "a", "git@github.com:Org/A.git")
    b = git_repo(tmp, "b", "https://github.com/org/b.git")
    plan = os.path.join(tmp, "env-plan.md")
    open(plan, "w").write(ENV_PLAN)
    open(os.path.join(a, "package.json"), "w").write("{}")
    run(["write", "github.com--org--a", "--from", plan, "--status", "confirmed", "--repos", a, "--home", home])
    run(["write", "github.com--org--b", "--from", plan, "--status", "confirmed", "--repos", b, "--home", home])
    real_text, real_bytes = pathlib.Path.read_text, pathlib.Path.read_bytes
    try:
        pathlib.Path.read_text = failing_read(real_text, "github.com--org--a/topology.md", "read_text")
        records, warnings = T.load_records(pathlib.Path(home))
        check("one unreadable record is skipped, the other still loads", [r["slug"] for r in records], ["github.com--org--b"])
        check("the unreadable record is warned about", len(warnings), 1)
    finally:
        pathlib.Path.read_text = real_text
    try:
        pathlib.Path.read_bytes = failing_read(real_bytes, "package.json", "read_bytes")
        args = argparse.Namespace(slug="github.com--org--a", repos=[a], home=home)
        result = T.cmd_verify(args, pathlib.Path(home))
        check(
            "an unreadable fingerprint file marks the record unverified",
            (result["status"], result["mismatched"]),
            ("unverified", [{"member": "github.com/org/a", "file": "package.json"}]),
        )
        check("hash_candidates skips an unreadable candidate instead of raising", T.hash_candidates(pathlib.Path(a)), {})
        unhashed = []
        T.hash_candidates(pathlib.Path(a), unhashed)
        check("hash_candidates reports the unreadable candidate", unhashed, ["package.json"])
        wargs = argparse.Namespace(slug="github.com--org--a", from_path=plan, corrections=None, template=None, ground_truth=None,
                                   status="confirmed", repos=[a], home=home)
        out = T.cmd_write(wargs, pathlib.Path(home))
        check("write reports an unreadable candidate in unhashed, not silently",
              out["unhashed"], [{"member": "github.com/org/a", "file": "package.json"}])
    finally:
        pathlib.Path.read_bytes = real_bytes
    wargs = argparse.Namespace(slug="github.com--org--a", from_path=plan, corrections=None, template=None, ground_truth=None,
                               status="confirmed", repos=[a], home=home)
    out = T.cmd_write(wargs, pathlib.Path(home))
    check("write with every candidate readable has an empty unhashed list", out["unhashed"], [])
    rec = pathlib.Path(home) / "topology" / "github.com--org--a" / "topology.md"
    before = rec.read_bytes()
    try:
        pathlib.Path.read_text = failing_read(real_text, "github.com--org--a/topology.md", "read_text")
        try:
            T.cmd_write(wargs, pathlib.Path(home))
            refused = None
        except T.UsageError as exc:
            refused = str(exc)
    finally:
        pathlib.Path.read_text = real_text
    check("write refuses (UsageError) on an unreadable existing record", refused is not None and "unreadable" in refused, True)
    check("the unreadable record is untouched and not renamed", (rec.read_bytes() == before, glob.glob(str(rec) + ".corrupt-*")), (True, []))

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("PASS")
