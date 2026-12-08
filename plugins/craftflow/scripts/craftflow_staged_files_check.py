#!/usr/bin/env python3
"""Check the staged files before a commit: nothing junk, nothing unplanned.

Run it after `git add` and before `git commit`. It reads `git diff --cached --name-only` and reports:
  - junk: newly added dependency trees, tool caches and build output (craftflow_junk_paths.py), whether or not the
    repository has a .gitignore (a path HEAD already tracks is never junk);
  - unplanned: staged paths that are not in the planned change set, when one is given with --planned/--planned-file;
  - with --include-untracked, untracked non-ignored junk too (`untracked_junk`), which a later `git add -A` would stage.
    It is reported, never deleted, and --fix leaves it alone.

Exit 0 when clean, 1 when anything is reported, 2 on a usage or git error. --fix unstages every reported staged path
with `git rm --cached` (the working-tree files stay), then checks the index again. Never stage with `git add -A` /
`git add .` and commit blind: stage the planned files by name, then run this.

Usage:
  craftflow_staged_files_check.py [--root DIR] [--planned PATH ...] [--planned-file FILE] [--include-untracked] [--fix]
                                  [--format json|text]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Set

sys.path.insert(0, str(Path(__file__).resolve().parent))
from craftflow_junk_paths import junk_reason


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True)


def _z_paths(root: Path, *args: str) -> List[str]:
    proc = _git(root, *args)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode(errors="replace").strip() or f"git {args[0]} failed")
    return [p for p in proc.stdout.decode("utf-8", errors="surrogateescape").split("\x00") if p]


def staged_paths(root: Path, diff_filter: str = "ACMRT") -> List[str]:
    return _z_paths(root, "diff", "--cached", "--name-only", "-z", "--no-renames", f"--diff-filter={diff_filter}")


def untracked_junk(root: Path) -> List[dict]:
    out = []
    for path in _z_paths(root, "ls-files", "--others", "--exclude-standard", "-z"):
        reason = junk_reason(path)
        if reason:
            out.append({"path": path, "reason": reason})
    return out


def _norm(path: str) -> str:
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.rstrip("/")


def planned_set(planned: List[str], planned_file: Optional[str]) -> Optional[Set[str]]:
    items = list(planned)
    if planned_file:
        items += [ln for ln in Path(planned_file).read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not items:
        return None
    return {_norm(p) for p in items if _norm(p)}


def _is_planned(path: str, planned: Set[str]) -> bool:
    return any(path == p or path.startswith(p + "/") for p in planned)


def check(root: Path, planned: Optional[Set[str]], include_untracked: bool = False) -> dict:
    junk, unplanned = [], []
    staged = staged_paths(root)
    added = set(staged_paths(root, "A"))  # a file the repo already tracks (say under build/) is source, not junk
    for path in staged:
        reason = junk_reason(path) if path in added else None
        if reason:
            junk.append({"path": path, "reason": reason})
        elif planned is not None and not _is_planned(path, planned):
            unplanned.append(path)
    report = {"staged": len(staged), "junk": junk, "unplanned": unplanned, "planned_given": planned is not None}
    report["untracked_junk"] = untracked_junk(root) if include_untracked else []
    return report


def unstage(root: Path, paths: List[str]) -> None:
    for i in range(0, len(paths), 200):
        proc = _git(root, "rm", "--cached", "-q", "--", *paths[i:i + 200])
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode(errors="replace").strip() or "git rm --cached failed")


def _text(report: dict) -> str:
    lines = [f"staged: {report['staged']}"]
    lines += [f"JUNK {j['path']} ({j['reason']})" for j in report["junk"]]
    lines += [f"UNPLANNED {p}" for p in report["unplanned"]]
    lines += [f"UNTRACKED_JUNK {j['path']} ({j['reason']})" for j in report["untracked_junk"]]
    if report.get("fixed"):
        lines.append(f"unstaged {len(report['fixed'])} path(s); working-tree files kept")
    elif report["junk"] or report["unplanned"]:
        lines.append("fix: git rm --cached -q -- <paths above>, or re-run with --fix")
    if report["untracked_junk"]:
        lines.append("untracked junk: never stage it; delete it or add it to .gitignore")
    if report["ok"]:
        lines.append("OK: staged files match the plan and include no junk")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Check staged files for junk and unplanned paths before a commit.")
    ap.add_argument("--root", default=".")
    ap.add_argument("--planned", nargs="+", action="extend", default=[], help="planned repo-relative paths (a directory covers its files)")
    ap.add_argument("--planned-file", help="file with one planned repo-relative path per line")
    ap.add_argument("--include-untracked", action="store_true", help="also report untracked, non-ignored junk")
    ap.add_argument("--fix", action="store_true", help="unstage every reported staged path (git rm --cached)")
    ap.add_argument("--format", choices=("json", "text"), default="text")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        planned = planned_set(args.planned, args.planned_file)
        report = check(root, planned, args.include_untracked)
        bad = [j["path"] for j in report["junk"]] + report["unplanned"]
        clean = not bad
        if args.fix and bad:
            unstage(root, bad)
            report["fixed"] = bad
            after = check(root, planned)
            clean = not after["junk"] and not after["unplanned"]
    except (OSError, RuntimeError) as exc:
        print(f"craftflow_staged_files_check: {exc}", file=sys.stderr)
        return 2
    report["ok"] = clean and not report["untracked_junk"]
    print(json.dumps(report, indent=2) if args.format == "json" else _text(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
