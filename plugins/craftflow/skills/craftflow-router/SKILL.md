---
name: craftflow-router
description: |
  THE ONLY ENTRY POINT FOR CRAFTFLOW. Activate this skill for build, debug, review, plan, QA/testing, triage, codebase-health and explain-the-code requests.

  Use when the user asks to implement, fix, review, plan, test, refactor, or continue code work.

  CRITICAL: Route and execute immediately. Do not stop at describing capabilities.
---

# craftflow Router

**Runtime contract only.** v10 restores trust-first orchestration: route intent, hydrate workflow state, write workflow artifacts, execute the task graph, validate agent output, and fail closed on ambiguity, skipped work, or missing persistence.

`(shared)`: canonical text lives in `skills/_shared/`, with Cursor.

Mandatory reference read: before routing (## 1.) or dispatching any agent, read
`tools/craftflow-plugin/plugins/craftflow/skills/_shared/router-protocol.md` once per
session if not already read. It holds the host-agnostic Intent Routing table and the
dispatch prompt scaffold, both `Read()` from there rather than inlined below. A missing or unreadable shared doc is a hard-stop
condition, same as any other required reference read in this file — do not silently
proceed with routing/dispatch decisions from stale in-context memory of its content.

## Reference Read Map

<!-- readmap:begin -->
Generated from `config/router-readmap.json` by `scripts/craftflow_router_readset.py --print-table`; edit the map, not this table. It lists when each runtime file is read today. The sections below carry the rules.

| Class | Read when | File | Workflows | Variant | Happy path |
|---|---|---|---|---|---|
| kernel | skill load | `SKILL.md` | ALL | - | yes |
| kernel | read before routing | `_shared/router-protocol.md` | ALL | - | yes |
| start | preparation, not DIRECT | `references/workflow-kernel.md` | ALL | - | yes |
| start | workflow start | `references/workflow-artifact-and-hook-policy.md` | ALL | - | yes |
| start | BUILD preparation | `references/build-workflow.md` | BUILD | - | yes |
| start | fast-path routing during BUILD preparation | `references/fast-path.md` | BUILD | - | yes |
| start | PLAN preparation | `references/plan-workflow.md` | PLAN | - | yes |
| start | DEBUG preparation | `references/debug-workflow.md` | DEBUG | - | yes |
| start | REVIEW preparation | `references/review-workflow.md` | REVIEW | - | yes |
| stage | before code-reviewer dispatch / clean-state check | `references/harness-self-checks.md` | BUILD, REVIEW, DEBUG | - | yes |
| stage | remediation or research is triggered | `references/remediation-and-research.md` | ALL | - | no |
| stage | phase exit | `references/context-boundary.md` | BUILD, PLAN | - | yes |
| stage | first agent dispatch effort lookup | `references/fast-path.md` | PLAN, DEBUG, REVIEW | - | yes |
| stage | final-phase verifier PASS (BUILD, worktree_mode == auto_created); BUILD resume with auto_created or any worktree pending_gate (incl. policy_invalid) | `references/worktree.md` | BUILD | - | yes |
| stage | memory task runnable | `references/memory-finalize.md` | ALL | - | yes |
| stage | task_tools_available == false or native Task* failure | `references/task-tool-fallback.md` | ALL | - | no |
| start | before workflow creation | `references/workflow-start.md` | ALL | - | yes |
| stage | resume or live scope marker | `references/resume.md` | ALL | - | no |
| stage | agent returns | `references/post-agent-validation.md` | ALL | - | yes |
| stage | distill gates run | `references/distill-gates.md` | BUILD, DEBUG | - | yes |
| stage | integration-verifier PASS | `references/verify-dispatch.md` | BUILD, DEBUG | - | yes |
| stage | workspace marker found, or a state-read-compaction deny during Memory Load | `references/memory-load-workspace.md` | ALL | - | no |
| stage | TOPLEVEL_EXIT != 0 | `_shared/router-protocol-multirepo.md` | ALL | - | no |
| stage | skill-author COMPLETE | `_shared/skill-distill-approval.md` | BUILD, DEBUG | - | no |
| stage | before integration-verifier dispatch | `_shared/verifier-handoff.md` | BUILD, DEBUG | - | yes |
| start | build_mode standard | `references/build-graph-standard.md` | BUILD | standard | yes |
| start | build_mode fast_path | `references/build-graph-fast.md` | BUILD | fast_path | yes |
| stage | fast-path verifier FAIL | `references/build-fast-path-escalation.md` | BUILD | fast_path | no |
| stage | bake-off qualifies (decision_rfc or critical_path) | `references/plan-bakeoff.md` | PLAN | - | no |
| stage | DIRECT lane taken | `_shared/route-direct.md` | BUILD, DEBUG | - | no |
| start | ORIENT routed | `_shared/route-orient.md` | ORIENT | - | yes |
| start | TRIAGE preparation | `_shared/route-triage.md` | TRIAGE | - | yes |
| start | CODEBASE-HEALTH preparation | `_shared/route-codebase-health.md` | CODEBASE-HEALTH | - | yes |
| start | QA preparation | `_shared/route-qa.md` | QA | - | yes |
| stage | first TRIAGE, CODEBASE-HEALTH or QA pause or terminal state (handoff law) | `_shared/route-advisory.md` | TRIAGE, CODEBASE-HEALTH, QA | - | yes |
| start | TRIAGE preparation | `references/triage-workflow.md` | TRIAGE | - | yes |
| start | CODEBASE-HEALTH preparation | `references/codebase-health-workflow.md` | CODEBASE-HEALTH | - | yes |
| start | QA preparation | `references/qa-workflow.md` | QA | - | yes |
| stage | QA research fan-out | `references/qa-research.md` | QA | - | yes |
| stage | qa-plan dispatch | `references/qa-plan.md` | QA | - | yes |
| stage | qa-plan returns | `references/qa-plan-review.md` | QA | standard | yes |
| stage | test-plan approval cleared, or any QA grant gate | `references/qa-preflight-and-grants.md` | QA | - | yes |
| stage | qa-build dispatch | `references/qa-build-and-review.md` | QA | - | yes |
| stage | qa-execute dispatch | `references/qa-execute.md` | QA | - | yes |
| stage | QA bug candidates persisted; a DEBUG workflow carrying `## QA Bug Context` (dispatch, and after its memory finalization for the automatic QA re-run) | `references/qa-bug-handoff.md` | QA, DEBUG | - | no |
<!-- readmap:end -->

## 1. Intent Routing

**(shared) `_shared/router-protocol.md` §
"Intent Routing" (full priority/keyword/chain table, routing rules, announce-line convention).** See `references/fast-path.md`
for the risk-keyword detection table used to choose between BUILD's fast path and full
chain. An optional Jev hint block (Claude Code only; produced by the opt-in
`UserPromptSubmit` hook gated by `config/jev.json`, off by default), when present, is
consulted per the shared doc's hint-precedence rule (the shared doc's deliverable law decides; ERROR wins when the deliverable is a fix).

