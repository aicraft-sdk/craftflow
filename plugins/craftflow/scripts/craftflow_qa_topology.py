#!/usr/bin/env python3
"""Resolve, verify and write the QA route's machine-local topology record.

<!-- Adapted from cc10x (MIT) @36c7b06 -->

A system's topology (services, wiring, startup order, data stores, gotchas) is
the same on every QA run against it. One record per system is kept at

    <home>/topology/<slug>/topology.md

where <home> is `--home`, else `$CRAFTFLOW_QA_HOME`, else `~/.craftflow/qa`, and
<slug> is minted from the system's git remotes by `derive_slug`.

Subcommands (every one writes one JSON object to stdout):

    resolve --repos <path>... [--home DIR]
    verify <slug> --repos <path>... [--home DIR]
    write <slug> --from <env-plan.md> [--corrections <setup.md>]
          --status confirmed|executed --repos <path>... [--ground-truth NAME]
          [--home DIR] [--template PATH]

Exit codes: 0 on a result (`none` is a result), 2 on a usage error (a bad slug,
a write whose run has no parseable remote), 1 on an unexpected failure (one JSON
line `{"error": ...}`, no traceback).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from craftflow_qa_topology_core import (
    ENV_PLAN_SLICES, SECTION_TITLES, SETUP_CORRECTIONS, SETUP_FACTS, VALID_STATUSES,
    _copy, _rewrite_front, _slice, derive_slug, gotchas_from_setup, merge_gotchas,
    merge_members, normalise_remote, parse_front_block, record_sections, render_record,
    resolve, secret_names, validate_slug,
)

TEMPLATE_DEFAULT = Path(__file__).resolve().parent.parent / "templates" / "qa-topology.template.md"
GIT_TIMEOUT_SECONDS = 30
GROUND_TRUTH_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,120}")
# Marks a scan_repos warning for a --repos entry that produced no member.
NO_MEMBER_MARK = ": no member — "

FINGERPRINT_CANDIDATES = (
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
    "Tiltfile",
    "skaffold.yaml",
    "Procfile",
    "Makefile",
    "Dockerfile",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "poetry.lock",
    "requirements.txt",
    "go.sum",
    "Cargo.lock",
)


class UsageError(Exception):
    """A request the CLI refuses: exit 2."""


# ------------------------------------------------------------- impure edges


def resolve_home(flag: str | None) -> Path:
    """`--home` > `$CRAFTFLOW_QA_HOME` > `~/.craftflow/qa`."""
    chosen = flag or os.environ.get("CRAFTFLOW_QA_HOME") or "~/.craftflow/qa"
    return Path(os.path.abspath(os.path.expanduser(chosen)))


def record_path(home: Path, slug: str) -> Path:
    return home / "topology" / slug / "topology.md"


def _git_remotes(repo: str) -> tuple[dict[str, str], str | None]:
    """`{remote name: fetch URL}` for a repository, or ({}, why it failed)."""
    # GIT_* from a calling hook (GIT_DIR above all) would redirect `-C`.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        result = subprocess.run(
            ["git", "-C", repo, "remote", "-v"],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {}, f"git did not run ({type(exc).__name__})"
    if result.returncode != 0:
        return {}, "not a git repository (git remote -v failed)"
    remotes: dict[str, str] = {}
    for line in result.stdout.splitlines():
        name, _, rest = line.partition("\t")
        url, _, kind = rest.rpartition(" ")
        if kind == "(fetch)":
            remotes[name] = url
    if not remotes:
        return {}, "no git remote"
    return remotes, None


def scan_repos(repos: list[str]) -> tuple[dict[str, list[str]], list[str], dict[str, Path]]:
    """Run members from the repos' remotes: (run_members, warnings, member -> repo).

    A repo's member is its `origin` remote, else its first remote by name;
    its other remotes are aliases. A repo that produces no member is warned
    with NO_MEMBER_MARK; a partial parse is warned without it. Remote URLs
    are never echoed in a warning: one may carry credentials.
    """
    run_members: dict[str, list[str]] = {}
    warnings: list[str] = []
    member_repo: dict[str, Path] = {}
    for repo in repos:
        remotes, why = _git_remotes(repo)
        if why:
            warnings.append(f"{repo}{NO_MEMBER_MARK}{why}")
            continue
        parsed = {name: normalise_remote(url) for name, url in remotes.items()}
        good = {name: member for name, member in parsed.items() if member}
        bad = sorted(name for name, member in parsed.items() if not member)
        unparsed = f"remote(s) {', '.join(bad)} did not parse as host/org/repo"
        if not good:
            warnings.append(f"{repo}{NO_MEMBER_MARK}{unparsed}")
            continue
        if bad:
            # Partial parse: the repo still produces its member; unmarked.
            warnings.append(f"{repo}: {unparsed}")
        member = good["origin"] if "origin" in good else good[sorted(good)[0]]
        aliases = {m for m in good.values() if m != member} | set(run_members.get(member, []))
        run_members[member] = sorted(aliases)
        member_repo[member] = Path(repo)
    return run_members, warnings, member_repo


def _valid_front(front: dict | None) -> bool:
    if front is None:
        return False
    lists_ok = all(isinstance(front.get(k), list) and all(isinstance(v, str) for v in front[k]) for k in ("members", "aliases"))
    return (
        lists_ok
        and isinstance(front.get("fingerprints"), dict)
        and front.get("status") in VALID_STATUSES
        and isinstance(front.get("slug"), str)
        and validate_slug(front["slug"])
    )


def read_front(path: Path) -> dict | None:
    """The record's front block; None means corrupt (decode or shape). OSError propagates: unreadable is not corrupt."""
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None
    front = parse_front_block(text)
    return front if _valid_front(front) else None


