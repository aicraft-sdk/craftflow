#!/usr/bin/env python3
"""Dev (pre-release) channel helpers for .github/workflows/publish-craftflow-dev.yml.

The craftflow mirror has two branches: `main` (stable, what every user gets) and `dev` (pre-release builds that only
testers who installed with `--channel dev` get). Nothing here ever touches ai-craft main or the mirror's main.

  stamp    writes a pre-release version, X.Y.Z-dev.N, into the version-bearing files of this checkout (X.Y.Z is the
           next stable version from the conventional commits since the last craftflow-v* tag; a patch bump when none
           is due, because a dev build always needs a new version for Claude Code to pick it up). Used only on a
           throwaway commit inside the dev workflow.
  compose  builds the next tip of the mirror's dev branch: a commit with the target's tree whose first parent is the
           current dev tip, so the push is always a plain fast-forward and dev history is never rewritten. Prints
           nothing when dev already has the target's tree.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
vb = importlib.import_module("craftflow_version_bump")

SUBTREE_ROOT_DEFAULT = Path(__file__).resolve().parents[3]  # tools/craftflow-plugin


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def cmd_stamp(args: argparse.Namespace) -> int:
    if args.prerelease < 1:
        print("ERROR: --prerelease must be 1 or more.", file=sys.stderr)
        return 3
    subtree_root = args.subtree_root.resolve()
    repo_root = Path(_git(subtree_root, "rev-parse", "--show-toplevel"))
    try:
        base_ref = vb.resolve_base_ref(repo_root, args.since)
    except vb.BaselineTagNotFoundError:
        return 2
    commits = vb.read_commit_range(repo_root, base_ref, vb._derive_prefix(repo_root, subtree_root))
    levels = [vb.classify_subject(c.get("subject", ""), c.get("body", "")) for c in commits]
    levels = [lv for lv in levels if lv]
    bump = vb.max_bump(levels) or "patch"
    current = vb._read_current_version(subtree_root)
    version = f"{vb.next_version(current, bump)}-dev.{args.prerelease}"
    if not args.dry_run:
        section = vb.render_changelog_section(version, dt.date.today().isoformat(), vb.group_commits(commits))
        vb.write_all(subtree_root, version, section)
    print(json.dumps({"schema": "craftflow-dev-stamp/1", "current_version": current, "bump": bump,
                      "version": version, "applied": not args.dry_run}))
    return 0


def cmd_compose(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    target = _git(repo, "rev-parse", "--verify", f"{args.target}^{{commit}}")
    if not args.dev:
        print(target)
        return 0
    dev = _git(repo, "rev-parse", "--verify", f"{args.dev}^{{commit}}")
    if _git(repo, "rev-parse", f"{dev}^{{tree}}") == _git(repo, "rev-parse", f"{target}^{{tree}}"):
        return 0
    print(_git(repo, "commit-tree", f"{target}^{{tree}}", "-p", dev, "-p", target, "-m", args.message))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Craftflow dev channel helpers (see the module docstring).")
    sub = parser.add_subparsers(dest="command", required=True)
    stamp = sub.add_parser("stamp", help="write version X.Y.Z-dev.N into the version-bearing files")
    stamp.add_argument("--prerelease", type=int, required=True, metavar="N")
    stamp.add_argument("--subtree-root", type=Path, default=SUBTREE_ROOT_DEFAULT)
    stamp.add_argument("--since", default=None, help="base ref (default: the latest craftflow-v* tag)")
    stamp.add_argument("--dry-run", action="store_true")
    compose = sub.add_parser("compose", help="print the next dev tip (empty when dev already matches)")
    compose.add_argument("--target", required=True, help="commit whose tree dev should carry")
    compose.add_argument("--dev", default="", help="current dev tip; empty when the branch does not exist yet")
    compose.add_argument("--message", required=True)
    compose.add_argument("--repo", default=".")
    args = parser.parse_args(argv)
    return cmd_stamp(args) if args.command == "stamp" else cmd_compose(args)


if __name__ == "__main__":
    raise SystemExit(main())
