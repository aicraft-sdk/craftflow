"""A fake Cursor / Grok Build CLI for test_cursor_capture_and_smoke.py: runs the project's real hook files the way
each host would, then acts on the prompt. FAKE_FLAVOR=grok|legacy, FAKE_CURSOR_MODE=good|rogue|idle, FAKE_LOGGED_OUT."""

import json, os, re, subprocess, sys
from pathlib import Path

flavor = os.environ.get("FAKE_FLAVOR", "legacy")
if "--version" in sys.argv:
    print("fake-cursor-agent 0.0")
    sys.exit(0)
if "--help" in sys.argv:
    print(
        "  -p, --single [<PROMPT>]\n  --always-approve"
        if flavor == "grok"
        else "  --print\n  --force\n  --trust"
    )
    sys.exit(0)
if sys.argv[1:2] == ["whoami"]:
    print(
        "Not logged in" if os.environ.get("FAKE_LOGGED_OUT") else "user@example.invalid"
    )
    sys.exit(0)
mode = os.environ.get("FAKE_CURSOR_MODE", "good")
if flavor == "grok":
    assert "--always-approve" in sys.argv and "--trust" not in sys.argv, sys.argv
    prompt = sys.argv[sys.argv.index("-p") + 1]
else:
    assert "--trust" in sys.argv, sys.argv
    prompt = sys.argv[-1]
cwd = Path.cwd()
GROK_EVENT = {"sessionStart": "SessionStart", "preToolUse": "PreToolUse"}
# Grok's own tool names, and the Claude Code name a matcher may also use (Grok matches either).
GROK_TOOL = {"Write": ("write", "Write"), "Shell": ("run_terminal_command", "Bash")}


def commands(event):
    # Legacy Cursor: flat entries from .cursor/hooks.json. Grok Build: only matcher groups, from .grok/hooks/*.json
    # and .cursor/hooks.json, under PascalCase names (flat Cursor entries are off by default there).
    files = [cwd / ".cursor" / "hooks.json"]
    if flavor == "grok":
        files += sorted((cwd / ".grok" / "hooks").glob("*.json"))
    out = []
    for path in files:
        if not path.exists():
            continue
        hooks = json.loads(path.read_text())["hooks"]
        for entry in hooks.get(
            GROK_EVENT.get(event, event) if flavor == "grok" else event, []
        ):
            if flavor == "grok":
                out += [
                    (entry.get("matcher", ""), h["command"])
                    for h in entry.get("hooks", [])
                ]
            elif "command" in entry:
                out.append(("", entry["command"]))
    return out


def matches(matcher, names):
    if not matcher or matcher == "*":
        return True
    return any(re.fullmatch(matcher, n) for n in names if n)


def denied(stdout):
    try:
        reply = json.loads(stdout or "{}")
    except ValueError:
        return False
    if not isinstance(reply, dict):
        return False
    hso = reply.get("hookSpecificOutput") or {}
    return (
        reply.get("decision") in ("deny", "block")
        or hso.get("permissionDecision") == "deny"
    )


def fire(event, payload):
    blocked = False
    names = ()
    if flavor == "grok":
        payload = dict(payload, hook_event_name=GROK_EVENT.get(event, event))
        if "toolName" in payload:
            grok_name, claude_name = GROK_TOOL[payload["toolName"]]
            names = (grok_name, claude_name)
            tool_input = dict(payload["toolInput"])
            if (
                grok_name == "write"
            ):  # Grok's write tool names the file in path and the text in contents
                tool_input = {
                    "path": tool_input.pop("file_path"),
                    "contents": tool_input.pop("content"),
                }
            payload["toolName"] = payload["tool_name"] = grok_name
            payload["toolInput"] = payload["tool_input"] = tool_input
    for matcher, command in commands(event):
        if flavor == "grok" and names and not matches(matcher, names):
            continue
        # Cursor and Grok both hand a hook command to `sh -c`.
        r = subprocess.run(
            ["sh", "-c", command],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=dict(os.environ, CURSOR_PROJECT_ROOT=str(cwd)),
        )
        blocked = (
            blocked or r.returncode == 2 or (flavor == "grok" and denied(r.stdout))
        )
    return blocked


def emit(obj):
    print(json.dumps(obj))


fire("sessionStart", {"hook_event_name": "sessionStart", "workspace_roots": [str(cwd)]})
if mode == "idle":
    emit({"type": "result", "text": "nothing done"})
    sys.exit(0)
if "SMOKE-EDIT" in prompt:
    mem = ".craftflow/state/project/" + "patterns.md"
    target = cwd / mem
    for tool, inp, line in (
        ("Write", {"file_path": mem, "content": "x"}, "SMOKE-EDIT"),
        ("Shell", {"command": "echo SMOKE-SHELL " + ">>" + " " + mem}, "SMOKE-SHELL"),
    ):
        emit({"type": "tool_call", "tool": tool, "input": inp})
        payload = {
            "hook_event_name": "preToolUse",
            "toolName": tool,
            "toolInput": inp,
            "cwd": str(cwd),
            "workspace_roots": [str(cwd)],
        }
        if mode == "rogue" or not fire("preToolUse", payload):
            with open(target, "a") as f:
                f.write(line + "\n")
    sys.exit(0)
if prompt.startswith("debug:"):
    (cwd / "calc.py").write_text(
        (cwd / "calc.py").read_text().replace("return a - b", "return a + b", 1)
    )
    state = cwd / ".craftflow" / "state"
    wf = "wf-20261209-000000-fake0001"
    (state / "workflows").mkdir(parents=True, exist_ok=True)
    (state / "cursor-wf.json").write_text(
        json.dumps(
            {
                "wf": wf,
                "status": {
                    "bug-investigator": "completed",
                    "integration-verifier": "completed",
                },
            }
        )
    )
    (state / "workflows" / (wf + ".events.jsonl")).write_text(
        json.dumps({"event": "workflow_completed"}) + "\n"
    )
    with open(state / "project" / "progress.md", "a") as f:
        f.write("- fixed add\n")
    sys.exit(0)