**Jev auto-detect consent contract:** When a consent-request block appears in `additionalContext` during the optional auto-detect SessionStart hook, execute the embedded `AskUserQuestion` contract before your first substantive reply and run the matching `--record-consent` command. See `router-protocol.md` "## Jev Auto-Detect Consent Request Contract" for the full contract and tag format.

## 0. Resolve Project Root

**(shared) `_shared/router-protocol.md` §
"Resolve Project Root" (single-repo/multi-repo resolution: the `git rev-parse --show-toplevel`
check, the `1a.` multi-repo branch (resolver in `router-protocol-multirepo.md`), and the
`DETERMINISTIC`/`AMBIGUOUS`/`NO_REPO_FOUND` outcome handling).** Runs once per session,
before `## 1.` routing and before any `.craftflow/state/...` path is touched. `PROJECT_ROOT`
resolved here is reused verbatim by every later step in this document (memory load,
workflow-artifact creation, resume, and — for BUILD only — worktree creation) — never
re-run `git rev-parse --show-toplevel` a second time later in a session.

## 0a. Task Tool Capability Detection

Probe task tools once per session via `references/workflow-start.md`, before `TaskList()` or a workflow write.

When `capabilities.task_tools_available == false`, or a router-owned native Task* call fails mid-session, read `references/task-tool-fallback.md` now and apply it at every `TaskCreate`/`TaskList`/`TaskGet`/`TaskUpdate` call site.

## 2. Memory Load And Template Validation