def load_records(home: Path) -> tuple[list[dict], list[str]]:
    """Every parseable record under the home (resolve only); unparseable ones warned."""
    base = home / "topology"
    records: list[dict] = []
    warnings: list[str] = []
    if not base.is_dir():
        return records, warnings
    for entry in sorted(base.iterdir()):
        path = entry / "topology.md"
        if not validate_slug(entry.name) or not path.is_file():
            continue
        try:
            front = read_front(path)
        except OSError as exc:
            warnings.append(f"{path}: unreadable ({type(exc).__name__}); skipped")
            continue
        if front is None:
            warnings.append(f"{path}: unparseable front block; treated as absent")
            continue
        records.append({"slug": entry.name, "members": front["members"], "aliases": front["aliases"]})
    return records, warnings


def hash_candidates(repo: Path, unhashed: list[str] | None = None) -> dict[str, str]:
    """Digest of each fingerprint candidate present in the repo; unreadable ones are named in `unhashed`."""
    out: dict[str, str] = {}
    for name in FINGERPRINT_CANDIDATES:
        digest, unreadable = _hash_file(repo / name)
        if digest is not None:
            out[name] = digest
        elif unreadable and unhashed is not None:
            unhashed.append(name)
    return out


def _hash_file(path: Path) -> tuple[str | None, bool]:
    """(SHA-256 or None, unreadable): an absent file is (None, False), an unreadable one (None, True)."""
    try:
        if not path.is_file():
            return None, False
        return hashlib.sha256(path.read_bytes()).hexdigest(), False
    except OSError:
        return None, True


