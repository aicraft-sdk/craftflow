#!/usr/bin/env python3
"""craftflow_state_exclude.py keeps Craftflow's scratch out of `git status` through .git/info/exclude.

Bench 2026-12-09: 14 of 40 Craftflow final reports warned about an untracked `.craftflow/` folder and the judge
scored that as noise. The exclude is local, added once, and never hides versioned project state.

Run: python3 tests/fixtures/test_craftflow_state_exclude.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "craftflow_state_exclude.py"
FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f" :: {detail}"))
    if not ok:
        FAILS.append(name)


def run_hook(root: Path, stdin: str = "{}") -> int:
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
    return subprocess.run([sys.executable, str(SCRIPT)], input=stdin, text=True, env=env, capture_output=True).returncode


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        git(root, "init", "-q")
        check("exits 0", run_hook(root) == 0)
        check("second run exits 0", run_hook(root) == 0)
        for rel, body in {
            "workflows/wf-1/w.json": "{}", "activeContext.md": "x", "project/progress.md": "x", "project/decisions.json": "{}",
        }.items():
            f = root / ".craftflow/state" / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(body)
        status = git(root, "status", "--porcelain", "-uall")
        text = (root / ".git/info/exclude").read_text()
        check("one block only", text.count("craftflow transient state") == 1, text)
        check("workflow state hidden", "workflows" not in status and "activeContext" not in status, status)
        check("project memory scratch hidden", "progress.md" not in status, status)
        check("versioned project json still visible", "decisions.json" in status, status)
        check("a malformed payload still exits 0", run_hook(root, "not json") == 0)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        git(root, "init", "-q")
        run_hook(root)
        names = ("activeContext.md", "patterns.md", "progress.md")
        files = {n: root / ".craftflow/state/project" / n for n in names}
        check("fresh project: the three memory files are seeded", all(f.is_file() for f in files.values()))
        check("seeded file carries its required headings", "## Session Settings" in files["activeContext.md"].read_text()
              and "## Common Gotchas" in files["patterns.md"].read_text() and "## Verification" in files["progress.md"].read_text())
        files["patterns.md"].write_text("# mine\n")
        run_hook(root)
        check("a second run never overwrites", files["patterns.md"].read_text() == "# mine\n")
        check("seeded memory stays out of git status", ".craftflow" not in git(root, "status", "--porcelain", "-uall"))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".craftflow/state").mkdir(parents=True)
        (root / ".craftflow/state/activeContext.md").write_text("# legacy\n")
        run_hook(root)
        check("legacy root-flat memory: no seeding over it", not (root / ".craftflow/state/project").exists())
    with tempfile.TemporaryDirectory() as tmp:
        check("no git repo: exits 0, creates no .git", run_hook(Path(tmp)) == 0 and not (Path(tmp) / ".git").exists())
    hooks = json.loads((SCRIPT.parents[1] / "hooks" / "hooks.json").read_text())["hooks"]["SessionStart"]
    check("registered on SessionStart", any("craftflow_state_exclude.py" in h["command"] for e in hooks for h in e["hooks"]))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