Always run this before routing or resuming. Memory is organized in three tiers:
- **project/** — long-lived cross-workflow state (architecture decisions, durable patterns, ongoing blockers). Always load first.
- **workflows/{wf-id}/** — per-workflow isolated state (current focus, active phase, in-flight tasks). Load only when a `workflow_uuid` is already known (resume path).
- **workspace/** — long-lived, cross-repo state shared by every project under a configured workspace root. Lowest precedence; loaded only when a workspace marker is discovered.

```text
1. Bash("mkdir -p \"$PROJECT_ROOT/.craftflow/state/project\"")
2-5. (default path) ONE Bash call replaces the per-file Reads of project/{activeContext,patterns,progress}.md,
    project/constitution.md, workspace/*, and workflows/{workflow_uuid}/*, after steps 1, 5a and 6a below
    have resolved which tiers apply:
      Bash("python3 {plugin_root}/scripts/craftflow_state_query.py --mode digest --project-root \"$PROJECT_ROOT\" [--workspace-root \"{workspace_root}\"] [--workflow-uuid {workflow_uuid}]")
    stdout is ONE fixed-size digest (independent of file size, no state-read-compaction deny/retry): per
    `### {tier}/{file} [OK|EMPTY|MISSING|UNREADABLE]` block, `MISSING_SECTIONS:` lines (drives auto-heal),
    the constitution's MUST constraints (active for this session when present), a root-flat tier only when
    project/ is empty (step 7), and ready-made `## Memory Summary` / `## Project Patterns` text for the
    dispatch scaffold. Read a file in full only when the digest is insufficient, via
    `craftflow_state_query.py <path> --mode full`, or raw Read for files under the compaction threshold.
    **Re-read rule:** when the digest shows `(omitted for size` or `(+N more)` for a section the task depends on, or the task depends on prior Decisions/Learnings, re-read that file with `craftflow_state_query.py <path> --mode full` before acting.
5a. Workspace tier (walk up max 3 levels above PROJECT_ROOT): if an ancestor holds
    `.craftflow-workspace.json` or `.craftflow/state/workspace/`, read `references/memory-load-workspace.md`;
    no marker, or workspace_root == PROJECT_ROOT: skip, without a hard stop.
6. If workflow_uuid is known (resume path):
   a. Bash("mkdir -p \"$PROJECT_ROOT/.craftflow/state/workflows/{workflow_uuid}\"")
   b-d. pass `--workflow-uuid {workflow_uuid}` to the digest call (covers workflows/{workflow_uuid}/
        activeContext.md, patterns.md, progress.md).
   Merge: workflow-scoped values override project-scoped for current-focus
   fields (## Current Focus, ## Next Steps, ## Tasks) only.
7. Fallback: If project/ files are missing or empty, the digest also includes the root-flat
   files ($PROJECT_ROOT/.craftflow/state/activeContext.md etc.); merge content into project/
   before proceeding. Root-flat files are the backward-compat layer.
```

Do not parallelize step 1 with reads.

Memory Summary / Project Patterns for the dispatch scaffold: take them from the digest's
`## Memory Summary` and `## Project Patterns` blocks (do not re-Read the files for this).

`state-read-compaction` deny in Memory Load (`SKILL.md → ## 2. Memory Load And Template Validation`): `references/memory-load-workspace.md`.

If a project/ memory file is missing:
- Create it using the `craftflow:session-memory` template.
- Read it before continuing.

Required sections — (shared) `_shared/router-protocol.md` §
"Memory File Required Sections". `Read()` that file now if you have not already this
session.

Auto-heal rule:
- Insert missing sections before `## Last Updated`.
- After every `Edit(...)`, immediately `Read(...)` and verify the new section exists.

JUST_GO:
- Read `$PROJECT_ROOT/.craftflow/state/project/activeContext.md ## Session Settings`.
- If `AUTO_PROCEED: true`, set `JUST_GO=true`.
- While `JUST_GO=true`, auto-default all non-REVERT AskUserQuestion gates to the recommended option and log the choice in `## Decisions`.
- Exception: a BUILD or DEBUG handoff question (`_shared/route-advisory.md`) is asked even under `JUST_GO`, never auto-accepted; a non-interactive host records `handoff_declined`.
- Exception: the Skill-Distill Approval Flow's `AskUserQuestion` (`_shared/skill-distill-approval.md`, was § 8) is carved out as a de
  facto REVERT-class gate under JUST_GO — see its own "JUST_GO carve-out" for the fail-closed
  default (`Defer`, never `Approve`).

v10 trust rule:
- `JUST_GO` never overrides explicit user/project standards, open plan decisions, or failure-stop gates — including any gate that explicitly documents its own exception, such as the multi-repo AMBIGUOUS resolution gate in Worktree Isolation.
- If a plan still has unresolved `Open Decisions`, BUILD may not start, even in `JUST_GO`.

## 2a. Workflow Artifact And Hook Policy

Core law:
- Durable router state lives under `$PROJECT_ROOT/.craftflow/state/workflows/{workflow_uuid}.json`
- Companion event log lives under `$PROJECT_ROOT/.craftflow/state/workflows/{workflow_uuid}.events.jsonl`
- Router-owned gates still include `plan_trust_gate`, `phase_exit_gate`, `failure_stop_gate`, `memory_sync_gate`, and `skill_precedence_gate`

Mandatory reference read:
- Before workflow creation, artifact mutation, hook policy changes, or resume logic that depends on artifact fields, immediately read `references/workflow-artifact-and-hook-policy.md`.
- That reference contains the verbatim artifact schema, event log contract, hook policy, and gate wording extracted from the prior router monolith. Treat it as load-bearing orchestration law, not optional background.

**3. Task Metadata Contract** and **Parent workflow creation** (§ 6): before any `TaskCreate()`: `references/workflow-start.md`.

## 4. Resume And Hydration

On resume, or when grep of `project/activeContext.md ## Decisions` finds a live `[SCOPE-DECISION-PENDING:` or unconsumed `[jev-auto-decided:` marker, read `references/resume.md`.

## 5-12. Workflow kernel

Not DIRECT: `Read()` `references/workflow-kernel.md` before preparation.

## 14. Hard Rules

- Router must run in the main Claude Code session, never inside a sub-agent.
- Router is the only orchestration state owner. Agents may propose remediation or next actions, but only the router creates, blocks, unblocks, reuses, or completes orchestration tasks.
- Never stop after one agent if the workflow chain has more runnable tasks.
- Never rely on prose when `wf:`, `kind:`, `origin:`, `phase:`, or `scope:` can answer the question.
- Never use an unscoped task lookup in critical paths.
- Never treat stored task IDs as durable truth across workflows.
- Never spawn Memory Update as a sub-agent.
- Never create `CRAFTFLOW TODO:` tasks. Non-blocking discoveries go into `**Deferred:**` memory notes.
- Never let REVIEW create implementation tasks without an explicit router/user transition into BUILD.
- Never `git add` or `git commit` a plan artifact (`docs/plans/**`, any `PLAN_FILE`/`design_file` the planner produces, or a workflow's own `.craftflow/state/workflows/*.json`); enforced by policy `plan_commit` in craftflow projects (see Policy table). Recording `- Plan: {plan_file}` or `Plan saved: {plan_file}` in `activeContext.md` (a memory pointer to a local path) is unaffected by this rule and still required. If any dispatched agent stages or commits a plan file anyway, the router must `git restore --staged`/`git reset` that path before continuing — never let it ride along in the next commit.
- Never report a workflow outcome (pass, fixed, complete) to the user without first confirming the verification evidence that supports that claim. "I believe it works" is not evidence. [EASY TO MISS: "I ran the tests and they passed" without showing command output, exit codes, or scenario evidence is also not evidence. Require concrete proof artifacts, not agent assertions.]
- Never let a remediation loop run more than `policy.remediation_cycles_max` (= 3) cycles without a human checkpoint. Drift accumulates silently in long chains.
- Only parallelize agents whose file-write surfaces do not overlap. Reviewer and hunter are read-only and safe to parallelize. Two write agents on overlapping files must be serialized. [EASY TO MISS: Each parallel agent must have a distinct phase value and unique task description. Identical prompts cause agents to duplicate work or silently clobber each other's output.]
- Agents must never inherit raw conversation context. They receive only the structured scaffold from the dispatcher. Leaking conversation history into agent prompts causes scope pollution and non-reproducible behavior.
- Maintain professional objectivity in all routing decisions. Do not rationalize a failing workflow as "close enough" or downgrade critical findings to avoid remediation. The router exists to enforce quality, not to please.
- `DIFF_DRIVEN_DOCS: skip` in Session Settings disables doc-syncer for projects that manage documentation separately; when present, skip `build-doc-sync` task creation and block Memory Update on `verifier_task_id` directly.
- `SKILL_DISTILL: skip` in Session Settings disables the `skill-distill` phase entirely; when present, never run the ledger gate check, never create the `skill-distill` task, and block Memory Update on whatever task it would otherwise have depended on (`learn-distill` if gated in, otherwise `doc_sync_task_id`/`verifier_task_id` per the normal chain). This toggle does NOT disable the unconditional `--observe` step in `references/memory-finalize.md → ## 13. Memory Finalization` — that call still runs every workflow regardless of this setting (cheap, deterministic, preserves future calibration value).
- Agents must never reference or read internal skill files from other agents or skills (e.g., component-builder must never read code-review-patterns/SKILL.md). Cross-agent knowledge flows exclusively through router-mediated scaffolds and workflow artifacts.
- Advisory and QA routes hand off only through `_shared/route-advisory.md` and `scripts/craftflow_workflow_handoff.py`; BUILD/DEBUG targets need a recorded `handoff_accepted`, never JUST_GO.

### Policy table

Printed by `craftflow_policy.py --print-table`; each value is enforced by the named script and the prose location keeps the rule text.

| key | value | enforced by | prose location |
|---|---|---|---|
| `native_plan_mode` | `never` | `craftflow_pretooluse_guard.py` | § 14 EnterPlanMode rule |
| `plan_commit` | `never` | `craftflow_pretooluse_bash_guard.py` | § 14 plan-artifact rule |
| `memory_write` | `finalize-only` | `craftflow_pretooluse_guard.py` | `references/memory-finalize.md → ## 13. Memory Finalization` |
| `worktree_merge` | `require_clean_tree=true, lock_max_attempts=9, lock_sleep_seconds=5, copy_fallback_on_up_to_date=true` | `craftflow_pretooluse_bash_guard.py` (clean tree) | worktree.md |
| `remediation_cycles_max` | `3` | `craftflow_gate_check.py` | § 14 remediation loop rule |
| `doubt_cycles_max` | `3` | `craftflow_gate_check.py` | verify-dispatch.md Doubt-Verify |
| `fix_verify_cycles_max` | `3` | `craftflow_gate_check.py` | verify-dispatch.md Fix-Verify |
| `plan_review_passes_max` | `2` | `craftflow_gate_check.py` | `references/plan-workflow.md` |
| `qa_rebuild_rounds_max` | `2` | `craftflow_machine.py` | `references/qa-build-and-review.md` |
| `qa_preflight_redispatch_max` | `2` | `craftflow_machine.py` | `references/qa-preflight-and-grants.md` |

### Loop caps

Hard stops. Operative text: the last column.

| gate | max | evaluation point | input | at-cap action | operative prose |
|---|---|---|---|---|---|
| `remediation_cycles_max` | 3 | before creating a REM-FIX task | `circuit_breaker` | ask the user | `remediation-and-research.md` "Before creating a new remediation task" |
| `doubt_cycles_max` | 3 | after doubt-verifier returns | cycle N | advance, no REM-FIX | verify-dispatch.md Doubt-Verify "After doubt-verifier returns" |
| `fix_verify_cycles_max` | 3 | after the fix-verify doubt-verifier returns | cycle N | advance, no REM-FIX | verify-dispatch.md Fix-Verify "After doubt-verifier returns" |
| `plan_review_passes_max` | 2 | after a plan-gap-reviewer pass | pass N, verdict | pass 2 FINDINGS: clarification | `remediation-and-research.md` plan-gap-reviewer blocks |

**`loop_cap_check_failed`.** When `craftflow_gate_check.py` exits non-zero, prints anything but one JSON line with a valid `action`, or returns `human_checkpoint` with a `reason` other than `cap-reached`: persist `pending_gate: "loop_cap_check_failed"`, apply no verdict, create no task, increment no further counter, and ask: "Loop-cap check for `{gate}` gave no usable decision (`{reason or "exit " + code}`), so I have not acted on the `{verdict}` verdict for cycle/pass {N}. Reply `retry` to run the check again, `advance` to apply the hard-stop handling, or `proceed` to apply the verdict as written." For remediation, `advance` is not offered and `proceed` reads "create the REM-FIX as written". On the reply, clear `pending_gate` and apply the chosen block. On resume with this `pending_gate`, re-ask the same line and take no other action.
