#!/usr/bin/env python3
"""/craftflow:trace: write a decisions report for the current Claude Code or Cursor session after every turn.

  craftflow_trace.py on [--project DIR]     start tracing: the next session to finish a turn in DIR claims it
  craftflow_trace.py off [--project DIR]    stop tracing (the report stays)
  craftflow_trace.py status [--project DIR] print the marker and the report path, if any
  craftflow_trace.py hook                   Stop / SessionEnd hook: reads the hook payload on stdin
  craftflow_trace.py < payload               the same, as Cursor's adapter calls it (no arguments, piped stdin)

The marker is <repo>/.craftflow/traces/active.json. `on` writes it without a session id, because a skill does not know
its own session; the first Stop hook in that project claims it, and from then on only that session writes. Each Stop
rewrites .craftflow/traces/<date>-<session>.md from the session's transcript (craftflow_session_trace.py), so the file
is always current up to the last finished turn. SessionEnd writes it once more and removes the marker. The hook only
parses files and calls no model, so tracing costs no tokens. It never blocks: every failure exits 0.
In Cursor a chat is named by conversation_id (its transcript's file name), and there is no SessionEnd: the marker stays
until `off`. Nothing from the payload is saved except the chat id and the model name.
"""
import json
import os
import sys

MARKER = os.path.join(".craftflow", "traces", "active.json")


def find_marker(start):
    """The active.json above start (start included), or None. No git call: the hook must be cheap when tracing is off."""
    d = os.path.abspath(start or ".")
    for _ in range(40):
        p = os.path.join(d, MARKER)
        if os.path.isfile(p):
            return p
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
    return None


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


def report_path(marker, session_id, since):
    day = (since or "")[:10] or "undated"
    return os.path.join(os.path.dirname(marker), f"{day}-{str(session_id)[:8]}.md")


def _repo_root(project):
    import subprocess
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=project, capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return os.path.abspath(project)


def cmd_on(project):
    import datetime
    root = _repo_root(project)
    traces = os.path.join(root, ".craftflow", "traces")
    os.makedirs(traces, exist_ok=True)
    gi = os.path.join(traces, ".gitignore")
    if not os.path.isfile(gi):
        with open(gi, "w", encoding="utf-8") as fh:
            fh.write("*\n")
    marker = os.path.join(root, MARKER)
    old = _read(marker)
    if old.get("session_id"):
        print(f"Tracing was on for session {old['session_id'][:8]}; it now moves to the next session that finishes a turn here.")
    since = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_json(marker, {"session_id": None, "since": since})
    print(f"Tracing on. After each turn the report is rewritten in {traces}{os.sep}<date>-<session>.md")
    return 0


def cmd_off(project):
    marker = find_marker(_repo_root(project))
    if not marker:
        print("Tracing is already off.")
        return 0
    data = _read(marker)
    os.remove(marker)
    if data.get("session_id"):
        print(f"Tracing off. Report: {report_path(marker, data['session_id'], data.get('since'))}")
    else:
        print("Tracing off (no turn had finished yet, so there is no report).")
    return 0


def cmd_status(project):
    marker = find_marker(_repo_root(project))
    if not marker:
        print("Tracing is off.")
        return 0
    data = _read(marker)
    sid = data.get("session_id")
    print(json.dumps({"tracing": True, "session_id": sid, "since": data.get("since"),
                      "report": report_path(marker, sid, data.get("since")) if sid else None}, indent=2))
    return 0


def write_report(marker, data, transcript, model=""):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import importlib
    trace = importlib.import_module("craftflow_session_trace")
    out = report_path(marker, data["session_id"], data.get("since"))
    md = trace.render(transcript, data["session_id"], data.get("since") or "", model)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(md)
    os.replace(tmp, out)
    return out


def cmd_hook(stdin_text):
    try:
        payload = json.loads(stdin_text or "{}")
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    marker = find_marker(payload.get("cwd") or os.getcwd())
    if not marker:
        return 0  # tracing off: the common, cheap path
    sid = payload.get("conversation_id") or payload.get("session_id")  # Cursor: conversation_id names the chat
    transcript = payload.get("transcript_path")
    if not sid or not transcript or not os.path.isfile(transcript):
        return 0
    data = _read(marker)
    if not data.get("session_id"):
        data["session_id"] = sid  # the session that ran /craftflow:trace on is the next one to finish a turn here
        _write_json(marker, data)
    if data["session_id"] != sid:
        return 0
    try:
        model = payload.get("model")
        write_report(marker, data, transcript, model if isinstance(model, str) else "")
    except Exception as e:  # a report bug must never disturb the session
        sys.stderr.write(f"craftflow trace: report not written: {e!r}\n")
    if payload.get("hook_event_name") == "SessionEnd":
        try:
            os.remove(marker)
        except OSError:
            pass
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cmd = argv[0] if argv else ""
    project = argv[argv.index("--project") + 1] if "--project" in argv[:-1] else "."
    if cmd == "hook" or (not argv and sys.stdin is not None and not sys.stdin.isatty()):
        try:
            return cmd_hook(sys.stdin.read())
        except Exception:  # fail open, never block a turn
            return 0
    if cmd in ("on", "off", "status"):
        return {"on": cmd_on, "off": cmd_off, "status": cmd_status}[cmd](project)
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
