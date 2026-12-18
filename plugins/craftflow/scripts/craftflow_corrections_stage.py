#!/usr/bin/env python3
"""Stage, list, approve and reject rule proposals mined from user corrections. Standard library only.

Slice B of "learn rules from user corrections" (SPEC-2026-12-craftflow-learn-from-corrections). The miner
(craftflow_corrections_scan.py) finds eligible clusters; this script keeps them as files a person reviews:

  craftflow_corrections_stage.py stage [--transcripts DIR ...] [--pr-json FILE ...] [--repo O/N --pr N ...]
  craftflow_corrections_stage.py quality [same sources as stage]   (writes .craftflow/state/project/quality.md)
  craftflow_corrections_stage.py list
  craftflow_corrections_stage.py show ID
  craftflow_corrections_stage.py approve ID
  craftflow_corrections_stage.py reject ID [--reason TEXT]
  all take [--project-root DIR] (default: current directory)

Layout: <root>/.craftflow/state/project/rule-proposals/<id>.md plus ledger.json (status and a content hash per id).
The id is a hash of the cluster signature, so staging twice never duplicates, and a rejected or approved id is never
proposed again. `approve` refuses a proposal whose file no longer matches its recorded hash. Only a proposal whose
mechanism is reviewer prose is promoted automatically: its one-line rule is appended to
<root>/.craftflow/state/project/patterns.md under "## Learned from corrections". Every other mechanism (lint, arch-lint,
hook, regression test) is marked approved and left for the person or the normal TDD flow to act on, as
skills/retro/references/mistake-to-rule.md says. The hash check catches accidental edits; it is not a security
boundary, because approval is always a person's explicit command.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

STATE = Path(".craftflow") / "state" / "project"
DIR_NAME = "rule-proposals"
PROSE = "reviewer prose"
SECTION = "## Learned from corrections"
ID_RE = re.compile(r"^[0-9a-f]{10}$")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dir(root: Path) -> Path:
    return root / STATE / DIR_NAME


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_ledger(root: Path) -> dict:
    path = _dir(root) / "ledger.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict) or not isinstance(data.get("proposals"), dict):
        data = {"schema_version": 1, "proposals": {}}
    return data


def save_ledger(root: Path, ledger: dict) -> None:
    _atomic_write(_dir(root) / "ledger.json", json.dumps(ledger, indent=2, sort_keys=True) + "\n")


def proposal_id(signature: str) -> str:
    return hashlib.sha1(signature.encode("utf-8")).hexdigest()[:10]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def rule_line(cluster: dict) -> str:
    """The one-line rule text a prose proposal would add: the first (already redacted) example, trimmed."""
    example = (cluster.get("example_reasons") or [cluster.get("signature", "")])[0]
    return re.sub(r"\s+", " ", str(example)).strip()[:200]


def render(cluster: dict, pid: str) -> str:
    proposal = cluster.get("proposal") or {}
    examples = "\n".join(f"- {t}" for t in (cluster.get("example_reasons") or []))
    links = "\n".join(f"- {u}" for u in (cluster.get("links") or []))
    return (
        f"# Proposed rule {pid}\n\n"
        f"- mechanism: {proposal.get('mechanism')}\n"
        f"- who acts: {proposal.get('who')}\n"
        f"- why proposed: {cluster.get('why_eligible')} ({cluster.get('occurrences')} session(s), "
        f"{', '.join(cluster.get('sources') or [])}; {cluster.get('first_seen')} to {cluster.get('last_seen')})\n"
        f"- files: {', '.join(cluster.get('files') or []) or 'none'}\n\n"
        f"## Rule text\n\n{rule_line(cluster)}\n\n"
        f"## Evidence (redacted)\n\n{examples}\n{('' if not links else chr(10) + links + chr(10))}\n"
        f"## Draft\n\n{proposal.get('draft')}\n")


def stage(root: Path, report: dict) -> List[str]:
    """Write one file per eligible cluster not seen before; returns the new ids."""
    ledger = load_ledger(root)
    new = []
    for cluster in report.get("clusters") or []:
        if not cluster.get("eligible") or not (cluster.get("proposal") or {}).get("mechanism"):
            continue
        pid = proposal_id(str(cluster.get("signature") or ""))
        if pid in ledger["proposals"]:
            continue
        text = render(cluster, pid)
        _atomic_write(_dir(root) / f"{pid}.md", text)
        ledger["proposals"][pid] = {"status": "pending", "created": _now(), "sha256": _sha(text),
                                    "mechanism": cluster["proposal"]["mechanism"],
                                    "rule": rule_line(cluster), "signature": str(cluster.get("signature") or "")}
        new.append(pid)
    save_ledger(root, ledger)
    return new


def _entry(root: Path, pid: str):
    if not ID_RE.match(pid):
        return None, None, "not a proposal id (ten hex characters)"
    ledger = load_ledger(root)
    entry = ledger["proposals"].get(pid)
    if entry is None:
        return ledger, None, f"no proposal {pid}"
    return ledger, entry, ""


def approve(root: Path, pid: str) -> str:
    ledger, entry, err = _entry(root, pid)
    if err:
        return err
    if entry["status"] != "pending":
        return f"proposal {pid} is already {entry['status']}"
    try:
        text = (_dir(root) / f"{pid}.md").read_text(encoding="utf-8")
    except OSError:
        return f"proposal file for {pid} is missing"
    if _sha(text) != entry["sha256"]:
        return f"proposal {pid} was edited after staging; reject it and stage again"
    if entry["mechanism"] == PROSE:
        target = root / STATE / "patterns.md"
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if SECTION not in current:
            current = current.rstrip("\n") + ("\n\n" if current else "") + SECTION + "\n"
        _atomic_write(target, current.rstrip("\n") + f"\n- {entry['rule']} (proposal {pid}, {_now()[:10]})\n")
        note = f"added to {STATE / 'patterns.md'}"
    else:
        note = f"approved; action for a person: {entry['mechanism']} (see {_dir(root) / (pid + '.md')})"
    entry.update(status="approved", decided=_now())
    save_ledger(root, ledger)
    return f"approved {pid}: {note}"


def reject(root: Path, pid: str, reason: str = "") -> str:
    ledger, entry, err = _entry(root, pid)
    if err:
        return err
    if entry["status"] != "pending":
        return f"proposal {pid} is already {entry['status']}"
    entry.update(status="rejected", decided=_now(), reason=reason[:200])
    save_ledger(root, ledger)
    return f"rejected {pid}; it will not be proposed again"


def listing(root: Path) -> str:
    rows = [f"{pid}  {e['status']:<8} {e['mechanism']}: {e['rule'][:80]}"
            for pid, e in sorted(load_ledger(root)["proposals"].items(), key=lambda kv: kv[1].get("created", ""))]
    return "\n".join(rows) if rows else "no proposals"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("stage", "list", "show", "approve", "reject", "quality"))
    ap.add_argument("id", nargs="?")
    ap.add_argument("--project-root", default=".")
    ap.add_argument("--reason", default="")
    ap.add_argument("--transcripts", nargs="*", default=[])
    ap.add_argument("--pr-json", nargs="*", default=[])
    ap.add_argument("--repo")
    ap.add_argument("--pr", nargs="*", default=[])
    args = ap.parse_args(argv)
    root = Path(args.project_root).resolve()
    if args.command in ("stage", "quality"):
        import craftflow_corrections_scan as scan
        if args.pr and not args.repo:
            print("--pr needs --repo", file=sys.stderr)
            return 1
        events = scan.scan_transcripts(Path(d) for d in args.transcripts)
        for f in args.pr_json:
            try:
                events += scan.scan_pr_comments(json.loads(Path(f).read_text(encoding="utf-8")), pr=Path(f).stem)
            except (OSError, ValueError):
                print(f"skipping unreadable {f}", file=sys.stderr)
        for n in args.pr:
            events += scan.scan_pr_comments(scan._gh_comments(args.repo, n), pr=f"{args.repo}#{n}")
        if args.command == "quality":
            import craftflow_corrections_quality as quality
            print(f"wrote {quality.write(root, quality.build(load_ledger(root), events))}")
            return 0
        new = stage(root, scan.build(events))
        print(f"staged {len(new)} new proposal(s)" + ("" if not new else ": " + ", ".join(new)))
        return 0
    if args.command == "list":
        print(listing(root))
        return 0
    if not args.id:
        print(f"{args.command} needs a proposal id", file=sys.stderr)
        return 1
    if args.command == "show":
        path = _dir(root) / f"{args.id}.md"
        if not ID_RE.match(args.id) or not path.is_file():
            print(f"no proposal {args.id}", file=sys.stderr)
            return 1
        print(path.read_text(encoding="utf-8"))
        return 0
    msg = approve(root, args.id) if args.command == "approve" else reject(root, args.id, args.reason)
    print(msg)
    return 0 if msg.startswith(("approved", "rejected")) else 1


if __name__ == "__main__":
    sys.exit(main())
