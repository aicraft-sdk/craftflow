# 4a. Worktree Isolation (BUILD Default)

(moved verbatim from SKILL.md; the section number is kept so `§ 4a` references resolve here)

Every new BUILD workflow attempts to isolate file writes in a dedicated git worktree —
the same mechanism Claude Code's `craftflow-router/SKILL.md` uses (see its own "### Worktree
Isolation (BUILD Default)" section under `references/build-workflow.md`), adapted here for
Cursor's `Task`-dispatch model: instead of a `## Worktree` block appended to a
`TaskCreate()` description, the block is added to the per-phase dispatch prompt built in
§ 5.

1. **Creation.** At BUILD start, before any `Task` dispatch, resolve the project root:
   ```bash
   PROJECT_ROOT=$(git rev-parse --show-toplevel 2>/dev/null)
   TOPLEVEL_EXIT=$?
   ```
   - If `TOPLEVEL_EXIT == 0`: unchanged single-repo path, `PROJECT_ROOT` is set.
   - If `TOPLEVEL_EXIT != 0`: cwd is a multi-repo workspace root (not itself a git repo but
     containing immediate-child nested git repos). Resolve exactly per
     `{CF}/skills/_shared/router-protocol-multirepo.md` §
     "Router protocol: multi-repo workspace root resolution" (the "1a. Multi-repo workspace root
     resolution" step that `{CF}/skills/_shared/router-protocol.md` §
     "Resolve Project Root" points at; `Read()` that file now if you have not already this session): invoke the same
     `craftflow_resolve_workspace_root.py` helper (located via the same
     `installed_plugins.json` lookup) with `--cwd "$(pwd)" --request "<user request>"` (the Claude-only `--request-file` + session-scratchpad flow in router-protocol 1a does not apply on Cursor; `--request` still works here), and:
     - `DETERMINISTIC` → set `PROJECT_ROOT` to the returned `project_root`.
     - `AMBIGUOUS` → ask the user once which candidate repo this workflow targets (Cursor has
       no `AskUserQuestion` tool; use a plain chat prompt listing the `candidates` and wait for
       the user's reply before proceeding). This gate is never skipped/auto-answered.
     - `NO_REPO_FOUND` (or the script exits non-zero): skip worktree creation entirely — go
       directly to step 3 ("On failure") below, exactly like any other worktree-creation
       failure.

   Once `PROJECT_ROOT` is set, create the worktree via the Shell tool:
   ```bash
   SHORT_ID="{last 8 hex chars of the workflow UUID}"
   git worktree add "$PROJECT_ROOT/.claude/worktrees/wf-${SHORT_ID}" -b "worktree-wf-${SHORT_ID}"
   ```
   `SHORT_ID` is the same trailing 8-hex suffix already present in `wf_id`
   (`wf-{UTC_timestamp}-{8_hex_chars}`, see § 4 Step 4a) — the same convention Claude Code
   uses. Both platforms' worktrees live under `.claude/worktrees/` and cannot collide, since
   each workflow's UUID suffix is distinct.

2. **On success:** record in BOTH `cursor-wf.json` (§ 4b) and the main workflow artifact
   (§ 4c):
   - `worktree_mode: "auto_created"`
   - `worktree_path`: absolute, e.g. `{PROJECT_ROOT}/.claude/worktrees/wf-{SHORT_ID}`
   - `worktree_branch`: `worktree-wf-{SHORT_ID}`

3. **On failure** (any git error — shallow clone, detached HEAD, path conflict): set
   `worktree_mode: null` in both artifacts, log a note/event describing the failure, and
   continue in the main tree. Never block the workflow over worktree failure — same
   fallback philosophy as Claude Code's.

4. **Every dispatch prompt gains a `## Worktree` section** (§ 5's template), populated ONLY
   when `worktree_mode == "auto_created"`:
   ```
   ## Worktree
   WORKTREE_PATH: {worktree_path}
   All file reads, edits, and writes for this phase must be rooted at WORKTREE_PATH.
   Do not modify files outside WORKTREE_PATH.
   ```
   This is not optional decoration: a dispatched subagent starts with a clean context and
   receives nothing except what is in this prompt — omitting this section would silently
   leave the phase operating in the main tree instead of the isolated worktree, with no way
   for the subagent to discover the worktree existed at all.

5. **Merge + cleanup**, after `integration-verifier`'s dispatched subagent returns PASS on
   the final phase and BEFORE § 8 Memory Finalization:
   - `git merge worktree-wf-{SHORT_ID}` (run from the project root)
   - Remove the worktree: `git worktree remove {worktree_path} --force`
   - Delete the branch: `git branch -d worktree-wf-{SHORT_ID}`
   - Update `worktree_mode` to `"merged_and_removed"` in both artifacts
   - **Known gotcha** (documented in `.craftflow/state/project/patterns.md`'s Common
     Gotchas for worktree builders): if the worktree only has uncommitted changes (its
     branch points at the same commit as `main`), `git merge` reports "Already up to date"
     despite real changes existing on disk. In that case, copy the changed files directly
     into the main tree instead of relying on `git merge`, then still remove the worktree
     and delete the branch as normal.
   - On a genuine merge conflict (not the "Already up to date" case): stop, ask the user to
     resolve, and do not proceed to Memory Finalization.

**Empirical basis:** confirmed this session via real, live `cursor-agent -p --force --trust`
calls that cursor-agent's Shell tool can genuinely run `git worktree add <path> -b <branch>`
and `git worktree remove <path> --force` successfully (exit 0). Cursor's own native
worktree feature (the `/worktree` slash command, the Agents Window's per-tab worktrees,
`/in-cloud` background agents) is a DIFFERENT, session-level mechanism that does NOT apply
to `Task`-dispatched subagents — confirmed via official docs (cursor.com/docs/subagents
says nothing about worktree isolation for Task-dispatched subagents). This file's
cursor-router therefore creates and manages its own real git worktree via the plain Shell
tool, exactly like Claude Code's own router does via Bash — there is no shortcut via a
native Cursor feature.
