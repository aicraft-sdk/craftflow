#!/usr/bin/env python3
"""Living quality doc for corrections-learning: .craftflow/state/project/quality.md. Standard library only.

Slice C of SPEC-2026-12-craftflow-learn-from-corrections. Built by `craftflow_corrections_stage.py quality`: it takes
the proposal ledger plus the correction events the miner finds, and writes one markdown file with
  - pending proposals (to review) and rejected counts,
  - approved rules, each marked "no recurrence since" or "still corrected N time(s) since" its approval date, judged
    by how many later correction events share at least half the tokens of the proposal's signature,
  - corrections per week for the last eight weeks, by source.
No model runs. A rule is only called working when there was at least one later event window to look at, so a rule
approved today reads "too new to judge".
"""
from __future__ import annotations

import os
import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

REL = Path(".craftflow") / "state" / "project" / "quality.md"
WEEKS = 8
MIN_DAYS = 7


def _tokens(text: str) -> frozenset:
    return frozenset(re.findall(r"[a-z][a-z0-9_]{2,}", text.lower()))


def _day(text: str) -> Optional[date]:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _since(entry: dict, events: List[dict], today: date) -> str:
    decided = _day(entry.get("decided", ""))
    sig = _tokens(entry.get("signature", ""))
    if decided is None or not sig:
        return "no recurrence data (approved before signatures were kept)"
    if (today - decided).days < MIN_DAYS:
        return f"too new to judge (approved {decided})"
    hits = 0
    for ev in events:
        when = _day(ev.get("date", ""))
        if when and when > decided and len(sig & frozenset(ev.get("tokens") or [])) / len(sig) >= 0.5:
            hits += 1
    return "no recurrence since approval" if hits == 0 else f"still corrected {hits} time(s) since approval"


def build(ledger: dict, events: List[dict], today: Optional[date] = None) -> str:
    today = today or datetime.now(timezone.utc).date()
    props = ledger.get("proposals") or {}
    by = {"pending": [], "approved": [], "rejected": []}
    for pid, e in sorted(props.items(), key=lambda kv: kv[1].get("created", "")):
        by.setdefault(e.get("status", "pending"), []).append((pid, e))
    lines = ["# Quality: rules learned from corrections", "", f"Updated {today}. Written by the script, do not edit.", "",
             "## Needs your review", ""]
    lines += [f"- `{pid}` {e['mechanism']}: {e['rule'][:100]}" for pid, e in by["pending"]] or ["- nothing pending"]
    lines += ["", "## Approved rules", ""]
    lines += [f"- `{pid}` {e['rule'][:100]} ({e['mechanism']}): {_since(e, events, today)}" for pid, e in by["approved"]] \
        or ["- none yet"]
    lines += ["", f"Rejected so far: {len(by['rejected'])}.", "", f"## Corrections per week (last {WEEKS})", ""]
    monday = today - timedelta(days=today.weekday())
    rows = []
    for i in range(WEEKS):
        start = monday - timedelta(weeks=i)
        inside = [ev for ev in events if (d := _day(ev.get("date", ""))) and start <= d < start + timedelta(days=7)]
        kinds = {}
        for ev in inside:
            kinds[ev["source"]] = kinds.get(ev["source"], 0) + 1
        rows.append(f"| {start} | {len(inside)} | " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) + " |")
    lines += ["| week of | corrections | by source |", "|---|---|---|"] + rows + [""]
    return "\n".join(lines)


def write(root: Path, text: str) -> Path:
    path = root / REL
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="quality.md.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path
