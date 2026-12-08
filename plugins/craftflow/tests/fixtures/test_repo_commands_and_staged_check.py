#!/usr/bin/env python3
"""Tests for repo command detection, the staged-files check and the copy fallback's junk skip.

Regression for a Thaamiru evaluation run: the verifier ran `npx vitest run` and `npm run build` on a repo whose tests
run on `node --test` and whose package.json has no build script; vitest left caches under node_modules, the repo had
no .gitignore, and nine cache files were committed. Commands must come from the repo, a missing one is SKIPPED, and
junk never reaches the index or the main tree.

Run: python3 tests/fixtures/test_repo_commands_and_staged_check.py
"""
from __future__ import annotations

import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN / "scripts"
sys.path.insert(0, str(SCRIPTS))

jp = importlib.import_module("craftflow_junk_paths")
rc = importlib.import_module("craftflow_repo_commands")
cf = importlib.import_module("craftflow_worktree_copy_fallback")

REPO_COMMANDS = SCRIPTS / "craftflow_repo_commands.py"
STAGED_CHECK = SCRIPTS / "craftflow_staged_files_check.py"

_passes = 0
_errors: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
        print(f"  PASS: {name}")
    else:
        _errors.append(f"FAIL [{name}]: {detail}")
        print(f"  FAIL: {name}: {detail}")


def write(path: Path, text: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


def init_repo(root: Path) -> None:
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@t.com")
    git(root, "config", "user.name", "t")
    git(root, "config", "commit.gpgsign", "false")
    write(root / "README.md", "base\n")
    git(root, "add", "README.md")
    git(root, "commit", "-q", "-m", "base")


def cli(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True)


def cmd(result: dict, kind: str) -> "str | None":
    entry = result["commands"][kind]
    return entry["command"] if entry else None


def test_node_test_repo() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root / "package.json", '{"name":"t","type":"module","scripts":{"test":"node --test"}}')
        res = rc.detect(root)
        check("node --test repo: test is npm test", cmd(res, "test") == "npm test", str(res["commands"]))
        check("node --test repo: source is scripts.test", res["commands"]["test"]["source"] == "package.json scripts.test")
        check("node --test repo: no build command", res["commands"]["build"] is None)
        check("node --test repo: build reported skipped", "build" in res["skipped"], str(res["skipped"]))
        dumped = json.dumps(res["commands"])
        check("node --test repo: never vitest or npm run build", "vitest" not in dumped and "npm run build" not in dumped)
        proc = cli(REPO_COMMANDS, "--root", tmp, "--kind", "build")
        check("CLI --kind build exits 3 with SKIPPED", proc.returncode == 3 and "SKIPPED" in proc.stderr,
              f"rc={proc.returncode} err={proc.stderr!r}")
        check("CLI --kind build prints nothing on stdout", proc.stdout == "")
        proc = cli(REPO_COMMANDS, "--root", tmp, "--kind", "test")
        check("CLI --kind test prints npm test", proc.returncode == 0 and proc.stdout.strip() == "npm test", proc.stdout)


def test_detection_sources() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root / "package.json", '{"scripts":{"test":"echo \\"Error: no test specified\\" && exit 1"}}')
        check("npm placeholder test script is ignored", rc.detect(root)["commands"]["test"] is None)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root / "pnpm-lock.yaml", "")
        write(root / "package.json", '{"scripts":{"build":"tsc","typecheck":"tsc --noEmit"}}')
        res = rc.detect(root)
        check("pnpm from lockfile", res["package_manager"] == "pnpm")
        check("pnpm build", cmd(res, "build") == "pnpm run build", str(cmd(res, "build")))
        check("pnpm typecheck", cmd(res, "typecheck") == "pnpm run typecheck", str(cmd(res, "typecheck")))
        check("no test script means no test command", res["commands"]["test"] is None)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root / "package.json", '{"packageManager":"yarn@4.1.0","scripts":{"test":"node --test","lint":"eslint ."}}')
        res = rc.detect(root)
        check("yarn from packageManager: test", cmd(res, "test") == "yarn test", str(cmd(res, "test")))
        check("yarn lint", cmd(res, "lint") == "yarn lint", str(cmd(res, "lint")))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root / "Makefile", "VAR := 1\ntest:\n\tgo test ./...\n")
        write(root / "go.mod", "module t\n")
        res = rc.detect(root)
        check("Makefile target wins over go.mod", cmd(res, "test") == "make test", str(cmd(res, "test")))
        check("go.mod fills build", cmd(res, "build") == "go build ./...", str(cmd(res, "build")))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root / "pyproject.toml", "[tool.pytest.ini_options]\n\n[tool.ruff]\nline-length = 120\n")
        res = rc.detect(root)
        check("pytest from pyproject", cmd(res, "test") == "python -m pytest")
        check("ruff from pyproject", cmd(res, "lint") == "ruff check .")
        check("python has no build", res["commands"]["build"] is None)
    with tempfile.TemporaryDirectory() as tmp:
        res = rc.detect(Path(tmp))
        check("empty repo: every kind skipped", res["skipped"] == ["test", "build", "lint", "typecheck"], str(res))
        check("empty repo: no package manager", res["package_manager"] is None)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root / ".github/workflows/ci.yml", "jobs:\n  t:\n    steps:\n      - run: npm test\n        run: |\n")
        res = rc.detect(root)
        check("CI run lines are hints only", res["ci_hints"] == ["npm test"], str(res["ci_hints"]))
        check("CI hints never fill a command", res["commands"]["test"] is None)


