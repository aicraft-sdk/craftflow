---
name: map
description: "Use to map a repo's architecture as an interactive, clickable page."
allowed-tools: Bash, PowerShell, Read, Write, Agent
---

# craftflow Map

Builds one interactive HTML page that shows how the code fits together, so a person can review the architecture
without getting lost: areas first, then modules, then files, with every arrow tied to a file and line.

**Does NOT go through craftflow-router.** It only reads the repository and writes under `.craftflow/architecture/`
(gitignored). It never runs repository code.

## Step 1 — Resolve the script

`SKILL_FILE` is this skill's own SKILL.md (Claude Code: `<Base directory for this skill>/SKILL.md`; Cursor:
`~/.cursor/skills/map/SKILL.md`). `PY` is `python` on Windows, `python3` elsewhere. Run:

```bash
PY -c "import pathlib,sys; p=pathlib.Path(sys.argv[1]).expanduser().resolve().parents[2]/'scripts'/'craftflow_map.py'; print(p if p.is_file() else '')" "<SKILL_FILE>"
```

Empty output: say that craftflow:map needs the whole craftflow plugin (skill plus `scripts/`) and stop.

## Step 2 — Scan (no model, no cost)

`PY "$SCRIPT" scan --root <repo root> [--area <sub-path>] [--exclude <comma list>]`. Pass `--area` when the user named a
path; add `--exclude` for generated or copied trees (for example fixtures) if the output shows them dominating. It
prints totals, the areas and `batches`: a balanced split of areas into at most 6 groups.

## Step 3 — Explorers (skip with `--no-agents`, or when this host has no subagent tool)

Read `references/explorer-prompt.md`. Start one read-only subagent per batch, all in one message, so they run
together. Model: `sonnet`; `opus` only if the user passed `--deep`. Never more than 6. Each returns strict JSON.

## Step 4 — Merge and render

Write `.craftflow/architecture/annotations.json` (shape: top of `scripts/craftflow_map.py`): a `summary` of at most 5
plain-language lines for someone new to the code, a `reading_order` of area ids, and the subagents' `areas`,
`modules` and `extra_edges`. Copy only what an agent backed with a `path:line`; do not add your own guesses. Then run
`PY "$SCRIPT" render --root <repo root>`. The script drops annotations that name no real file; report what it dropped.

## Step 5 — Reply

At most 5 lines: the path of `.craftflow/architecture/index.html`, the one-line summary, cycles and hotspots found, and
anything the page cannot see (`limits` in graph.json, a truncated scan, dropped annotations). Offer to open a part.