def _atomic_write(path: Path, text: str) -> None:
    """Owner-only, via a fresh temp file: mkstemp never follows a planted symlink, and two writers never share one."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _rename_corrupt(path: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = path.with_name(f"{path.name}.corrupt-{stamp}")
    n = 2
    while target.exists():
        target = path.with_name(f"{path.name}.corrupt-{stamp}-{n}")
        n += 1
    os.replace(path, target)
    return target


def _has_heading(lines: list[str], *patterns: re.Pattern[str]) -> bool:
    """True when any line is matched by any of the patterns."""
    return any(pattern.match(line) for line in lines for pattern in patterns)


def _probe_template(template_text: str, slug: str) -> None:
    """Refuse a template whose render does not round-trip the front block and headings."""
    front = {
        "aliases": [],
        "fingerprints": {},
        "ground_truth": "local",
        "members": [],
        "slug": slug,
        "status": "confirmed",
        "updated_at": "1970-01-01T00:00:00Z",
        "written_by": "wf",
    }
    rendered = render_record(template_text, front, {})
    if parse_front_block(rendered) != front or not all(
        f"## {title}" in rendered for title in SECTION_TITLES.values()
    ):
        raise UsageError("--template lacks placeholders")


def _require_slug(slug: str) -> str:
    if not validate_slug(slug):
        raise UsageError(f"refused slug {slug!r}: it must match [a-z0-9][a-z0-9._-]* without '..'")
    return slug


def _require_file(value: str, flag: str) -> Path:
    path = Path(value)
    if not path.is_file():
        raise UsageError(f"{flag} {value}: not a file")
    return path


# ---------------------------------------------------------------- commands


def cmd_resolve(args: argparse.Namespace, home: Path) -> dict:
    run_members, warnings, _ = scan_repos(args.repos)
    records, record_warnings = load_records(home)
    result = resolve(run_members, records)
    related = set(result["records"])
    unrelated = {record["slug"] for record in records if record["slug"] not in related}
    try:
        derived: str | None = derive_slug(run_members, unrelated)
    except ValueError:
        derived = None
    return {
        "match": result["match"],
        "records": result["records"],
        "run_members": run_members,
        "home": str(home),
        "derived_slug": derived,
        "warnings": warnings + record_warnings,
    }


def cmd_verify(args: argparse.Namespace, home: Path) -> dict:
    slug = _require_slug(args.slug)
    path = record_path(home, slug)
    try:
        front = read_front(path) if path.is_file() else None
    except OSError as exc:
        raise UsageError(f"record for slug {slug!r} is unreadable ({type(exc).__name__})") from exc
    if front is None:
        raise UsageError(f"no parseable record for slug {slug!r} under {home}")
    run_members, warnings, member_repo = scan_repos(args.repos)
    lookup: dict[str, Path] = {}
    for member, aliases in run_members.items():
        for name in [member] + aliases:
            lookup.setdefault(name, member_repo[member])
    mismatched: list[dict] = []
    missing: list[str] = []
    for member in front["members"]:
        repo = lookup.get(member)
        if repo is None:
            missing.append(member)
            continue
        recorded = front["fingerprints"].get(member)
        if not isinstance(recorded, dict):
            # No entry for a listed member (tampered or truncated record): nothing
            # was ever pinned for it, so it cannot count as verified.
            mismatched.append({"member": member, "file": None})
            continue
        for rel in sorted(recorded):
            # Only candidate names are ever hashed: a record cannot point the
            # verifier at an arbitrary path.
            now = _hash_file(repo / rel)[0] if rel in FINGERPRINT_CANDIDATES else None
            if now != recorded[rel]:
                mismatched.append({"member": member, "file": rel})
    status = front.get("status")
    # A bare missing_repo (a partial run) never flips; a --repos entry that
    # produced no member (a NO_MEMBER_MARK warning) does: nothing it named was
    # hashed. A partly parsed remote still hashed its member, so it does not.
    if mismatched or any(NO_MEMBER_MARK in w for w in warnings):
        status = "unverified"
        front["status"] = status
        _atomic_write(path, _rewrite_front(path.read_text(encoding="utf-8"), front))
    return {
        "slug": slug,
        "status": status,
        "mismatched": mismatched,
        "missing_repo": sorted(missing),
        "warnings": warnings,
    }


def cmd_write(args: argparse.Namespace, home: Path) -> dict:
    slug = _require_slug(args.slug)
    env_plan = _require_file(args.from_path, "--from")
    setup = _require_file(args.corrections, "--corrections") if args.corrections else None
    template = _require_file(args.template, "--template") if args.template else TEMPLATE_DEFAULT
    if args.ground_truth is not None and not GROUND_TRUTH_NAME.fullmatch(args.ground_truth):
        raise UsageError(f"refused --ground-truth {args.ground_truth!r}")
    run_members, warnings, member_repo = scan_repos(args.repos)
    no_member = [w for w in warnings if NO_MEMBER_MARK in w]
    if no_member:
        raise UsageError("a --repos entry produced no member: " + "; ".join(no_member))
    if not run_members:
        raise UsageError("no repo in the run has a parseable remote; an empty run set cannot be written")
    plan_lines = env_plan.read_text(encoding="utf-8").split("\n")
    if not _has_heading(plan_lines, *(start for _, start, _ in ENV_PLAN_SLICES)):
        raise UsageError("--from does not contain an env-plan heading")
    setup_lines = setup.read_text(encoding="utf-8").split("\n") if setup is not None else None
    if setup_lines is not None and not _has_heading(setup_lines, SETUP_FACTS, SETUP_CORRECTIONS):
        raise UsageError("--corrections has neither a measured-facts nor a corrections table")
    template_text = template.read_text(encoding="utf-8")
    _probe_template(template_text, slug)

    # Every exit-2 guard has run: only now is the existing record read.
    path = record_path(home, slug)
    existing: dict = {}
    sections_before: dict[str, str] = {}
    corrupt: Path | None = None
    if path.is_file():
        try:
            front = read_front(path)
            text = path.read_text(encoding="utf-8") if front is not None else ""
        except OSError as exc:
            raise UsageError(f"record {slug!r} is unreadable ({type(exc).__name__}); not replacing it") from exc
        if front is None:
            corrupt = _rename_corrupt(path)
        else:
            existing = front
            sections_before = record_sections(text)

    refused: list[dict] = []
    sections = {key: _copy(_slice(plan_lines, start, stop), key, refused) for key, start, stop in ENV_PLAN_SLICES}
    sections["5"] = sections_before.get("5", "")
    if setup_lines is not None:
        sections["5"] = merge_gotchas(sections["5"], _copy(gotchas_from_setup(setup_lines), "5", refused))
    if args.ground_truth is not None:
        ground_truth = f"deployed:{args.ground_truth}"
        sections["6"] = f"`{ground_truth}`"
    else:
        ground_truth = existing.get("ground_truth", "local")
        sections["6"] = sections_before.get("6", "")
    sections["7"] = secret_names(plan_lines, refused)

    merged = merge_members(existing, run_members)
    fingerprints = dict(existing.get("fingerprints", {}))
    unhashed: list[dict] = []
    for member, repo in member_repo.items():
        names: list[str] = []
        fingerprints[member] = hash_candidates(repo, names)
        unhashed += [{"member": member, "file": name} for name in names]
    front = {
        "aliases": merged["aliases"],
        "fingerprints": fingerprints,
        "ground_truth": ground_truth,
        "members": merged["members"],
        "slug": slug,
        "status": args.status,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "written_by": "wf",
    }
    _atomic_write(path, render_record(template_text, front, sections))
    return {
        "slug": slug,
        "path": str(path),
        "status": args.status,
        "members": merged["members"],
        "refused": refused,
        "unhashed": unhashed,
        "corrupt_renamed": str(corrupt) if corrupt else None,
        "warnings": warnings,
    }


class _Parser(argparse.ArgumentParser):
    """Usage errors become UsageError, so they too print one JSON object (exit 2)."""

    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="craftflow_qa_topology.py",
        description="Resolve, verify and write the machine-local QA topology record.",
    )
    sub = parser.add_subparsers(dest="command")
    sub.required = True

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--repos", nargs="+", required=True, metavar="PATH", help="the run's repositories")
        p.add_argument("--home", default=None, help="overrides $CRAFTFLOW_QA_HOME and ~/.craftflow/qa")

    p_resolve = sub.add_parser("resolve", help="which record covers these repositories")
    common(p_resolve)
    p_resolve.set_defaults(handler=cmd_resolve)

    p_verify = sub.add_parser("verify", help="re-hash fingerprinted files; mark mismatches unverified")
    p_verify.add_argument("slug")
    common(p_verify)
    p_verify.set_defaults(handler=cmd_verify)

    p_write = sub.add_parser("write", help="write or extend the record from an env plan")
    p_write.add_argument("slug")
    p_write.add_argument("--from", dest="from_path", required=True, metavar="ENV_PLAN")
    p_write.add_argument("--corrections", default=None, metavar="SETUP_MD")
    p_write.add_argument("--status", required=True, choices=("confirmed", "executed"))
    p_write.add_argument("--ground-truth", default=None, metavar="NAME")
    p_write.add_argument("--template", default=None, metavar="PATH")
    common(p_write)
    p_write.set_defaults(handler=cmd_write)
    return parser


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, sort_keys=True) + "\n")


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        result = args.handler(args, resolve_home(args.home))
    except UsageError as exc:
        _emit({"error": str(exc)})
        return 2
    except Exception as exc:  # one-line JSON, no traceback
        _emit({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    _emit(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
