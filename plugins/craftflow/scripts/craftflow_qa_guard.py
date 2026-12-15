#!/usr/bin/env python3
"""PreToolUse hook: QA isolation guard shell (ADR-0075 AD-8, SPEC-0035 FR-012). A sibling of craftflow_pretooluse_guard.py.

Impure shell around the pure core (craftflow_qa_guard_core.decide): reads the stdin payload, finds the live QA workflow,
logs, and prints a PreToolUse deny. It is fully off when no QA workflow is live for this run: nothing is imported beyond
the standard library's json/os/re/sys, nothing is written, the answer is allow.

Engagement:
  Claude Code: a `.craftflow/state/workflows/*.json` artifact with workflow_type QA and session_id equal to the payload's,
    modified in the last 72 h, among the 100 newest by mtime, with no memory_finalized / workflow_failed /
    workflow_completed event in its `.events.jsonl`. The newest wins.
  Cursor (CURSOR_PLUGIN_ROOT set by craftflow_cursor_adapter.bridge_env): `.craftflow/state/cursor-wf.json` with
    type QA and a wf naming an unfinished QA artifact. The adapter forwards no flags, so the host is read from the
    environment, never from an argument.
A corrupt artifact or anchor never engages the guard and logs `qa_guard_skipped`, and so does a QA anchor whose wf is
malformed (`anchor-bad-wf`) or names no artifact (`anchor-dangling`); a missing anchor is the normal no-QA state and logs
nothing. A live run whose `Denied reads:` entries the grammar rejects logs `denied-reads-malformed` (still engaged). Not
logged, to keep the disengaged path free: no project root found (the guard cannot log without one). `config/hook-mode.json` `qaGuard` is
`block` (shipped; any other value but `audit` also blocks) or `audit` (log only).
"""
import json
import os
import re
import sys
import time

from craftflow_host_payload import deny_note, normalize as normalize_host_payload

TOOLS = frozenset(("Read", "Grep", "Glob", "Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"))
WINDOW_SECONDS = 72 * 3600
NEWEST_ARTIFACTS = 100
FINISHED_EVENTS = ("memory_finalized", "workflow_failed", "workflow_completed")
QA_TYPE = re.compile(rb'"workflow_type"\s*:\s*"QA"')
WF_ID = re.compile(r"^wf-[A-Za-z0-9-]{1,160}$")
DEFAULT_QA_HOME = "~/.craftflow/qa"
REASON_LOG_CAP = 300


class Corrupt(Exception):
    """A state file the guard cannot read: it never engages the guard and is logged as qa_guard_skipped."""

    def __init__(self, reason, wf=None):
        super().__init__(reason)
        self.reason, self.wf = reason, wf


def is_cursor_host(env=None):
    """Same answer as craftflow_hooklib.is_cursor_host (a test pins the parity). Inlined: importing the hook library
    costs more than the whole disengaged latency budget."""
    return bool((os.environ if env is None else env).get("CURSOR_PLUGIN_ROOT"))


def project_root(cwd):
    """First directory at or above the payload cwd, else CLAUDE_PROJECT_DIR, that holds `.craftflow/state`."""
    for base in (cwd, os.environ.get("CLAUDE_PROJECT_DIR")):
        if not isinstance(base, str) or not os.path.isabs(base):
            continue
        path = os.path.normpath(base)
        while True:
            if os.path.isdir(os.path.join(path, ".craftflow", "state")):
                return path
            parent = os.path.dirname(path)
            if parent == path:
                break
            path = parent
    return None


def _finished(workflows, wf):
    path = os.path.join(workflows, wf + ".events.jsonl")
    try:
        with open(path, "rb") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return False
    except OSError:
        raise Corrupt("unreadable-events", wf)
    for line in lines:
        if not any(name.encode() in line for name in FINISHED_EVENTS):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("event") in FINISHED_EVENTS:
            return True
    return False


def _live_record(root, wf, data):
    intent = data.get("intent")
    constraints = intent.get("constraints") if isinstance(intent, dict) else None
    return {
        "wf": wf,
        "phase_cursor": data.get("phase_cursor"),
        "constraints": constraints if isinstance(constraints, list) else [],
        "project_root": root,
        "qa_home": os.path.expanduser(os.environ.get("CRAFTFLOW_QA_HOME") or DEFAULT_QA_HOME),
    }


