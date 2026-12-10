#!/usr/bin/env python3
"""Turn Cursor payload capture on or off for one project, and report what was captured.

  on      add craftflow_cursor_capture.py as the FIRST hook of every Cursor event in <project>/.cursor/hooks.json
  off     remove those entries again (captures are kept)
  report  summarize every capture-<label>.jsonl: which events fired per host, tool names, payload keys, and the
          adapter assumptions they confirm or break; --export-fixtures writes one sample payload per
          (host, event, tool) for the offline tests

Typical use (one label per host):
  python3 craftflow_cursor_capture_setup.py on --label ide      # then use Cursor's IDE agent in this project
  python3 craftflow_cursor_capture_setup.py on --label cli      # then run cursor-agent here
  python3 craftflow_cursor_capture_setup.py on --label cloud --portable   # commit .cursor/ on a test branch
  python3 craftflow_cursor_capture_setup.py on --label cli --format grok   # Grok Build (formerly Cursor)
  python3 craftflow_cursor_capture_setup.py report
  python3 craftflow_cursor_capture_setup.py off

--portable copies the capture script into <project>/.cursor/craftflow-capture/ and names it by a relative path,
because a Cloud Agent machine has no checkout of this plugin. The capture hook never prints and always exits 0.
"""

import argparse
import json
import os
import shutil
import sys
from collections import defaultdict
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "craftflow_cursor_capture.py"
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
MARKER = "craftflow_cursor_capture.py"
PORTABLE_DIR = Path(".cursor") / "craftflow-capture"

# Every hook event Cursor documents (late 2026). A name Cursor does not know is ignored by it.
ALL_EVENTS = (
    "sessionStart",
    "sessionEnd",
    "beforeSubmitPrompt",
    "preToolUse",
    "postToolUse",
    "postToolUseFailure",
    "subagentStart",
    "subagentStop",
    "beforeShellExecution",
    "afterShellExecution",
    "beforeMCPExecution",
    "afterMCPExecution",
    "beforeReadFile",
    "afterFileEdit",
    "beforeTabFileRead",
    "afterTabFileEdit",
    "afterAgentResponse",
    "afterAgentThought",
    "preCompact",
    "stop",
)
# Grok Build (Cursor's successor since 2026-11-30) runs only Claude-shaped matcher groups, from .grok/hooks/*.json.
GROK_EVENTS = (
    "SessionStart",
    "SessionEnd",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "PermissionDenied",
    "Notification",
    "SubagentStart",
    "SubagentStop",
    "PreCompact",
    "PostCompact",
    "Stop",
    "StopFailure",
    "StopCancelled",
)
GROK_FILE = Path(".grok") / "hooks" / "craftflow-capture.json"
SHELL_EVENTS = (
    "preToolUse",
    "postToolUse",
    "beforeShellExecution",
    "afterShellExecution",
    "PreToolUse",
    "PostToolUse",
)


def default_python():
    return "python" if os.name == "nt" else "python3"


def capture_dir(project):
    return project / ".craftflow" / "state" / "cursor-capture"


def load_hooks(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "hooks": {}}
    except ValueError as exc:
        raise SystemExit(
            "refusing to touch %s: it is not valid JSON (%s)" % (path, exc)
        )
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise SystemExit(
            "refusing to touch %s: expected an object with a 'hooks' object" % path
        )
    data.setdefault("version", 1)
    data.setdefault("hooks", {})
    return data


