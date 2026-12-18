#!/usr/bin/env python3
"""Stop-gate: optionally blocks session completion until a configured verify
command (e.g. a build or test command) passes.

Concept ported (not code) from xai-org/grok-build's xai-grok-hooks
stop-verify guard example (Apache-2.0). See this plugin's NOTICE.

Opt-in, OFF BY DEFAULT: fully inert unless a project explicitly configures
`config/stop-verify.json` (same directory/graceful-default-on-missing-file
convention as this plugin's existing hook-mode.json, see
craftflow_hooklib.load_mode) with `{"enabled": true, "command": "<cmd>"}`.
With no config file, a missing/malformed config, or `enabled: false`, this
hook returns 0 with no output -- identical to the pre-existing Stop hooks
(craftflow_stop_persist.py) that never block.

Config schema (config/stop-verify.json):
  {
    "enabled": bool,            # default false
    "command": str | null,      # shell command to run, e.g. "pnpm test"
    "cwd": str | null,          # working dir; defaults to the session's own
                                 # cwd (from stdin), else CLAUDE_PROJECT_DIR
    "timeoutSeconds": number    # default 120
  }

Decision output: per Claude Code's Stop-hook contract, block/continue is
communicated as JSON `{"decision": "block", "reason": "..."}` on stdout
(the pre-existing craftflow_stop_persist.py never emits this -- it never
blocks -- so this is the first Stop hook in this plugin to use it). Exit
code is always 0; blocking is signaled via the JSON decision, not the exit
code (mirrors this plugin's PreToolUse convention of JSON-decision-over-
exit-code, see craftflow_pretooluse_bash_guard.py).

Project override and auto-detection: `<project>/.craftflow/stop-verify.json` has the same keys and wins over the plugin
file. `"command": "auto"` uses the repository's own test command (craftflow_repo_commands.py, kind test); no
detected command means the hook stays inert. When the working tree is byte-identical to the last passing run (git diff
plus untracked files), the command is not run again, so a question-only turn costs nothing.
`python3 craftflow_stop_verify.py --enable [--command CMD] [--timeout S]` writes the project file.

Infinite-loop safety: `stop_hook_active` (set by Claude Code when a Stop
hook already forced continuation once for this stop) is always honored as
an unconditional allow, matching the standard Claude Code hooks convention
-- otherwise a persistently-failing verify command would trap the session
in a block loop forever.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from craftflow_hooklib import (
    json_print,
    load_input,
    log_event,
    plugin_config_dir,
    project_dir,
)

DEFAULT_TIMEOUT_SECONDS = 120


def _merge(defaults: dict, path: Path) -> dict:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return defaults
    if not isinstance(loaded, dict):
        return defaults
    merged = dict(defaults)
    merged.update({k: v for k, v in loaded.items() if k in defaults})
    return merged


def load_stop_verify_config(project_root=None) -> dict:
    defaults = {"enabled": False, "command": None, "cwd": None, "timeoutSeconds": DEFAULT_TIMEOUT_SECONDS}
    config = _merge(defaults, plugin_config_dir() / "stop-verify.json")
    if project_root is not None:
        config = _merge(config, Path(project_root) / ".craftflow" / "stop-verify.json")
    return config


def resolve_command(command, root):
    """`auto` -> the repository's detected test command, else None. Anything else is returned as given."""
    if command != "auto":
        return command
    try:
        from craftflow_repo_commands import detect
        entry = detect(Path(root))["commands"].get("test")
    except Exception:
        return None
    return entry.get("command") if isinstance(entry, dict) else None


