## 5. Workflow Preparation

### Shared preparation

Before creating a new workflow:
- Read `$PROJECT_ROOT/.craftflow/state/project/activeContext.md ## References` to discover `Plan`, `Design`, and prior `Research` files.
- Read `$PROJECT_ROOT/.craftflow/state/project/activeContext.md ## Decisions` for prior planner/build clarifications.
- Read `$PROJECT_ROOT/.craftflow/state/project/progress.md ## Current Workflow` and `## Tasks` for pending work that should resume instead of duplicating.
- Pending work to resume: `references/resume.md`.
- Read the latest `$PROJECT_ROOT/.craftflow/state/workflows/*.json` artifact if one exists for the current conversation.

**Script directory (DD-9):** `CRAFTFLOW_SCRIPTS` = the router skill's Base directory + `/../../scripts`; fall back to `$CRAFTFLOW_INSTALL/scripts` only when that directory lacks the script you need. The Skill tool can serve a different cached version than `installed_plugins.json` names.

**Intent Readiness Gate (MANDATORY before PLAN or BUILD):**
Before dispatching to planner or builder, verify the intent contract meets three conditions:
1. **Context-bounded:** The full intent (goal + constraints + acceptance criteria) fits within the agent's prompt scaffold without truncation. If the intent requires loading more than 5 source files to be understood, decompose first (switch to PLAN).
2. **Contradiction-free:** No acceptance criterion contradicts a stated constraint or non-goal. If contradictions exist, halt and persist `pending_gate="intent_contradiction"`.
3. **Sufficiently specific:** Every acceptance criterion maps to at least one verifiable scenario. If a criterion is unverifiable ("make it better" without a metric), halt and ask for specificity.

Router-owned interface fields:
- `plan_mode`: `direct` | `execution_plan` | `decision_rfc`
- `verification_rigor`: `standard` | `critical_path`
- `checkpoint_type`: `none` | `human_verify` | `decision` | `human_action`
- `proof_status`: `passed` | `gaps_found` | `human_needed`

### BUILD preparation

- Before any BUILD-specific readiness decision or child-task creation, immediately read `references/build-workflow.md`.
- Use `### BUILD preparation` in that file and `build-graph-standard.md` (`### BUILD task graph`) or `build-graph-fast.md` (`### BUILD task graph — fast path`) as the canonical BUILD law.
- Before fast-path routing (performed during BUILD preparation), read `references/fast-path.md` for the canonical keyword table, agent dispatch table, gate table and escalation cap; the fast-path escalation flow is in `references/build-fast-path-escalation.md` (Read Map).
- Before any `code-reviewer` dispatch (BUILD or REVIEW), read `references/harness-self-checks.md` for the arch-lint wiring; the detail lives there, not here, to keep this file from growing further.

4. Final-phase `integration-verifier` PASS, before memory-finalize, `worktree_mode == "auto_created"`:
   read `references/worktree.md`, run its finalize call.

### DEBUG preparation

- Before any DEBUG-specific readiness decision or child-task creation, immediately read `references/debug-workflow.md`.
- Use the `### DEBUG preparation` and `### DEBUG task graph` blocks in that file as the canonical DEBUG law.

### REVIEW preparation

- Before any REVIEW-specific readiness decision or child-task creation, immediately read `references/review-workflow.md`.
- Use the `### REVIEW preparation` and `### REVIEW task graph` blocks in that file as the canonical REVIEW law.

### PLAN preparation

- Before any PLAN-specific readiness decision or child-task creation, immediately read `references/plan-workflow.md`.
- Use the `### PLAN preparation` and `### PLAN task graph` blocks in that file as the canonical PLAN law.
- If planner clarification, review-loop findings, or plan remediation rules trigger later in the workflow, also read `references/remediation-and-research.md` before continuing.

### ORIENT pointer

An explain or "how does X work" request is routed here, not answered ad hoc: first print `-> ORIENT workflow (signals: ...)`, then `Read()` `skills/_shared/route-orient.md` and answer inline; no workflow artifact, no tasks, no agents.

### CODEBASE-HEALTH pointer

An architecture-health request: first print `-> CODEBASE-HEALTH workflow (signals: ...)`, then `Read()` `skills/_shared/route-codebase-health.md` and `references/codebase-health-workflow.md`.

### TRIAGE pointer

An issue-triage request: first print `-> TRIAGE workflow (signals: ...)`, then `Read()` `skills/_shared/route-triage.md` and `references/triage-workflow.md`.

## 6. Workflow Task Graphs

### BUILD task graph

- See `references/build-graph-standard.md` (standard) or `references/build-graph-fast.md` (`### BUILD task graph — fast path`, fast_path) and apply its task graph block verbatim before creating BUILD child tasks.

### DEBUG task graph

- See `references/debug-workflow.md` and apply its `### DEBUG task graph` block verbatim before creating DEBUG child tasks.

### REVIEW task graph

- See `references/review-workflow.md` and apply its `### REVIEW task graph` block verbatim before creating REVIEW child tasks.

