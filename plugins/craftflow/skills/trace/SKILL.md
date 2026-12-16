---
name: trace
description: "Use to log every agent decision and its reason in this session to a markdown file, updated each turn."
allowed-tools: Bash, PowerShell, Read
---

# craftflow Trace

Turns on a decision report for the session you are in. After every turn a Stop hook rewrites
`.craftflow/traces/<date>-<session>.md` from this session's own transcript and its subagents' transcripts: every
route, lane, subagent spawn, guard denial, retry, skip, test run, verdict and tool call, with the reason the agent gave.
It runs no extra model and costs no tokens. The file is always current up to the last finished turn; closing the
session writes it a last time and ends tracing.

**Does NOT go through craftflow-router.** It only flips a switch; the user's task, before or after it, is routed as usual.

## Step 1 — Resolve the script

`SKILL_FILE` is this skill's own SKILL.md (`<Base directory for this skill>/SKILL.md`). `PY` is `python` on Windows
(where `python3` may open the Store) and `python3` elsewhere. Run:

```bash
PY -c "import pathlib,sys; p=pathlib.Path(sys.argv[1]).expanduser().resolve().parents[2]/'scripts'/'craftflow_trace.py'; print(p if p.is_file() else '')" "<SKILL_FILE>"
```

A non-empty output is `SCRIPT`. If it is empty, say that craftflow:trace needs the whole craftflow plugin (skill plus
`scripts/`), to update the plugin, and stop.

## Step 2 — Run it

| User says | Command |
|---|---|
| `/craftflow:trace`, "trace this", "start tracing", "trace on" | `PY "$SCRIPT" on` |
| "trace off", "stop tracing" | `PY "$SCRIPT" off` |
| "trace status", "where is the trace" | `PY "$SCRIPT" status` |

Show the script's output in one or two lines. After `on`, add that the report appears after this turn ends and is
rewritten after each turn.

If the user gave a task together with the command ("trace: add a --json flag"), turn tracing on first, then handle the
task as a normal request: it goes through craftflow-router like any other.

## Notes

- Reasons from thinking appear only when Claude Code saved thinking summaries for the session. When it did not, the
  report says so and the reasons come from the agents' visible text.
- One traced session per project at a time: `on` in another session moves tracing there.
- Never edit or delete the reports or the marker yourself; `off` is the only way to stop.