def tree_fingerprint(cwd):
    """Hash of the working tree's uncommitted state (git diff HEAD plus untracked files); None outside git."""
    def git(*args):
        try:
            r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=10)
        except Exception:
            return None
        return r.stdout if r.returncode == 0 else None

    head = git("rev-parse", "HEAD")
    diff = git("diff", "HEAD", "--no-ext-diff")
    untracked = git("ls-files", "--others", "--exclude-standard", "-z")
    if head is None or diff is None or untracked is None:
        return None
    h = hashlib.sha256(head + b"\0" + diff[:5_000_000])
    for name in untracked.split(b"\0")[:2000]:
        if name and not name.startswith(b".craftflow/"):
            try:
                st = os.stat(os.path.join(cwd, name.decode("utf-8", "replace")))
                h.update(name + b":" + str(st.st_size).encode() + b":" + str(st.st_mtime_ns).encode() + b"\0")
            except OSError:
                pass
    return h.hexdigest()


def _passed_file(root):
    return Path(root) / ".craftflow" / "state" / "stop-verify-passed.json"


def _read_passed(root):
    try:
        data = json.loads(_passed_file(root).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_passed(root, command, fingerprint):
    try:
        path = _passed_file(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"command": command, "fingerprint": fingerprint}), encoding="utf-8")
    except OSError:
        pass


def enable(root, command="auto", timeout=DEFAULT_TIMEOUT_SECONDS):
    path = Path(root) / ".craftflow" / "stop-verify.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"enabled": True, "command": command, "timeoutSeconds": timeout}, indent=2) + "\n",
                    encoding="utf-8")
    return path


def main() -> int:
    data = load_input()

    # Infinite-loop safety: never block again on a continuation stop.
    if data.get("stop_hook_active"):
        return 0

    raw_cwd = data.get("cwd")
    root = Path(raw_cwd if isinstance(raw_cwd, str) and raw_cwd else str(project_dir()))
    config = load_stop_verify_config(root)
    if not config.get("enabled") or not config.get("command"):
        return 0

    cwd = config.get("cwd") if isinstance(config.get("cwd"), str) and config.get("cwd") else str(root)
    command = resolve_command(config["command"], Path(cwd))
    if not command:
        return 0  # `auto` and nothing detected: stay inert rather than guess a tool
    fingerprint = tree_fingerprint(cwd)
    last = _read_passed(root)
    if fingerprint is not None and last.get("fingerprint") == fingerprint and last.get("command") == command:
        return 0  # nothing changed since the last pass
    timeout = config.get("timeoutSeconds") or DEFAULT_TIMEOUT_SECONDS

    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        passed = result.returncode == 0
        err, out = (result.stderr or "").strip(), (result.stdout or "").strip()
        detail = out[-1500:] if not err else (err[-700:] + "\n" + out[-800:]).strip()
        reason = None if passed else f"verify command '{command}' failed (exit {result.returncode}): {detail}"
    except subprocess.TimeoutExpired:
        passed = False
        reason = f"verify command '{command}' timed out after {timeout}s"
    except Exception as exc:
        passed = False
        reason = f"verify command '{command}' could not be run: {exc}"

    log_event(
        "plugin_stop_verify",
        {
            "event": "stop_verify",
            "command": command,
            "decision": "approve" if passed else "block",
            "reason": reason or "verify_passed",
        },
    )

    if passed:
        _write_passed(root, command, fingerprint)
    if not passed:
        json_print(
            {
                "decision": "block",
                "reason": reason,
                "systemMessage": "CRAFTFLOW stop-verify: configured verify command has not passed yet.",
            }
        )
    return 0


def _cli(argv):
    import argparse
    ap = argparse.ArgumentParser(description="Turn stop-verify on for this project.")
    ap.add_argument("--enable", action="store_true", required=True)
    ap.add_argument("--command", default="auto", help='shell command, or "auto" (default) for the detected test command')
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    ap.add_argument("--root", default=os.getcwd())
    args = ap.parse_args(argv)
    path = enable(Path(args.root), args.command, args.timeout)
    shown = resolve_command(args.command, Path(args.root))
    print("wrote " + str(path) + "; runs: " + (shown or "(nothing detected yet, stays inert)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]) if "--enable" in sys.argv[1:] else main())