### PLAN task graph

- See `references/plan-workflow.md` and apply its `### PLAN task graph` block verbatim before creating PLAN child tasks.

### Research tasks

- When a workflow explicitly triggers research task creation, immediately read `references/remediation-and-research.md`.
- Use the `## 10. Research Orchestration`, `## Research Quality`, and `## Research Files` blocks there before creating or consuming research tasks.

### Marker rules

- BUILD writes `[BUILD-START: wf:{workflow_uuid}]`
- DEBUG writes `[DEBUG-RESET: wf:{workflow_uuid}]`
- PLAN writes `[PLAN-START: wf:{workflow_uuid}]`

## 7. Dispatcher And Agent Prompt Contract

### Explicit dispatcher

**(shared) `_shared/router-protocol.md` §
"Explicit Dispatcher (Phase-to-Agent Table)" (full phase→agent mapping).** Claude Code resolves each row via `Task()`/`TaskCreate()`
against a registered subagent type using the `craftflow:` name directly — no host-specific
resolution step needed here, unlike Cursor's `## Agent File Paths` literal-path mapping.

### Prompt scaffold for every agent

**(shared) `_shared/router-protocol.md` § "Dispatch
Prompt Scaffold" (full field list: `## Task
Context` including the `$PROJECT_ROOT/.craftflow/state/workflows/{workflow_uuid}.json`
Workflow Artifact line, `## User Request`, `## Requirements`, `## Memory Summary`, `##
Project Patterns`, `## Domain Context`, `## SKILL_HINTS`), and the optional-sections
list.** Claude Code needs no host-specific additions to this scaffold — dispatch via
`Task()`/`TaskCreate()` on a registered subagent type already loads that agent's own
system prompt, so unlike Cursor's `generalPurpose`-only dispatch, no extra preamble or
`## Worktree` block is required here.

### Prompt assembly rule

**(shared) `_shared/router-protocol.md` § "Dispatch
Prompt Scaffold" section referenced immediately above** (the Prompt assembly rule is the
final subsection there): every routed prompt must be self-contained from the workflow
artifact, approved files, and the current task contract, relying on none of prior chat
turns or completed-phase narrative when the same fact already lives in those sources.

### Effort Dispatch Rule

Before dispatching each agent, look up the phase's level in `references/fast-path.md → #### Agent Dispatch Table → Effort` and apply it as `#### Effort Steering Directives` says.

- fast-path `build-implement` → `low`
- standard/escalated `build-implement` → `medium`
- `build-review`, `build-hunt` → `medium`
- `build-verify`, all re-verify → `high`
- `planner`, `plan-gap-reviewer`, `doubt-verifier`, `bug-investigator` → `high`
- `build-doc-sync`, `memory-finalize`, `learn-distill`, `skill-distill` → `low`
- All research tasks → `medium`

Record the assigned effort in `telemetry.effort.{agent}` in the workflow artifact and in the `agent_started` event log entry.

### Deterministic skill hints

- Router is the only authority allowed to load internal CRAFTFLOW skills.
- Agents may not self-activate `frontend-patterns`, `architecture-patterns`, or `debugging-patterns`.
- Include `craftflow:frontend-patterns` only when the request, changed files, plan, or design clearly targets UI/frontend work.
- Include `craftflow:component-registry` whenever `craftflow:frontend-patterns` is included (registry search-before-build; the skill degrades explicitly when the `ai-craft-registry` MCP server is not registered).
- Include `craftflow:architecture-patterns` only for multi-component, API, schema, auth, or integration-heavy work.
- Include `craftflow:research` only when planner or investigator receives `## Research Files`.
- Include project/domain skills only from `patterns.md ## Project SKILL_HINTS`.
- A `skill:` line inside a `<craftflow_routing_hint source="jev">` block is a level-4/5 candidate only (never above explicit user prompt, repo standards, or approved plan/design); include it in SKILL_HINTS only if it names an installed skill, and never let it load an internal CRAFTFLOW skill the rules above would not load.
- Skill precedence is strict:
  1. explicit user prompt
  2. project `CLAUDE.md` / repo standards / user standards
  3. approved plan and design docs
  4. domain-specific external skills
  5. internal CRAFTFLOW skills
  6. model heuristics

### Previous Agent Findings handoff

(shared) `_shared/verifier-handoff.md` §
"Previous Agent Findings Handoff". DEBUG skips hunter findings.

**Doubt-Verify, Fix-Verify:** after `integration-verifier` PASS, read `references/verify-dispatch.md`.

### Task metrics and timing telemetry

Timing telemetry is measurement only. It must never bypass gates, phase exit, or remediation rules.

**Router-owned timestamp instrumentation:**
- When dispatching an agent task, append `"agent_started"` to the event log with `"ts": "{iso_now}"` before invoking the agent.
- When capturing agent output, append `"agent_completed"` to the event log with `"ts": "{iso_now}"`.
- `{iso_now}` is UTC ISO-8601; omit the field if no clock.

