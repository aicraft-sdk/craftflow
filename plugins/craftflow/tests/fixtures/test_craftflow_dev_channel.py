#!/usr/bin/env python3
"""Tests for scripts/craftflow_dev_channel.py (the dev pre-release channel) on throwaway git repos.

stamp:   writes X.Y.Z-dev.N into copies of the real version-bearing files, and the consistency gate accepts the result.
compose: the next dev tip is a fast-forward of the old one, carries the target's tree, and is empty when nothing changed.

Run: python3 tests/fixtures/test_craftflow_dev_channel.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]          # plugins/craftflow
SUBTREE = PLUGIN_ROOT.parents[1]                             # tools/craftflow-plugin
REPO = SUBTREE.parents[1]                                    # ai-craft
SCRIPT = PLUGIN_ROOT / "scripts" / "craftflow_dev_channel.py"
CHECK = PLUGIN_ROOT / "scripts" / "craftflow_version_consistency_check.py"
VERSION_FILES = ["plugins/craftflow/.claude-plugin/plugin.json", "plugins/craftflow/.cursor-plugin/plugin.json",
                 ".claude-plugin/marketplace.json", "plugins/craftflow/.cursor-plugin/marketplace.json",
                 "README.md", "CHANGELOG.md"]

PASS = 0
FAIL = 0


def check(name: str, actual, expected) -> None:
    global PASS, FAIL
    if actual == expected:
        PASS += 1
        print(f"  PASS: {name}")
    else:
        FAIL += 1
        print(f"  FAIL: {name}\n    expected: {expected!r}\n    actual:   {actual!r}")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=fx", "-c", "user.email=fx@example.invalid",
                           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, cwd=cwd)


def make_repo(subjects: list[str]) -> tuple[Path, Path, str]:
    """A repo shaped like ai-craft with copies of the real version files, tagged at the current version."""
    root = Path(tempfile.mkdtemp(prefix="cf-dev-channel-"))
    sub = root / "tools" / "craftflow-plugin"
    for rel in VERSION_FILES:
        (sub / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SUBTREE / rel, sub / rel)
    (root / ".claude-plugin").mkdir()
    shutil.copy2(REPO / ".claude-plugin" / "marketplace.json", root / ".claude-plugin" / "marketplace.json")
    current = json.loads((sub / VERSION_FILES[0]).read_text(encoding="utf-8"))["version"]
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", f"chore(craftflow): release v{current}")
    git(root, "tag", "-a", f"craftflow-v{current}", "-m", "baseline")
    for i, subject in enumerate(subjects):
        (sub / f"NOTE-{i}.txt").write_text(subject + "\n", encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", subject)
    return root, sub, current


def bumped(current: str, level: str) -> str:
    major, minor, patch = (int(x) for x in current.split("."))
    return {"minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[level]


print("[stamp]")
for subjects, level, n in ((["fix(craftflow): a"], "patch", 7), (["feat(craftflow): b"], "minor", 3),
                           (["docs(craftflow): only docs"], "patch", 2)):
    root, sub, current = make_repo(subjects)
    try:
        want = f"{bumped(current, level)}-dev.{n}"
        res = run(str(SCRIPT), "stamp", "--prerelease", str(n), "--subtree-root", str(sub))
        out = json.loads(res.stdout) if res.returncode == 0 else {}
        check(f"{subjects[0]!r} -> {want}", (res.returncode, out.get("version")), (0, want))
        gate = run(str(CHECK), "--subtree-root", str(sub), "--expect-version", want)
        check(f"consistency gate accepts {want}", (gate.returncode, gate.stderr), (0, ""))
    finally:
        shutil.rmtree(root)

root, sub, current = make_repo(["fix(craftflow): a"])
try:
    before = {rel: (sub / rel).read_text(encoding="utf-8") for rel in VERSION_FILES}
    res = run(str(SCRIPT), "stamp", "--prerelease", "1", "--subtree-root", str(sub), "--dry-run")
    check("--dry-run exits 0", res.returncode, 0)
    check("--dry-run writes nothing", {rel: (sub / rel).read_text(encoding="utf-8") for rel in VERSION_FILES}, before)
    check("--prerelease 0 is refused", run(str(SCRIPT), "stamp", "--prerelease", "0", "--subtree-root",
                                           str(sub)).returncode, 3)
finally:
    shutil.rmtree(root)

print("[compose]")
repo = Path(tempfile.mkdtemp(prefix="cf-dev-compose-"))
try:
    git(repo, "init", "-q")
    (repo / "f.txt").write_text("stable 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "stable 1")
    stable1 = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "--orphan", "pr")
    (repo / "f.txt").write_text("pr build\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "unrelated split history")
    pr_build = git(repo, "rev-parse", "HEAD")

    def compose(target: str, dev: str = "") -> str:
        res = run(str(SCRIPT), "compose", "--repo", str(repo), "--target", target, "--dev", dev, "--message", "dev")
        return res.stdout.strip() if res.returncode == 0 else f"rc={res.returncode} {res.stderr}"

    check("no dev branch yet: the target itself", compose(stable1), stable1)
    tip = compose(pr_build, stable1)
    check("new tip carries the target's tree", git(repo, "rev-parse", f"{tip}^{{tree}}"),
          git(repo, "rev-parse", f"{pr_build}^{{tree}}"))
    check("new tip's first parent is the old dev tip", git(repo, "rev-parse", f"{tip}^1"), stable1)
    check("new tip's second parent is the target", git(repo, "rev-parse", f"{tip}^2"), pr_build)
    ff = subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", stable1, tip]).returncode
    check("old dev tip is an ancestor (push is a fast-forward)", ff, 0)
    check("same tree as dev: nothing to publish", compose(pr_build, tip), "")
    back = compose(stable1, tip)
    check("back to stable is again a fast-forward commit", git(repo, "rev-parse", f"{back}^1"), tip)
finally:
    shutil.rmtree(repo)

print(f"\n{'=' * 40}\nResults: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