def live_claude(root, session_id, skip):
    """The newest unfinished QA artifact of this session among the 100 newest modified in the last 72 h, else None."""
    if not isinstance(session_id, str) or not session_id:
        return None
    workflows = os.path.join(root, ".craftflow", "state", "workflows")
    try:
        entries = [e for e in os.scandir(workflows) if e.name.endswith(".json")]
    except FileNotFoundError:
        return None
    cutoff = time.time() - WINDOW_SECONDS
    dated = []
    for entry in entries:
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            continue
        if mtime >= cutoff:
            dated.append((mtime, entry))
    dated.sort(key=lambda pair: pair[0], reverse=True)
    for _mtime, entry in dated[:NEWEST_ARTIFACTS]:
        wf = entry.name[:-len(".json")]
        try:
            with open(entry.path, "rb") as fh:
                raw = fh.read()
            if not QA_TYPE.search(raw):
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                raise Corrupt("corrupt-artifact", wf)
            if not isinstance(data, dict) or data.get("workflow_type") != "QA" or data.get("session_id") != session_id:
                continue
            if _finished(workflows, wf):
                continue
            return _live_record(root, wf, data)
        except Corrupt as exc:
            skip(exc.reason, exc.wf)
        except OSError:
            skip("unreadable-artifact", wf)
    return None


def live_cursor(root, skip):
    """The QA artifact the Cursor anchor names, when the anchor is type QA and that workflow is unfinished."""
    anchor_path = os.path.join(root, ".craftflow", "state", "cursor-wf.json")
    try:
        with open(anchor_path, "rb") as fh:
            anchor = json.loads(fh.read())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        skip("corrupt-anchor", None)
        return None
    if not isinstance(anchor, dict) or anchor.get("type") != "QA":
        return None
    wf = anchor.get("wf")
    if not isinstance(wf, str) or not WF_ID.match(wf):
        skip("anchor-bad-wf", None)
        return None
    workflows = os.path.join(root, ".craftflow", "state", "workflows")
    try:
        with open(os.path.join(workflows, wf + ".json"), "rb") as fh:
            data = json.loads(fh.read())
        if not isinstance(data, dict) or data.get("workflow_type") != "QA" or _finished(workflows, wf):
            return None
        return _live_record(root, wf, data)
    except FileNotFoundError:
        skip("anchor-dangling", wf)
        return None
    except Corrupt as exc:
        skip(exc.reason, exc.wf)
    except (OSError, ValueError):
        skip("corrupt-artifact", wf)
    return None


def _hooklib(root):
    """The shared hook library, loaded only when something must be logged or the mode read (never on the allow path)."""
    os.environ["CLAUDE_PROJECT_DIR"] = root
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import craftflow_hooklib
    return craftflow_hooklib


def emit_deny(reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason + deny_note()}}))


def enforce(payload, root, live, skip):
    """Decide, log, and deny (block mode) while a QA workflow is live. Fail closed: a failure to decide denies.
    `Denied reads:` entries the grammar rejects come back as `warnings` and are logged as qa_guard_skipped (guard still on)."""
    tool = payload.get("tool_name")
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else root
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import craftflow_qa_guard_core
        result = craftflow_qa_guard_core.decide(tool, payload.get("tool_input"), cwd, live)
    except Exception as exc:  # the core is total; this only covers a failed import, and a live run must not slip past it
        result = {"decision": "deny", "reason": "qa-guard-error: %s: %s" % (exc.__class__.__name__, exc)}
    if result.get("warnings"):
        skip("denied-reads-malformed", live["wf"])
    if result["decision"] != "deny":
        return
    reason = result["reason"]
    mode = "block"
    try:
        lib = _hooklib(root)
        mode = "audit" if lib.load_mode().get("qaGuard") == "audit" else "block"
        lib.log_event("qa_guard_denied", {
            "tool": tool, "code": reason.split(":", 1)[0], "reason": reason[:REASON_LOG_CAP], "wf": live["wf"],
            "phase": live["phase_cursor"], "mode": mode, "host": "cursor" if is_cursor_host() else "claude",
            "session_id": payload.get("session_id"),
        })
    except Exception:  # logging and the mode file must never turn a deny into an allow
        mode = "block"
    if mode != "audit":
        emit_deny(reason)


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (ValueError, OSError):
        return 0
    payload = normalize_host_payload(payload)
    if not isinstance(payload, dict) or payload.get("tool_name") not in TOOLS:
        return 0
    root = project_root(payload.get("cwd"))
    if root is None:
        return 0

    def skip(reason, wf):
        try:
            _hooklib(root).log_event("qa_guard_skipped", {"reason": reason, "wf": wf, "host": "cursor" if is_cursor_host() else "claude"})
        except Exception:  # a logging failure must not change the allow
            pass

    try:
        live = live_cursor(root, skip) if is_cursor_host() else live_claude(root, payload.get("session_id"), skip)
    except Exception as exc:  # an unexpected scan failure cannot show a QA run is live: allow, and say so
        skip("scan-error:" + exc.__class__.__name__, None)
        return 0
    if live is not None:
        enforce(payload, root, live, skip)
    return 0


if __name__ == "__main__":
    sys.exit(main())
