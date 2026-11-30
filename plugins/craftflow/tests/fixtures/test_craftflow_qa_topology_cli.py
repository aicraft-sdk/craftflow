#!/usr/bin/env python3
"""CLI tests for craftflow_qa_topology.py against temp git repos and a temp --home.

    python3 tests/fixtures/test_craftflow_qa_topology_cli.py
"""
import glob
import json
import os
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

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("PASS")
