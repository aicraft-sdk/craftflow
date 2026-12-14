#!/usr/bin/env python3
"""SessionStart self-check: verifies every craftflow_*.py hook script
imports cleanly under the real python3 interpreter that hooks.json invokes.

Which scripts: the ones the plugin's hook files (hooks/hooks.json and the
Cursor hooks.json) register, which covers every module they import at load
time. Dev and CI scripts that ship alongside them are not hooks and are not
checked: importing all ~140 siblings cost 1.5-2 s per session. A tree with
no readable hook file (a scratch dir) falls back to every sibling.

Runs at every SessionStart. Silent (exit 0, no output) when every sibling
script imports cleanly. On any import failure, emits a SessionStart
hookSpecificOutput/additionalContext warning naming the failing script(s)
and each failure's exception summary line, plus a generic degradation note.

Design: docs/plans/2026-07-24-craftflow-hook-selfcheck-design.md

Constraints (see design doc — do not relax without updating the design):
- Must NOT import any checked script (including craftflow_hooklib.py)
  directly in this process. Subprocess-only testing, so a broken shared
  module can never crash the checker itself.
- Resolves the scripts directory via Path(__file__).parent (never a
  hardcoded path, never CLAUDE_PLUGIN_ROOT).
- Resolves the interpreter as the bare literal "python3" on PATH, matching
  hooks.json's own existing command pattern -- never sys.executable, except
  on Windows (os.name == "nt"), where it is sys.executable: see INTERPRETER.
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

PER_SCRIPT_TIMEOUT_SECONDS = 5
# Windows: hooks.json's `python3` runs under Git Bash, which finds the POSIX
# ~/bin/python3 shim that execs the real interpreter. subprocess.run goes
# through CreateProcess instead, which ignores that shim and resolves a bare
# "python3" to the Microsoft Store alias stub, so every sibling would falsely
# "fail to import". There the interpreter running this checker -- the one the
# shim exec()d -- is the right one to test with.
INTERPRETER = sys.executable if os.name == "nt" else "python3"
# If fewer than this many sibling scripts are ever discovered, that itself
# indicates this checker's OWN directory resolution is broken (e.g. a future
# packaging change, an unexpected __file__ resolution surprise -- this repo
# has direct history of exactly this class of bug: git show 76020c0), not
# that every other hook script has vanished. A near-empty result must not
# look identical to a genuinely clean run.
MIN_EXPECTED_SIBLING_SCRIPTS = 5
# Bounds discover_sibling_scripts' own directory listing (scripts_dir.glob()),
# which is unbounded filesystem I/O just like a per-script subprocess check.
# A slow filesystem (NFS mount, unsynced iCloud path, etc.) must degrade the
# same way a slow per-script check now does, instead of hanging silently
# BEFORE the per-script deadline clock below ever engages -- worse than the
# original bug, since the truncation-flush mitigation has nothing to flush
# yet at that point.
DISCOVERY_TIMEOUT_SECONDS = 2
# Internal soft deadline for the whole per-script sweep, checked AFTER each
# script finishes. Must stay well under the registered SessionStart hook
# timeout (15s in hooks/hooks.json) -- with ~98 real siblings today,
# PER_SCRIPT_TIMEOUT_SECONDS(5) x 98 = 490s worst case with no deadline at
# all, which Claude Code's own hook-timeout mechanism would kill long before
# a single already-detected failure is ever printed (batched-then-printed
# design + no deadline = silent loss, one layer down from the exact
# "silently broken for a month" failure mode this feature exists to close).
# Because the deadline is only checked AFTER a script finishes, the true
# worst-case wall time is bounded by DISCOVERY_TIMEOUT_SECONDS +
# SELFCHECK_TIME_BUDGET_SECONDS + PER_SCRIPT_TIMEOUT_SECONDS (one script's
# own worst case can still complete after the sweep budget is exceeded; with
# SWEEP_WORKERS > 1 up to that many such checks run side by side, but no
# worker starts a check once the deadline has been seen to pass, so each of
# them also started before it and ends within one per-script timeout) =
# 2 + 5 + 5 = 12s, leaving a ~3s margin under the 15s hook timeout for
# process startup/shutdown overhead. test_selfcheck_internal_budget_stays_
# under_registered_hook_timeout (craftflow_hook_unit_tests.py) asserts this
# arithmetic against the real hooks/hooks.json value, so a future change to
# either side without updating the other fails the test suite instead of
# silently reopening this exact class of bug.
SELFCHECK_TIME_BUDGET_SECONDS = 5
# Bounded concurrency so the ~98-script sweep fits the 5 s budget on Windows, where process spawn is ~10x slower than
# Linux (~45 of 98 sequential checks fit in 5 s there). 1 restores the historical sequential sweep.
SWEEP_WORKERS = min(4, os.cpu_count() or 1)
# P4: the `craftflow_policy.py --validate` subprocess. Its wall time is charged INSIDE SELFCHECK_TIME_BUDGET_SECONDS (main()
# shortens the sweep deadline by what the policy and version checks spent), so the 12s worst case above does not grow.
POLICY_TIMEOUT_SECONDS = 2
POLICY_ATTEMPTS = 2  # one retry on timeout: 2 x 2s = 4s, still inside SELFCHECK_TIME_BUDGET_SECONDS (5s)
MAX_NOTE_CHARS = 300


def discover_sibling_scripts(
    scripts_dir: Path, self_path: Path, timeout: float | None = None
) -> tuple[list[Path] | None, str | None]:
    """Return (siblings, None) on success, or (None, reason) if the listing
    itself could not be bounded in time.

    When timeout is None, runs the glob synchronously in-process (fast path
    for callers that don't need bounding, e.g. tests with no slow-filesystem
    concern). When timeout is given, runs the glob on a daemon thread and
    returns as soon as either it finishes or the timeout elapses -- never
    blocks the caller on a stuck filesystem call. A daemon thread that is
    still stuck when the timeout fires is abandoned (not joined) at process
    exit, never delaying shutdown.
    """

    def _do_glob() -> list[Path]:
        return sorted(
            p for p in scripts_dir.glob("craftflow_*.py")
            if p.resolve() != self_path.resolve()
        )

    if timeout is None:
        return _do_glob(), None

    result_box: dict[str, object] = {}

    def _worker() -> None:
        try:
            result_box["siblings"] = _do_glob()
        except Exception as exc:
            result_box["error"] = str(exc)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return None, f"sibling-directory discovery timed out after {timeout}s"
    if "error" in result_box:
        return None, f"sibling-directory discovery failed: {result_box['error']}"
    return result_box.get("siblings", []), None


HOOK_FILES = ("hooks/hooks.json", "hooks.json")  # relative to the plugin root (Claude Code, Cursor)
_HOOK_SCRIPT_RE = re.compile(r"scripts/(craftflow_[A-Za-z0-9_]+\.py)")


def hook_registered_names(plugin_root: Path) -> set[str] | None:
    """File names of the scripts the plugin's hook files register, or None when no hook file could be read."""
    names: set[str] = set()
    found = False
    for rel in HOOK_FILES:
        try:
            text = (plugin_root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found = True
        names.update(_HOOK_SCRIPT_RE.findall(text))
    return names if found else None


def _last_nonblank_line(text: str) -> str:
    for line in reversed(text.splitlines()):
        if line.strip():
            return line.strip()
    return ""


def check_script(scripts_dir: Path, script_path: Path) -> str | None:
    """Return None if script_path imports cleanly under python3, else a short
    human-readable failure reason (the exception's own summary line)."""
    module_name = script_path.stem
    # -B on a read-only install: its cache writes can only fail, and a sandbox may log each one.
    flags = [] if os.access(scripts_dir, os.W_OK) else ["-B"]
    try:
        # cf:shortcut: no process-group/session isolation here -- if a future
        # sibling script ever spawns its own grandchild process at import
        # time, a timeout on this subprocess.run would leave that grandchild
        # orphaned. No existing craftflow_*.py script does this today;
        # revisit (e.g. start_new_session=True + killpg on timeout) if one
        # ever does.
        result = subprocess.run(
            [INTERPRETER, *flags, "-c", f"import {module_name}"],
            cwd=str(scripts_dir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=PER_SCRIPT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return f"timed out after {PER_SCRIPT_TIMEOUT_SECONDS}s"
    except FileNotFoundError:
        return f"interpreter '{INTERPRETER}' not found on PATH"
    if result.returncode == 0:
        return None
    reason = _last_nonblank_line(result.stderr)
    return reason or f"exited {result.returncode} with no stderr output"


def _short(value: object, limit: int = 120) -> str:
    """One echoed validator string: ASCII-safe and at most `limit` chars."""
    text = str(value or "").encode("ascii", "backslashreplace").decode("ascii")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def check_policy(scripts_dir: Path) -> str | None:
    """One warning line when `config/policy.json` is invalid or missing from this plugin, else None (silent). Runs the loader's own CLI in a subprocess,
    so a broken loader can never crash this checker. A tree without craftflow_policy.py (a scratch dir) is not checked."""
    script = scripts_dir / "craftflow_policy.py"
    if not script.is_file():
        return None
    env = dict(os.environ)
    env["CLAUDE_PLUGIN_ROOT"] = str(scripts_dir.parent)  # validate THIS plugin's policy, whatever the hook env says
    try:
        result = None
        for _attempt in range(POLICY_ATTEMPTS):  # a cold start under host load can overrun one attempt; the retry runs warm
            try:
                result = subprocess.run(
                    [INTERPRETER, str(script), "--validate"],
                    cwd=str(scripts_dir),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    errors="replace",  # a validator that prints non-UTF-8 bytes must not raise out of the decode
                    timeout=POLICY_TIMEOUT_SECONDS,
                    env=env,
                )
                break
            except subprocess.TimeoutExpired:
                continue
        if result is None:  # every attempt timed out: the policy is unconfirmed, not shown invalid
            return (f"CRAFTFLOW policy.json check: validation timed out after {POLICY_ATTEMPTS} attempts of {POLICY_TIMEOUT_SECONDS}s "
                    "(host under load?), so the policy could not be confirmed valid.")
    except (OSError, UnicodeDecodeError) as exc:
        detail = f"validator could not run: {exc}"
    else:
        if result.returncode == 0:
            try:
                status = json.loads(result.stdout).get("status")
            except (ValueError, AttributeError):
                return "CRAFTFLOW policy.json check: policy validator output unreadable, so the policy could not be confirmed valid."
            if status == "defaults":  # this plugin's own shipped config/policy.json is absent: a broken install
                return ("CRAFTFLOW policy.json missing: config/policy.json is absent from this plugin, "
                        "so gated actions run on the built-in defaults.")
            return None
        try:
            errors = json.loads(result.stdout).get("errors") or []
            detail = "; ".join(_short(e) for e in errors)
        except (ValueError, AttributeError):
            detail = ""
        detail = detail or _short(_last_nonblank_line(result.stderr)) or f"validator exited {result.returncode}"
    return f"CRAFTFLOW policy.json invalid: {detail[:MAX_NOTE_CHARS]} \u2014 gated actions will fail closed."


def _installed_version() -> str | None:
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    data = json.loads((Path(config_dir) / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
    version = data["plugins"]["craftflow@craftflow"][0]["version"]
    return version if isinstance(version, str) and version else None


def check_version_drift(plugin_root: Path) -> str | None:
    """A drift line when the running plugin is older than the installed one (a session started before an update), else
    None. A newer loaded copy (--plugin-dir, dev checkout) is silence: a restart would not help and an update would
    downgrade. Any unreadable input is silence too. The line names no skill to run: models read "Run craftflow:update"
    as an order and loaded a 16 KB skill mid-task (2026-12-12 Codex bench), so it only asks for a mention."""
    try:
        loaded = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("version")
        installed = _installed_version()
        older = _version_key(loaded) < _version_key(installed)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None
    if not older:
        return None
    return f"CRAFTFLOW version drift: session runs {loaded}, {installed} installed. Restart to load it; tell the user, don't act now."


def _version_key(version: object) -> tuple[int, ...]:
    """1.62.1 -> (1, 62, 1); a pre-release tail such as -dev.4 is dropped. Raises ValueError/TypeError when unparsable."""
    if not isinstance(version, str) or not version:
        raise ValueError("no version")
    return tuple(int(part) for part in version.split("-", 1)[0].split("."))


def run_selfcheck(
    scripts_dir: Path, siblings: list[Path], deadline: float | None = None
) -> tuple[list[tuple[str, str]], int, int]:
    """Check each of the given sibling scripts, in order (SWEEP_WORKERS at a
    time when that is above 1), up to an optional soft time deadline
    (seconds). Returns (failures, checked_count, total_count), failures in
    sibling order. Discovery is the caller's responsibility (see
    discover_sibling_scripts) -- this function never re-globs, so its own
    bounded discovery timeout is not duplicated or bypassed here.

    The deadline is checked AFTER each script finishes (never mid-check), so
    a script's own result is always fully recorded before the sweep can stop.
    If checked_count < total_count on return, the sweep was truncated by the
    deadline, not by having genuinely checked everything -- callers must not
    treat that as "clean" silence.
    """
    if SWEEP_WORKERS > 1:
        return _run_selfcheck_concurrent(scripts_dir, siblings, deadline)
    failures: list[tuple[str, str]] = []
    start = time.monotonic()
    checked = 0
    for script_path in siblings:
        try:
            reason = check_script(scripts_dir, script_path)
        except Exception as exc:
            # Per-item isolation: one script's unexpected error (e.g. a real
            # resource-pressure OSError from spawning ~98 sequential python3
            # subprocesses) must never erase already-collected results for
            # every other script checked in this run -- that would recreate,
            # one layer down, the exact silent-failure mode this feature
            # exists to close.
            reason = f"self-check error while testing this script: {exc}"
        checked += 1
        if reason is not None:
            failures.append((script_path.name, reason))
        if deadline is not None and (time.monotonic() - start) > deadline:
            break
    return failures, checked, len(siblings)


def _run_selfcheck_concurrent(
    scripts_dir: Path, siblings: list[Path], deadline: float | None
) -> tuple[list[tuple[str, str]], int, int]:
    """run_selfcheck's contract with SWEEP_WORKERS checks in flight at once.

    Workers take sibling indexes in sibling order from a queue. Each records
    its script's result and only THEN evaluates the deadline, as the
    sequential loop does; once any worker sees it passed, no worker starts
    another check. Every check still running then began before the deadline
    and ends within PER_SCRIPT_TIMEOUT_SECONDS (subprocess.run kills it), so
    the 12s worst case documented above SELFCHECK_TIME_BUDGET_SECONDS holds,
    and joining every worker before returning never waits longer than that.

    Plain threads, not concurrent.futures.ThreadPoolExecutor: a pool worker
    picks up its next queued item the moment it publishes a result, racing a
    shutdown(cancel_futures=True) issued after the deadline, so one more
    check could START after it and stretch the worst case to two per-script
    timeouts; the pool's threads are also joined at interpreter exit anyway.
    Daemon threads (as in discover_sibling_scripts) only matter if this
    thread is interrupted before its joins; normally each one is joined, so
    no check's subprocess is left running past the sweep.
    """
    pending: queue.Queue[int] = queue.Queue()
    for index in range(len(siblings)):
        pending.put(index)
    results: dict[int, str | None] = {}
    results_lock = threading.Lock()
    stop = threading.Event()
    start = time.monotonic()

    def _worker() -> None:
        while not stop.is_set():
            try:
                index = pending.get_nowait()
            except queue.Empty:
                return
            try:
                reason = check_script(scripts_dir, siblings[index])
            except Exception as exc:
                # Same per-item isolation as the sequential loop: one script's
                # unexpected error must never erase the others' results.
                reason = f"self-check error while testing this script: {exc}"
            with results_lock:
                results[index] = reason
            if deadline is not None and (time.monotonic() - start) > deadline:
                stop.set()

    threads: list[threading.Thread] = []
    for _ in range(min(SWEEP_WORKERS, len(siblings)) - 1):
        thread = threading.Thread(target=_worker, daemon=True)
        try:
            thread.start()
        except RuntimeError:
            break  # no more threads available: the ones already started, plus this one, drain the queue
        threads.append(thread)
    # This thread is a worker too, so the sweep still runs (sequentially) if no extra thread could be started.
    _worker()
    for thread in threads:
        thread.join()
    failures = [(siblings[i].name, reason) for i, reason in sorted(results.items()) if reason is not None]
    return failures, len(results), len(siblings)


def emit_context(message: str) -> None:
    print(
        json.dumps(
            {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": message}},
            ensure_ascii=True,
        )
    )


def emit_warning(
    failures: list[tuple[str, str]],
    truncated: bool = False,
    checked: int = 0,
    total: int = 0,
    extra: str = "",
) -> None:
    parts = []
    if failures:
        failing_desc = ", ".join(f"{name} ({reason})" for name, reason in failures)
        parts.append(
            f"{len(failures)} hook script(s) failed to import under {INTERPRETER}: {failing_desc}."
        )
    if truncated:
        parts.append(
            f"Sweep truncated by its internal time budget after checking {checked} of "
            f"{total} sibling script(s); the rest were not checked this run."
        )
    message = "CRAFTFLOW SELF-CHECK: " + " ".join(parts) + " Plugin functionality may be degraded." + extra
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": message,
                }
            },
            ensure_ascii=True,
        )
    )


def emit_low_count_warning(discovered_count: int, floor: int, extra: str = "") -> None:
    message = (
        f"CRAFTFLOW SELF-CHECK: only {discovered_count} sibling hook script(s) discovered "
        f"(expected at least {floor}) -- this most likely means the self-check's own "
        f"directory resolution is broken, not that every other hook script is genuinely "
        f"missing. Plugin functionality may be degraded." + extra
    )
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": message,
                }
            },
            ensure_ascii=True,
        )
    )


