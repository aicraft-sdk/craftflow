#!/usr/bin/env python3
"""Record the payload Cursor sends to a hook, and nothing else (diagnostic only).

Registered for every Cursor hook event by craftflow_cursor_capture_setup.py, it tells us which events fire in the
Cursor IDE, the cursor-agent CLI and Cursor Cloud Agents, and what fields they carry, so the adapter's guesses
(the `Shell` tool name, the `stop` fields, which events exist at all) can be checked against real payloads.

It must never influence the agent: it prints nothing to stdout and always exits 0. An empty answer is how Cursor
reads "no opinion", so it neither allows nor denies anything and never skips an approval prompt.

Standalone on purpose (no sibling imports): the setup script copies it into a project for Cloud Agents.

Usage: python3 craftflow_cursor_capture.py --event <registeredEventName>   (payload JSON on stdin)
Output: <dir>/capture-<label>.jsonl, where <dir> is $CRAFTFLOW_CURSOR_CAPTURE_DIR or
<project>/.craftflow/state/cursor-capture and <label> is the first line of <dir>/label (default "unlabeled").
"""

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

MAX_STDIN = 2_000_000
MAX_STR = 400
MAX_LIST = 50
MAX_DEPTH = 12
MAX_FILE = 20_000_000
SECRET_RES = [
    re.compile(p)
    for p in (
        r"sk-[A-Za-z0-9_-]{16,}",
        r"gh[pousr]_[A-Za-z0-9]{20,}",
        r"github_pat_[A-Za-z0-9_]{20,}",
        r"AKIA[0-9A-Z]{16}",
        r"xox[baprs]-[A-Za-z0-9-]{10,}",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    )
]
SECRET_KEYS = ("token", "secret", "password", "api_key", "apikey", "authorization")


def _clean_str(value):
    for rx in SECRET_RES:
        value = rx.sub("[redacted]", value)
    if len(value) > MAX_STR:
        value = value[:MAX_STR] + "...[truncated %d chars]" % (len(value) - MAX_STR)
    return value


def sanitize(value, depth=0):
    if depth > MAX_DEPTH:
        return "[depth-capped]"
    if isinstance(value, str):
        return _clean_str(value)
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            key = str(key)
            if isinstance(item, str) and any(s in key.lower() for s in SECRET_KEYS):
                out[key] = "[redacted]"
            else:
                out[key] = sanitize(item, depth + 1)
        return out
    if isinstance(value, list):
        items = [sanitize(v, depth + 1) for v in value[:MAX_LIST]]
        if len(value) > MAX_LIST:
            items.append("...[%d more items]" % (len(value) - MAX_LIST))
        return items
    return value


def read_payload():
    raw = sys.stdin.buffer.read(MAX_STDIN + 1)[:MAX_STDIN].decode(
        "utf-8", errors="replace"
    )
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except ValueError as exc:
        return {"_raw_prefix": raw[:500], "_parse_error": str(exc)}


def capture_dir(payload):
    explicit = os.environ.get("CRAFTFLOW_CURSOR_CAPTURE_DIR")
    if explicit:
        return Path(explicit)
    root = os.environ.get("CURSOR_PROJECT_ROOT", "")
    roots = payload.get("workspace_roots") if isinstance(payload, dict) else None
    if (
        not root
        and isinstance(roots, list)
        and roots
        and isinstance(roots[0], str)
        and roots[0]
    ):
        root = roots[0]
    return Path(root or os.getcwd()) / ".craftflow" / "state" / "cursor-capture"


def read_label(directory):
    try:
        first = (directory / "label").read_text(encoding="utf-8").splitlines()[0]
    except (OSError, IndexError):
        return "unlabeled"
    label = re.sub(r"[^A-Za-z0-9._-]", "", first.strip())[:40]
    return label or "unlabeled"


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--event", default="unknown")
    args, _ = parser.parse_known_args()
    payload = read_payload()
    is_dict = isinstance(payload, dict)
    directory = capture_dir(payload)
    directory.mkdir(parents=True, exist_ok=True)
    label = read_label(directory)
    target = directory / ("capture-%s.jsonl" % label)
    if target.exists() and target.stat().st_size > MAX_FILE:
        return
    record = {
        "ts": datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.%fZ"
        ),
        "label": label,
        "registered_event": args.event,
        "payload_event": (payload.get("hook_event_name") or payload.get("event"))
        if is_dict
        else None,
        "top_keys": sorted(str(k) for k in payload) if is_dict else [],
        "tool_name": (payload.get("tool_name") or payload.get("toolName"))
        if is_dict
        else None,
        "cursor_env": sorted(k for k in os.environ if k.startswith("CURSOR_")),
        "cursor_version": payload.get("cursor_version") if is_dict else None,
        "platform": sys.platform,
        "cwd": os.getcwd(),
        "payload": sanitize(payload),
    }
    with open(target, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(
            json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) + "\n"
        )


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        # diagnostic hook: any failure must stay silent and exit 0
        pass
    sys.exit(0)