def write_hooks(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def strip_capture(hooks):
    removed = 0
    for event in list(hooks):
        entries = hooks[event]
        if not isinstance(entries, list):
            continue
        kept = [
            e
            for e in entries
            if not (isinstance(e, dict) and MARKER in str(e.get("command", "")))
        ]
        removed += len(entries) - len(kept)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    return removed


def cmd_on(args):
    if args.format == "grok":
        return cmd_on_grok(args)
    project = Path(args.project).resolve()
    hooks_path = project / ".cursor" / "hooks.json"
    data = load_hooks(hooks_path)
    strip_capture(data["hooks"])
    if args.portable:
        target = project / PORTABLE_DIR / SCRIPT.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SCRIPT, target)
        script_ref = (PORTABLE_DIR / SCRIPT.name).as_posix()
    else:
        script_ref = '"%s"' % SCRIPT.as_posix()
    events = (
        ALL_EVENTS
        if not args.events
        else tuple(e.strip() for e in args.events.split(",") if e.strip())
    )
    for event in events:
        entry = {"command": "%s %s --event %s" % (args.python, script_ref, event)}
        data["hooks"].setdefault(event, []).insert(0, entry)
    write_hooks(hooks_path, data)
    cdir = capture_dir(project)
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "label").write_text(args.label + "\n", encoding="utf-8")
    print(
        "capture on: %d events in %s, label %r, output %s"
        % (len(events), hooks_path, args.label, cdir)
    )
    if args.portable:
        print(
            "portable: commit .cursor/hooks.json and %s on a TEST branch only"
            % PORTABLE_DIR.as_posix()
        )
    return 0


def cmd_on_grok(args):
    """Grok Build: a project hooks file of matcher groups (no matcher = every tool) for each Grok event."""
    project = Path(args.project).resolve()
    events = (
        GROK_EVENTS
        if not args.events
        else tuple(e.strip() for e in args.events.split(",") if e.strip())
    )
    script_ref = '"%s"' % SCRIPT.as_posix()
    hooks = {
        event: [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": "%s %s --event %s"
                        % (args.python, script_ref, event),
                    }
                ]
            }
        ]
        for event in events
    }
    target = project / GROK_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"hooks": hooks}, indent=2) + "\n", encoding="utf-8")
    cdir = capture_dir(project)
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "label").write_text(args.label + "\n", encoding="utf-8")
    print(
        "capture on (grok): %d events in %s, label %r, output %s"
        % (len(events), target, args.label, cdir)
    )
    print(
        "project hooks run only in a trusted folder: /hooks-trust, or GROK_FOLDER_TRUST=0 for a test run"
    )
    return 0


def cmd_off(args):
    project = Path(args.project).resolve()
    hooks_path = project / ".cursor" / "hooks.json"
    if hooks_path.exists():
        data = load_hooks(hooks_path)
        removed = strip_capture(data["hooks"])
        write_hooks(hooks_path, data)
    else:
        removed = 0
    grok_file = project / GROK_FILE
    if grok_file.exists():
        grok_file.unlink()
        removed += 1
    portable = project / PORTABLE_DIR
    if portable.is_dir():
        shutil.rmtree(portable)
    print(
        "capture off: %d entries removed from %s (captures kept in %s)"
        % (removed, hooks_path, capture_dir(project))
    )
    return 0


def read_records(cdir):
    records = []
    for path in sorted(cdir.glob("capture-*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                records.append(rec)
    return records


def template_events():
    try:
        return sorted(
            json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))[
                "hooks"
            ]
        )
    except (OSError, ValueError, KeyError):
        return []


