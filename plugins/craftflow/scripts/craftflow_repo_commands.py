#!/usr/bin/env python3
"""Detect a repository's own test, build, lint and typecheck commands.

Agents (integration-verifier, component-builder, bug-investigator) run checks with the commands this prints and never
assume a tool: no `npx vitest run`, `npx jest` or `npm run build` unless the repository itself defines it. A kind with
no command is skipped and reported as SKIPPED, never replaced by a guessed tool.

Sources, first hit wins per kind: package.json scripts (package manager from `packageManager` or the lockfile), a
Makefile target, Python config (pytest / ruff / mypy), Cargo.toml, go.mod. CI workflow `run:` lines are returned as
`ci_hints` only; they never fill a command.

Usage:
  craftflow_repo_commands.py [--root DIR]               JSON for every kind
  craftflow_repo_commands.py [--root DIR] --kind test   the command on stdout (exit 0), or SKIPPED on stderr (exit 3)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

KINDS = ("test", "build", "lint", "typecheck")
SCRIPT_NAMES = {
    "test": ("test",),
    "build": ("build",),
    "lint": ("lint",),
    "typecheck": ("typecheck", "type-check", "check-types", "tsc"),
}
MAKE_TARGETS = {"test": ("test",), "build": ("build",), "lint": ("lint",), "typecheck": ("typecheck", "type-check")}
LOCKFILES = (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"), ("bun.lock", "bun"))
NPM_PLACEHOLDER = "no test specified"

Entry = Optional[Dict[str, str]]


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def package_manager(root: Path, pkg: dict) -> str:
    declared = pkg.get("packageManager")
    if isinstance(declared, str):
        name = declared.split("@", 1)[0].strip()
        if name in ("npm", "pnpm", "yarn", "bun"):
            return name
    for lock, name in LOCKFILES:
        if (root / lock).exists():
            return name
    return "npm"


def run_form(pm: str, script: str) -> str:
    if pm == "bun":
        return f"bun run {script}"
    if script == "test":
        return f"{pm} test"
    return f"yarn {script}" if pm == "yarn" else f"{pm} run {script}"


def from_package_json(kind: str, pkg: dict, pm: str) -> Entry:
    scripts = pkg.get("scripts")
    if not isinstance(scripts, dict):
        return None
    for name in SCRIPT_NAMES[kind]:
        body = scripts.get(name)
        if not isinstance(body, str) or not body.strip():
            continue
        if kind == "test" and NPM_PLACEHOLDER in body.lower():
            continue
        return {"command": run_form(pm, name), "source": f"package.json scripts.{name}"}
    return None


def from_makefile(root: Path, kind: str) -> Entry:
    for name in ("GNUmakefile", "makefile", "Makefile"):
        text = _read(root / name)
        if not text:
            continue
        for target in MAKE_TARGETS[kind]:
            if re.search(rf"^{re.escape(target)}\s*:(?!=)", text, re.MULTILINE):
                return {"command": f"make {target}", "source": f"{name} target {target}"}
    return None


def from_python(root: Path, kind: str) -> Entry:
    pyproject = _read(root / "pyproject.toml")
    if kind == "test":
        if "[tool.pytest" in pyproject:
            return {"command": "python -m pytest", "source": "pyproject.toml [tool.pytest]"}
        if (root / "pytest.ini").exists():
            return {"command": "python -m pytest", "source": "pytest.ini"}
        if "[pytest]" in _read(root / "tox.ini"):
            return {"command": "python -m pytest", "source": "tox.ini [pytest]"}
        if "[tool:pytest]" in _read(root / "setup.cfg"):
            return {"command": "python -m pytest", "source": "setup.cfg [tool:pytest]"}
    if kind == "lint" and ("[tool.ruff" in pyproject or (root / "ruff.toml").exists()):
        return {"command": "ruff check .", "source": "ruff config"}
    if kind == "typecheck" and ("[tool.mypy" in pyproject or (root / "mypy.ini").exists()):
        return {"command": "mypy .", "source": "mypy config"}
    return None


def from_toolchain(root: Path, kind: str) -> Entry:
    if (root / "Cargo.toml").exists():
        cmd = {"test": "cargo test", "build": "cargo build", "lint": "cargo clippy"}.get(kind)
        if cmd:
            return {"command": cmd, "source": "Cargo.toml"}
    if (root / "go.mod").exists():
        cmd = {"test": "go test ./...", "build": "go build ./...", "lint": "go vet ./..."}.get(kind)
        if cmd:
            return {"command": cmd, "source": "go.mod"}
    return None


def ci_hints(root: Path, cap: int = 20) -> List[str]:
    hints: List[str] = []
    wf_dir = root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return hints
    for wf in sorted(wf_dir.iterdir()):
        if wf.suffix not in (".yml", ".yaml"):
            continue
        for line in _read(wf).splitlines():
            m = re.match(r"^\s*(?:-\s*)?run:\s*(.+?)\s*$", line)
            if not m or m.group(1)[:1] in ("|", ">"):
                continue
            value = m.group(1)
            if re.search(r"test|build|lint|check", value, re.IGNORECASE) and value not in hints:
                hints.append(value)
                if len(hints) >= cap:
                    return hints
    return hints


def detect(root: Path) -> dict:
    pkg: dict = {}
    pkg_path = root / "package.json"
    has_pkg = pkg_path.is_file()
    if has_pkg:
        try:
            loaded = json.loads(_read(pkg_path))
            pkg = loaded if isinstance(loaded, dict) else {}
        except ValueError:
            pkg = {}
    pm = package_manager(root, pkg) if has_pkg else None
    commands: Dict[str, Entry] = {}
    for kind in KINDS:
        entry = from_package_json(kind, pkg, pm) if pm else None
        commands[kind] = entry or from_makefile(root, kind) or from_python(root, kind) or from_toolchain(root, kind)
    return {
        "root": str(root),
        "package_manager": pm,
        "commands": commands,
        "skipped": [k for k in KINDS if commands[k] is None],
        "ci_hints": ci_hints(root),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Detect a repository's own test, build, lint and typecheck commands.")
    parser.add_argument("--root", default=".")
    parser.add_argument("--kind", choices=KINDS)
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    result = detect(root.resolve())
    if not args.kind:
        print(json.dumps(result, indent=2))
        return 0
    entry = result["commands"][args.kind]
    if entry is None:
        print(f"SKIPPED: no {args.kind} command found in this repository", file=sys.stderr)
        return 3
    print(entry["command"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
