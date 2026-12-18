# 4b. PLAN Workflow — Brainstorming (Inline) + Dispatched Planner/Reviewer Loop

(moved verbatim from SKILL.md; the section number is kept so `§ 4b` references resolve here)

This file is fully self-contained for PLAN, exactly as § 4a is for BUILD's worktree
mechanics. Do not go looking for more detail elsewhere — in particular, see the warning
at the end of this section.

**Step 1 — brainstorming runs INLINE, not dispatched.** Read
`{CF}/skills/brainstorming/SKILL.md` directly (this
is the same Skill() override as § 9: read the file, follow it inline) and run it in the
router's own turn. This is a deliberate exception to § 10's "always dispatch via Task"
rule: brainstorming's own SKILL.md calls `AskUserQuestion` to clarify scope and lock in
design tradeoffs with the real user — a Task-dispatched `generalPurpose` subagent has no
channel back to the actual user, so this phase cannot be delegated. Brainstorming ends
when a design doc is saved (typically `docs/plans/{date}-{slug}-design.md`).

**Step 2 — planner is dispatched via a REAL `Task` call.** The instant brainstorming's
design doc is saved, stop working inline. Build the § 5 dispatch prompt for
`planner` (agent file: `{CF}/agents/planner.md`),
referencing the design doc path in the `## Requirements` field, and invoke `Task` exactly
as § 5 describes for every other phase. Do not write the plan file yourself in the
router's own turn — that is `planner`'s job, running in its own isolated subagent
context.

**Step 3 — plan-gap-reviewer is dispatched via a REAL `Task` call.** Same mechanism:
build the § 5 dispatch prompt (agent file:
`{CF}/agents/plan-gap-reviewer.md`), referencing the
saved plan file path, and invoke `Task`. This phase's entire value is a *fresh, unbiased*
read of the plan — dispatching it as an isolated subagent with no prior context is not
optional decoration, it is the anti-anchoring mechanism itself. Running plan-gap-review
inline in the same turn that wrote the plan defeats its purpose.

**Bounded review loop:** if plan-gap-reviewer's Router Contract shows
`REPLAN_NEEDED=true` or `BLOCKING_FINDINGS_COUNT>0`, re-dispatch `planner` via `Task`
ONE more time (2 planner passes max), appending the reviewer's findings to the
`## Requirements` field, then re-dispatch `plan-gap-reviewer`. If still blocked after 2
total plan-gap-reviewer passes, stop and follow § 6 "When a phase fails" (ask the user;
do not loop indefinitely).

**Do NOT consult Claude Code's own `craftflow-router/SKILL.md` or its
`references/plan-workflow.md` / `references/plan-bakeoff.md` /
`references/remediation-and-research.md` to figure out PLAN mechanics.** Those files describe Claude Code's `TaskCreate({...}) -> planner_task_id`
task-tracking system — a completely different mechanism from Cursor's real `Task` tool.
Their syntax superficially resembles the already-overridden-as-skippable
`TaskUpdate`/`TaskList`/`TaskGet` calls in § 9, but `TaskCreate` there is NOT one of
those overrides and must never be read as "this phase can just be done inline." If you
find yourself about to write a plan, or judge a plan, directly in the router's own turn
instead of via a real `Task()` call — stop. That is the exact regression this file was
rewritten to eliminate (see the file's own history note near the top). This file's own
§ 5 dispatch loop and the three steps above are the complete specification for PLAN.