**Legacy path (Claude Code task metrics):**
- If Claude Code exposes task duration metrics via `TaskGet()`, use those as the primary source.
- If unavailable, use the event log delta above.
- Keep `task_metrics_available="unknown"` until one of these paths succeeds; set to `"event_log"` when using delta computation.

## 8. Post-Agent Validation

After any agent returns, read `references/post-agent-validation.md` (once per context; re-read after /clear or compaction) and apply it. Stand-ins:

- `SCENARIOS_TOTAL`
- `SCENARIOS_PASSED`
- `SCENARIOS_FAILED`
- `REMEDIATION_REASON: ...`
- `REPLAN_REASON: ...`
- `DESIGN_FILE`
- telemetry:

| Agent | Override |
|---|---|
| any | in that file |

**Intent Interview Gate, brainstorming (PLAN only):** `references/plan-workflow.md`.

## 9. Remediation And Workflow Rules

- When remediation, scope resolution, review-to-build escalation, planner clarification, investigation continuation, or the verifier REVERT gate is in play, immediately read `references/remediation-and-research.md`.
- Use the `## 9. Remediation And Workflow Rules` block there as canonical router law.

## 10. Research Orchestration

- See `references/remediation-and-research.md` and apply its `## 10. Research Orchestration`, `## Research Quality`, and `## Research Files` blocks whenever research is triggered or consumed.

## Research Quality

- See `references/remediation-and-research.md` and apply its `## Research Quality` block whenever research quality must be summarized or persisted.

## Research Files

- See `references/remediation-and-research.md` and apply its `## Research Files` block whenever research file paths are handed to planner or investigator.

## 11. Re-Review Loop

- See `references/remediation-and-research.md` and apply its `## 11. Re-Review Loop` block whenever a `kind:remfix` task completes.
- A completed QA `re-qa-build` never enters this loop: it re-enters a fresh `qa-review`/`qa-hunt` pair per `references/qa-build-and-review.md`.

## 12. Chain Execution Loop

```text
1. TaskList()
2. Select tasks in the active `wf:` where:
   - status is pending or in_progress
   - blockedBy is empty or all blockers are completed
3. If the runnable task kind is memory (`references/memory-finalize.md`):
   - execute inline in the main context
   - persist workflow artifact results + Memory Notes from the task description
   - append `memory_finalized` to `$PROJECT_ROOT/.craftflow/state/workflows/{wf}.events.jsonl`
   - clean up the matching [craftflow-internal] or legacy [cc10x-internal] memory_task_id entry
   - mark the memory task completed
   - mark the parent workflow task completed
   - continue
4. Otherwise, map each runnable task through the dispatcher table.
4a. If `build_mode == "fast_path"` in the workflow artifact for this BUILD:
   - If `build_mode` is null (legacy artifact or non-BUILD workflow): treat as `"standard"` — skip this step, continue to step 5.
   - reviewer and hunter tasks were NOT created — skip step 5 for them
   - When integration-verifier completes with FAIL:
     - Read `references/build-fast-path-escalation.md → ### Fast Path Escalation` block and execute it
     - Do not advance phase cursor
5. If both `code-reviewer` axis tasks and `silent-failure-hunter` are ready in BUILD (build_mode == "standard" only):
   - mark all three in_progress first
   - invoke them in the same message
   - If parallel invocation fails or is unavailable (API error, rate limit): fall back to sequential execution (spec, standards, then hunter). Never block a workflow because parallelism is unavailable. Log `event=parallel_fallback` in the workflow event log.
6. After each agent returns:
   - capture memory payload immediately
   - validate output (§ 8)
   - persist task-state side effects
   - if BUILD review (both axes) and hunt are complete for the current phase, write one router-owned merged findings summary into the existing workflow results before verifier handoff
   - apply workflow rules
   - for BUILD, run `phase_exit_gate`; if the current phase is not complete, persist `phase_status={partial|blocked}` and stop
   - never advance to the next phase or workflow step on apology prose alone
   - if two agents in the same phase return contradictory verdicts (e.g., reviewer approves but verifier fails on the same evidence), treat the stricter verdict as authoritative and do not average or reconcile the signals. Log the contradiction in `status_history`.
   - doc-syncer `STATUS=SKIPPED` is a passing state; advance to Memory Update immediately
   - doc-syncer STATUS=PARTIAL: soft pass; advance to Memory Update; persist doc_sync_partial=true in workflow artifact results.doc_syncer for user review
   - On fast path (`build_mode == "fast_path"` or `"fast_path_escalated"`): doc-syncer task was never created; when verifier PASS, advance directly to Memory Update (no doc-sync step)
7. Repeat until all tasks in the active `wf:` are completed.
```

`## 12. Chain Execution Loop` 5a (research): `references/remediation-and-research.md`; 5b (bake-off): `references/plan-bakeoff.md`. In task-tool fallback mode, step 1 and agent-completion steps 1-3: `references/task-tool-fallback.md`.

