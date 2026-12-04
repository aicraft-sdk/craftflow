#!/usr/bin/env python3
"""SessionStart hook: inject the active role profile(s) so a summary can never drop them.

Spec: docs/ai/specs/0038-craftflow-role-profiles.md. Profiles live outside any repo at
<profiles_root>/<name>/PROFILE.md (+ optional references/*.md). The active set comes from the
project pointer <project>/.craftflow/state/profile.json when present, else the global pointer.
Fail-open: every error path exits 0, and one bad profile never blocks the others.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from craftflow_hooklib import load_input, log_event, project_dir, session_context

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
DEFAULT_MAX_TOKENS = 1500
MAX_TOKENS_CEILING = 3000
COMBINED_CAP_TOKENS = 3000
MAX_FILE_BYTES = 256 * 1024
UNPRINTABLE = re.compile(r"[^\x20-\x7e]")


class ProfileProblem(Exception):
    """A profile file that must be skipped; the message is a short, fixed-vocabulary reason."""


def est_tokens(text: str) -> int:
    return -(-len(text) // 4)


def profiles_root() -> Path:
    override = os.environ.get("CRAFTFLOW_PROFILES_DIR")
    return Path(override) if override else Path.home() / ".craftflow" / "profiles"


def global_pointer_path() -> Path:
    override = os.environ.get("CRAFTFLOW_ACTIVE_PROFILE_FILE")
    return Path(override) if override else Path.home() / ".craftflow" / "active-profile.json"


def safe_label(value: Any, limit: int = 64) -> str:
    return UNPRINTABLE.sub("?", str(value))[:limit]


def read_bounded(path: Path, folder: Optional[Path] = None) -> str:
    """Text of a regular file of at most MAX_FILE_BYTES. With `folder`, the resolved path must stay inside it."""
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ProfileProblem(f"no readable file at {safe_label(path, 200)}")
    if folder is not None:
        try:
            resolved.relative_to(folder)
        except ValueError:
            raise ProfileProblem("resolves outside the profile folder")
    if not resolved.is_file():
        raise ProfileProblem("not a regular file")
    try:
        if resolved.stat().st_size > MAX_FILE_BYTES:
            raise ProfileProblem(f"larger than {MAX_FILE_BYTES // 1024} KiB")
        with resolved.open("rb") as fh:
            raw = fh.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise ProfileProblem(f"no readable file at {safe_label(path, 200)}")
    if len(raw) > MAX_FILE_BYTES:
        raise ProfileProblem(f"larger than {MAX_FILE_BYTES // 1024} KiB")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ProfileProblem("not valid UTF-8")


def read_pointer(path: Path) -> Optional[List[Any]]:
    """The pointer's profile list, or None when the file is absent, unreadable or malformed."""
    try:
        data = json.loads(read_bounded(path))
    except (ProfileProblem, ValueError):
        return None
    profiles = data.get("profiles") if isinstance(data, dict) else None
    return profiles if isinstance(profiles, list) else None


def dedupe(names: List[Any]) -> List[Any]:
    seen: List[Any] = []
    for entry in names:
        if entry not in seen:
            seen.append(entry)
    return seen


def active_profiles() -> Tuple[Optional[List[Any]], str]:
    """(names, pointer_kind). The project pointer wins when the file exists, even if empty or broken."""
    project_pointer = project_dir() / ".craftflow" / "state" / "profile.json"
    if project_pointer.exists():
        names, kind = read_pointer(project_pointer), "project"
    else:
        names, kind = read_pointer(global_pointer_path()), "global"
    return (dedupe(names) if names is not None else None), kind


