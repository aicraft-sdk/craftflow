---
name: corrections
description: "Use to review rule proposals mined from your corrections and PR comments: stage, list, approve or reject them."
allowed-tools: Bash, PowerShell, Read
---

# craftflow Corrections

Turns the times you redirected the agent, rejected a tool call or left a human PR review comment into rule proposals
you approve. A script finds and stages them; nothing is applied until you approve one. No model runs.

**Does NOT go through craftflow-router.** It only lists and records your decisions; a request to implement an approved
lint, hook or test rule is a normal development request and goes through craftflow-router.

## Step 1 — Resolve the script

`SKILL_FILE` is this skill's own SKILL.md: in Claude Code, `<Base directory for this skill>/SKILL.md`; in Cursor,
`~/.cursor/skills/corrections/SKILL.md`. `PY` is `python` on Windows, `python3` elsewhere. Run:

```bash
PY -c "import pathlib,sys; p=pathlib.Path(sys.argv[1]).expanduser().resolve().parents[2]/'scripts'/'craftflow_corrections_stage.py'; print(p if p.is_file() else '')" "<SKILL_FILE>"
```

An empty output means the plugin is incomplete: say craftflow:corrections needs the whole plugin (skill plus
`scripts/`), to update it (Cursor: re-run `install-cursor.sh`), and stop.

## Step 2 — Run it

| User says | Command |
|---|---|
| "corrections", "list proposals" | `PY "$SCRIPT" list` |
| "scan my corrections", "stage" | `PY "$SCRIPT" stage --transcripts <the host's transcript dir for this project>` (add `--repo OWNER/NAME --pr N` for PR comments) |
| "show 3fa9c1d20b" | `PY "$SCRIPT" show <id>` |
| "approve 3fa9c1d20b" | `PY "$SCRIPT" approve <id>` |
| "reject 3fa9c1d20b because ..." | `PY "$SCRIPT" reject <id> --reason "..."` |

Approve and reject only when the user names that id in this turn; never on your own. Show the script's output in
one or two lines. A `reviewer prose` approval adds one line to `.craftflow/state/project/patterns.md`; every other
mechanism is only marked approved, and the output says who acts next.