def build_report(records):
    labels = sorted({r.get("label", "unlabeled") for r in records})
    counts = defaultdict(lambda: defaultdict(int))
    tools = defaultdict(lambda: defaultdict(set))
    keys = defaultdict(set)
    mismatched = set()
    versions = defaultdict(set)
    for r in records:
        label, event = r.get("label", "unlabeled"), r.get("registered_event", "unknown")
        counts[event][label] += 1
        if r.get("tool_name"):
            tools[label][event].add(str(r["tool_name"]))
        keys[event].update(r.get("top_keys") or [])
        pe = r.get("payload_event")
        if pe and pe != event:
            mismatched.add("%s -> payload says %s" % (event, pe))
        if r.get("cursor_version"):
            versions[label].add(str(r["cursor_version"]))
    lines = [
        "# Cursor hook capture report",
        "",
        "%d records, hosts: %s" % (len(records), ", ".join(labels) or "none"),
        "",
    ]
    lines += [
        "## Events fired (count per host)",
        "",
        "| event | " + " | ".join(labels) + " |",
    ]
    lines.append("|---|" + "---|" * len(labels))
    for event in ALL_EVENTS + tuple(sorted(set(counts) - set(ALL_EVENTS))):
        lines.append(
            "| %s | %s |"
            % (event, " | ".join(str(counts[event].get(l, 0)) for l in labels))
        )
    lines += ["", "## Craftflow template events that never fired", ""]
    for label in labels:
        missing = [e for e in template_events() if not counts[e].get(label)]
        lines.append(
            "- %s: %s" % (label, ", ".join(missing) if missing else "none (all fired)")
        )
    lines += ["", "## Tool names seen", ""]
    for label in labels:
        for event in sorted(tools[label]):
            lines.append(
                "- %s / %s: %s" % (label, event, ", ".join(sorted(tools[label][event])))
            )
    shell_names = sorted(
        {t for label in labels for e in SHELL_EVENTS for t in tools[label].get(e, ())}
    )
    lines += ["", "## Adapter assumptions", ""]
    lines.append(
        "- Shell tool name (adapter maps `Shell` to `Bash`): seen %s"
        % (", ".join(shell_names) or "nothing yet")
    )
    lines.append(
        "- preToolUse payload keys: %s"
        % (", ".join(sorted(keys.get("preToolUse", ()))) or "never fired")
    )
    lines.append(
        "- stop payload keys: %s"
        % (", ".join(sorted(keys.get("stop", ()))) or "never fired")
    )
    lines.append(
        "- payload event name differs from registered name: %s"
        % ("; ".join(sorted(mismatched)) or "never")
    )
    lines.append(
        "- Cursor versions: %s"
        % (
            ", ".join(
                "%s=%s" % (l, "/".join(sorted(v))) for l, v in sorted(versions.items())
            )
            or "not reported"
        )
    )
    lines += ["", "## Payload keys per event", ""]
    for event in sorted(keys):
        lines.append("- %s: %s" % (event, ", ".join(sorted(keys[event]))))
    return "\n".join(lines) + "\n"


def export_fixtures(records, out):
    written = 0
    seen = set()
    for r in records:
        label = r.get("label", "unlabeled")
        event = r.get("registered_event", "unknown")
        tool = str(r.get("tool_name") or "")
        key = (label, event, tool)
        if key in seen:
            continue
        seen.add(key)
        name = (
            event
            + (
                "-" + "".join(c for c in tool if c.isalnum() or c in "._-")
                if tool
                else ""
            )
            + ".json"
        )
        target = Path(out) / label / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(r.get("payload"), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        written += 1
    return written


def cmd_report(args):
    cdir = Path(args.dir) if args.dir else capture_dir(Path(args.project).resolve())
    records = read_records(cdir)
    text = build_report(records)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print("report written to %s" % args.out)
    else:
        sys.stdout.write(text)
    if args.export_fixtures:
        print(
            "%d fixture payloads written under %s"
            % (export_fixtures(records, args.export_fixtures), args.export_fixtures)
        )
    return 0 if records else 1


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    on = sub.add_parser("on")
    on.add_argument(
        "--label", required=True, choices=("ide", "cli", "cloud", "cli-smoke")
    )
    on.add_argument(
        "--format",
        choices=("cursor", "grok"),
        default="cursor",
        help="cursor: .cursor/hooks.json flat entries; grok: .grok/hooks/craftflow-capture.json matcher groups",
    )
    on.add_argument("--project", default=".")
    on.add_argument("--portable", action="store_true")
    on.add_argument("--python", default=default_python())
    on.add_argument(
        "--events",
        default="",
        help="comma-separated subset (default: every documented event)",
    )
    off = sub.add_parser("off")
    off.add_argument("--project", default=".")
    rep = sub.add_parser("report")
    rep.add_argument("--project", default=".")
    rep.add_argument("--dir", default="")
    rep.add_argument("--out", default="")
    rep.add_argument("--export-fixtures", default="")
    args = parser.parse_args(argv)
    return {"on": cmd_on, "off": cmd_off, "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