def test_junk_paths() -> None:
    for path in ("node_modules/.vite/vitest/results.json", "node_modules\\x.js", "pkg/__pycache__/a.pyc",
                 ".eslintcache", "dist/index.js", "app/.next/cache/x"):
        check(f"junk: {path}", jp.is_junk(path))
    for path in ("src/build.ts", "docs/coverage.md", "index.js", "src/dist.ts", "build"):
        check(f"not junk: {path}", not jp.is_junk(path))


def test_staged_check() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        init_repo(root)
        write(root / "src/add.js")
        write(root / "test/add.test.js")
        for i in range(9):
            write(root / f"node_modules/.vite/vitest/f{i}.json", "{}\n")
        git(root, "add", "-A")
        planned = ["--planned", "src/add.js", "--planned", "test/add.test.js"]
        proc = cli(STAGED_CHECK, "--root", tmp, *planned, "--format", "json")
        data = json.loads(proc.stdout)
        check("nine staged cache files are refused", proc.returncode == 1 and len(data["junk"]) == 9, proc.stdout)
        check("planned files are not flagged", data["unplanned"] == [], str(data["unplanned"]))
        write(root / "notes.txt")
        git(root, "add", "notes.txt")
        data = json.loads(cli(STAGED_CHECK, "--root", tmp, *planned, "--format", "json").stdout)
        check("an unplanned staged file is flagged", data["unplanned"] == ["notes.txt"], str(data["unplanned"]))
        proc = cli(STAGED_CHECK, "--root", tmp, *planned, "--fix", "--format", "json")
        check("--fix exits 0", proc.returncode == 0, proc.stdout + proc.stderr)
        staged = sorted(git(root, "diff", "--cached", "--name-only").stdout.split())
        check("--fix leaves only the planned files staged", staged == ["src/add.js", "test/add.test.js"], str(staged))
        check("--fix keeps the working-tree files", (root / "node_modules/.vite/vitest/f0.json").exists())
        proc = cli(STAGED_CHECK, "--root", tmp, "--format", "json")
        check("no plan given: planned files pass", proc.returncode == 0, proc.stdout)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        init_repo(root)
        write(root / "build/release.sh", "echo v1\n")
        git(root, "add", "build/release.sh")
        git(root, "commit", "-q", "-m", "tracked build script")
        write(root / "build/release.sh", "echo v2\n")
        git(root, "add", "build/release.sh")
        proc = cli(STAGED_CHECK, "--root", tmp, "--format", "json")
        check("an already tracked file under build/ is not junk", proc.returncode == 0, proc.stdout)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        init_repo(root)
        write(root / "node_modules/a.js")
        check("untracked junk ignored by default", cli(STAGED_CHECK, "--root", tmp).returncode == 0)
        proc = cli(STAGED_CHECK, "--root", tmp, "--include-untracked", "--format", "json")
        data = json.loads(proc.stdout)
        check("--include-untracked reports untracked junk", proc.returncode == 1 and len(data["untracked_junk"]) == 1,
              proc.stdout)
        write(root / ".gitignore", "node_modules/\n")
        check("ignored junk is not reported", cli(STAGED_CHECK, "--root", tmp, "--include-untracked").returncode == 0)


def test_copy_fallback_skips_junk() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "main"
        root.mkdir()
        init_repo(root)
        wt = Path(tmp) / "wt"
        git(root, "worktree", "add", "-q", str(wt), "-b", "wf")
        write(wt / "new.js")
        write(wt / "node_modules/.vite/x.json", "{}\n")
        applied = cf.apply_copy_fallback(str(wt), str(root))
        check("copy fallback copies source", ("copied", "new.js") in applied and (root / "new.js").exists(), str(applied))
        check("copy fallback skips junk", ("skipped_junk", "node_modules/.vite/x.json") in applied, str(applied))
        check("junk never lands in the main tree", not (root / "node_modules").exists())


if __name__ == "__main__":
    test_node_test_repo()
    test_detection_sources()
    test_junk_paths()
    test_staged_check()
    test_copy_fallback_skips_junk()
    print(f"\nResults: {_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    sys.exit(1 if _errors else 0)