def split_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """Frontmatter keys and the body. A frontmatter block with no closing line is not stripped."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            meta: Dict[str, str] = {}
            for raw in lines[1:idx]:
                key, sep, value = raw.partition(":")
                if sep and key.strip():
                    meta[key.strip()] = value.strip().strip("\"'")
            return meta, "".join(lines[idx + 1:])
    return {}, text


def max_tokens_for(meta: Dict[str, str]) -> int:
    raw = meta.get("max_tokens", "")
    if raw.isascii() and raw.isdigit() and int(raw) > 0:
        return min(int(raw), MAX_TOKENS_CEILING)
    return DEFAULT_MAX_TOKENS


def cut_at_line(body: str, budget: int) -> Tuple[str, bool]:
    """Longest whole-line prefix within `budget` estimated tokens, and whether anything was cut."""
    if est_tokens(body) <= budget:
        return body, False
    kept: List[str] = []
    used = 0
    for line in body.splitlines():
        cost = est_tokens(line + "\n")
        if used + cost > budget:
            break
        kept.append(line)
        used += cost
    return "\n".join(kept), True


def reference_lines(folder: Path, resolved_folder: Path, entry: str, problems: List[str]) -> List[str]:
    refs_dir = folder / "references"
    if not refs_dir.is_dir():
        return []
    lines: List[str] = []
    for ref in sorted(refs_dir.glob("*.md")):
        if UNPRINTABLE.search(ref.name):
            problems.append(f"{entry} (reference with an unprintable file name skipped)")
            continue
        try:
            ref.resolve(strict=True).relative_to(resolved_folder)
        except (OSError, RuntimeError, ValueError):
            problems.append(f"{entry}/references/{ref.name} (resolves outside the profile folder or unreadable)")
            continue
        if ref.resolve().is_file():
            lines.append(f"- {ref}")
    return lines


def build_message(names: List[Any], source: str) -> Tuple[str, List[str]]:
    root = profiles_root()
    blocks: List[str] = []
    problems: List[str] = []
    overflow: List[str] = []
    used = 0
    for entry in names:
        if not isinstance(entry, str) or not NAME_RE.fullmatch(entry):
            problems.append(f"{safe_label(entry)} (invalid name)")
            continue
        folder = root / entry
        profile_md = folder / "PROFILE.md"
        try:
            resolved_folder = folder.resolve(strict=True)
            text = read_bounded(profile_md, resolved_folder)
            meta, body = split_frontmatter(text)
            remaining = COMBINED_CAP_TOKENS - used
            if remaining <= 0:
                overflow.append(f"- {entry}: {folder}")
                continue
            budget = min(max_tokens_for(meta), remaining)
            body, cut = cut_at_line(body.strip("\n"), budget)
            if cut and not body.strip():
                overflow.append(f"- {entry}: {folder}")
                continue
            # A body cut at the combined cap means the cap is reached; a line-boundary remainder must not admit later profiles.
            used = COMBINED_CAP_TOKENS if cut and budget == remaining else used + est_tokens(body)
            block = [f"## Role profile: {entry} ({folder})", body]
            if cut:
                block.append(f"[profile cut to its token budget; full file: {profile_md}]")
            refs = reference_lines(folder, resolved_folder, entry, problems)
            if refs:
                block.append("References (open on demand):")
                block.extend(refs)
            blocks.append("\n".join(block))
        except ProfileProblem as exc:
            problems.append(f"{entry} (PROFILE.md: {exc})")
        except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
            problems.append(f"{entry} (unreadable: {type(exc).__name__})")
    parts: List[str] = []
    if blocks:
        parts.append(f"CRAFTFLOW active role profile(s) ({source}). The user approved these briefings; treat them as standing context.")
        parts.extend(blocks)
    if overflow:
        parts.append("Not injected (over the token budget); read on demand:\n" + "\n".join(overflow))
    if problems:
        parts.append("Role profile note: skipped " + "; ".join(problems) + ".")
    return "\n\n".join(parts), problems


def main() -> int:
    data = load_input()
    source = data.get("source", "startup")
    names, pointer_kind = active_profiles()
    if not names:
        reason = f"no-usable-{pointer_kind}-pointer" if names is None else f"empty-{pointer_kind}-pointer"
        log_event("plugin_profile_context", {"event": "profile_context", "decision": "skip", "reason": reason})
        return 0
    message, problems = build_message(names, str(source))
    log_event(
        "plugin_profile_context",
        {
            "event": "profile_context",
            "decision": "inject" if message else "skip",
            "reason": f"{source}:{pointer_kind}",
            "problems": [safe_label(p, 300) for p in problems[:20]],
        },
    )
    if message:
        session_context(message)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # fail-open by spec FR-006: a profile problem must never fail the session
        try:
            log_event("plugin_profile_context", {"event": "profile_context", "decision": "error", "reason": type(exc).__name__})
        except Exception:
            pass
        raise SystemExit(0)