def emit_discovery_error_warning(reason: str, extra: str = "") -> None:
    message = (
        f"CRAFTFLOW SELF-CHECK: could not enumerate sibling hook scripts ({reason}) -- "
        f"this self-check could not run this session. Plugin functionality may be degraded." + extra
    )
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": message,
                }
            },
            ensure_ascii=True,
        )
    )


def main() -> int:
    try:
        self_path = Path(__file__).resolve()
        scripts_dir = self_path.parent
        started = time.monotonic()
        notes = [n for n in (check_policy(scripts_dir), check_version_drift(scripts_dir.parent)) if n]
        extra = "".join(" " + n for n in notes)
        spent = time.monotonic() - started
        siblings, discovery_error = discover_sibling_scripts(
            scripts_dir, self_path, timeout=DISCOVERY_TIMEOUT_SECONDS
        )
        if discovery_error is not None:
            emit_discovery_error_warning(discovery_error, extra)
            return 0
        registered = hook_registered_names(scripts_dir.parent)
        if registered is not None:
            siblings = [p for p in siblings if p.name in registered]
        if len(siblings) < MIN_EXPECTED_SIBLING_SCRIPTS:
            emit_low_count_warning(len(siblings), MIN_EXPECTED_SIBLING_SCRIPTS, extra)
            return 0
        failures, checked, total = run_selfcheck(
            scripts_dir, siblings, deadline=max(0.0, SELFCHECK_TIME_BUDGET_SECONDS - spent)
        )
        truncated = checked < total
        if failures or truncated:
            emit_warning(failures, truncated=truncated, checked=checked, total=total, extra=extra)
        elif notes:
            emit_context(" ".join(notes))
        return 0
    except Exception:
        # Never let the checker itself crash or block the SessionStart hook chain.
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
