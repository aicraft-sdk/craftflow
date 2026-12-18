# Craftflow Architecture (generated)

<!-- GENERATED FILE -- do not hand-edit. Run `node scripts/gen-craftflow-graph.mjs`
     from the repo root to regenerate, or `pnpm run gen:craftflow-graph`.
     `pnpm run verify:craftflow-graph` checks this file isn't stale. -->

Introspected from `hooks/hooks.json` and `agents/*.md` / `skills/*/SKILL.md`
frontmatter — not hand-maintained, so it can't silently drift from the actual
registrations the way a hand-written summary table can.

## Hook wiring

Every registered hook event, its matcher (tool-name pattern, or unmatched `*`
for events that aren't tool-scoped), and the script it invokes.

```mermaid
flowchart LR
  event_PreToolUse["PreToolUse"]
  event_PreSkillShellCommand["PreSkillShellCommand"]
  event_SessionStart["SessionStart"]
  event_PostToolUse["PostToolUse"]
  event_TaskCompleted["TaskCompleted"]
  event_PostCompact["PostCompact"]
  event_SubagentStop["SubagentStop"]
  event_PreCompact["PreCompact"]
  event_Stop["Stop"]
  event_StopFailure["StopFailure"]
  event_InstructionsLoaded["InstructionsLoaded"]
  event_UserPromptSubmit["UserPromptSubmit"]
  event_SessionEnd["SessionEnd"]
  script_craftflow_budget_guard_py(["craftflow_budget_guard.py"])
  script_craftflow_test_guard_py(["craftflow_test_guard.py"])
  script_craftflow_pretooluse_guard_py(["craftflow_pretooluse_guard.py"])
  script_craftflow_qa_guard_py(["craftflow_qa_guard.py"])
  script_craftflow_triage_guard_py(["craftflow_triage_guard.py"])
  script_craftflow_sdd_cache_pre_py(["craftflow_sdd_cache_pre.py"])
  script_craftflow_pretooluse_bash_guard_py(["craftflow_pretooluse_bash_guard.py"])
  script_craftflow_safe_shell_guard_py(["craftflow_safe_shell_guard.py"])
  script_craftflow_model_override_py(["craftflow_model_override.py"])
  script_craftflow_jev_risk_gate_py(["craftflow_jev_risk_gate.py"])
  script_craftflow_skill_shell_guard_py(["craftflow_skill_shell_guard.py"])
  script_craftflow_context_migration_py(["craftflow_context_migration.py"])
  script_craftflow_sessionstart_context_py(["craftflow_sessionstart_context.py"])
  script_craftflow_hook_selfcheck_py(["craftflow_hook_selfcheck.py"])
  script_craftflow_jev_session_check_py(["craftflow_jev_session_check.py"])
  script_craftflow_context_nudge_py(["craftflow_context_nudge.py"])
  script_craftflow_profile_context_py(["craftflow_profile_context.py"])
  script_craftflow_state_exclude_py(["craftflow_state_exclude.py"])
  script_craftflow_compaction_journal_py(["craftflow_compaction_journal.py"])
  script_craftflow_posttooluse_artifact_guard_py(["craftflow_posttooluse_artifact_guard.py"])
  script_craftflow_memory_protect_restore_py(["craftflow_memory_protect_restore.py"])
  script_craftflow_sdd_cache_post_py(["craftflow_sdd_cache_post.py"])
  script_craftflow_posttooluse_repeat_guard_py(["craftflow_posttooluse_repeat_guard.py"])
  script_craftflow_route_announce_py(["craftflow_route_announce.py"])
  script_craftflow_task_completed_guard_py(["craftflow_task_completed_guard.py"])
  script_craftflow_postcompact_context_py(["craftflow_postcompact_context.py"])
  script_craftflow_subagent_stop_audit_py(["craftflow_subagent_stop_audit.py"])
  script_craftflow_precompact_state_py(["craftflow_precompact_state.py"])
  script_craftflow_stop_persist_py(["craftflow_stop_persist.py"])
  script_craftflow_stop_verify_py(["craftflow_stop_verify.py"])
  script_craftflow_stop_gate_py(["craftflow_stop_gate.py"])
  script_craftflow_trace_py(["craftflow_trace.py"])
  script_craftflow_stop_failure_log_py(["craftflow_stop_failure_log.py"])
  script_craftflow_instructions_loaded_audit_py(["craftflow_instructions_loaded_audit.py"])
  script_craftflow_jev_prompt_hint_py(["craftflow_jev_prompt_hint.py"])
  event_PreToolUse --> script_craftflow_budget_guard_py
  event_PreToolUse -->|"Edit / Write / MultiEdit / NotebookEdit / Bash / PowerShell"| script_craftflow_test_guard_py
  event_PreToolUse -->|"Edit / Write"| script_craftflow_pretooluse_guard_py
  event_PreToolUse -->|"Read / Grep / Glob / Edit / Write / MultiEdit / NotebookEdit / Bash / PowerShell"| script_craftflow_qa_guard_py
  event_PreToolUse -->|"Edit / Write / MultiEdit / NotebookEdit / Bash / PowerShell"| script_craftflow_triage_guard_py
  event_PreToolUse -->|"Read"| script_craftflow_pretooluse_guard_py
  event_PreToolUse -->|"EnterPlanMode"| script_craftflow_pretooluse_guard_py
  event_PreToolUse -->|"WebFetch"| script_craftflow_sdd_cache_pre_py
  event_PreToolUse -->|"Bash / PowerShell"| script_craftflow_pretooluse_guard_py
  event_PreToolUse -->|"Bash / PowerShell"| script_craftflow_pretooluse_bash_guard_py
  event_PreToolUse -->|"Bash / PowerShell"| script_craftflow_safe_shell_guard_py
  event_PreToolUse -->|"Agent / Task"| script_craftflow_model_override_py
  event_PreToolUse -->|"Bash / PowerShell / Write / Edit"| script_craftflow_jev_risk_gate_py
  event_PreSkillShellCommand -->|"Bash / PowerShell"| script_craftflow_skill_shell_guard_py
  event_SessionStart -->|"startup"| script_craftflow_context_migration_py
  event_SessionStart -->|"startup / resume / compact"| script_craftflow_sessionstart_context_py
  event_SessionStart -->|"startup / resume / compact"| script_craftflow_hook_selfcheck_py
  event_SessionStart -->|"startup / resume / compact"| script_craftflow_jev_session_check_py
  event_SessionStart -->|"compact"| script_craftflow_context_nudge_py
  event_SessionStart -->|"startup / resume / compact"| script_craftflow_profile_context_py
  event_SessionStart -->|"startup"| script_craftflow_state_exclude_py
  event_SessionStart -->|"compact"| script_craftflow_compaction_journal_py
  event_PostToolUse -->|"Edit / Write / MultiEdit / NotebookEdit / Bash / PowerShell / Agent / Task / Skill"| script_craftflow_test_guard_py
  event_PostToolUse -->|"Edit / Write"| script_craftflow_posttooluse_artifact_guard_py
  event_PostToolUse -->|"Edit / Write"| script_craftflow_memory_protect_restore_py
  event_PostToolUse -->|"WebFetch"| script_craftflow_sdd_cache_post_py
  event_PostToolUse --> script_craftflow_posttooluse_repeat_guard_py
  event_PostToolUse -->|"Skill"| script_craftflow_route_announce_py
  event_TaskCompleted --> script_craftflow_task_completed_guard_py
  event_PostCompact --> script_craftflow_postcompact_context_py
  event_SubagentStop --> script_craftflow_subagent_stop_audit_py
  event_SubagentStop --> script_craftflow_memory_protect_restore_py
  event_PreCompact --> script_craftflow_precompact_state_py
  event_PreCompact --> script_craftflow_compaction_journal_py
  event_Stop --> script_craftflow_budget_guard_py
  event_Stop --> script_craftflow_test_guard_py
  event_Stop --> script_craftflow_stop_persist_py
  event_Stop --> script_craftflow_memory_protect_restore_py
  event_Stop --> script_craftflow_stop_verify_py
  event_Stop --> script_craftflow_stop_gate_py
  event_Stop --> script_craftflow_route_announce_py
  event_Stop --> script_craftflow_trace_py
  event_StopFailure --> script_craftflow_stop_failure_log_py
  event_InstructionsLoaded --> script_craftflow_instructions_loaded_audit_py
  event_UserPromptSubmit --> script_craftflow_jev_prompt_hint_py
  event_UserPromptSubmit --> script_craftflow_context_nudge_py
  event_UserPromptSubmit --> script_craftflow_compaction_journal_py
  event_SessionEnd --> script_craftflow_trace_py
```

48 hook registrations across 13 event types, 35 distinct scripts.

## Agent -> declared skills

Skills each agent's frontmatter (`skills:`) declares pre-loading. Agents not
shown here declare none in frontmatter (they can still invoke any skill via
the `Skill` tool at runtime — this graph reflects declared, not possible,
wiring): `doubt-verifier`, `github-researcher`, `learn-distiller`, `plan-gap-reviewer`, `web-researcher`.

```mermaid
flowchart LR
  agent_architecture_scanner["architecture-scanner"]
  agent_bug_investigator["bug-investigator"]
  agent_code_reviewer["code-reviewer"]
  agent_component_builder["component-builder"]
  agent_doc_syncer["doc-syncer"]
  agent_integration_verifier["integration-verifier"]
  agent_plan_bakeoff_judge["plan-bakeoff-judge"]
  agent_planner["planner"]
  agent_qa_executor["qa-executor"]
  agent_qa_harness_builder["qa-harness-builder"]
  agent_qa_researcher["qa-researcher"]
  agent_silent_failure_hunter["silent-failure-hunter"]
  agent_skill_author["skill-author"]
  agent_triage_agent["triage-agent"]
  skill_craftflow_codebase_deepening(["craftflow:codebase-deepening"])
  skill_craftflow_diagram_design(["craftflow:diagram-design"])
  skill_craftflow_debugging_patterns(["craftflow:debugging-patterns"])
  skill_craftflow_test_driven_development(["craftflow:test-driven-development"])
  skill_craftflow_verification_before_completion(["craftflow:verification-before-completion"])
  skill_craftflow_code_review_patterns(["craftflow:code-review-patterns"])
  skill_craftflow_code_generation(["craftflow:code-generation"])
  skill_craftflow_diff_driven_docs(["craftflow:diff-driven-docs"])
  skill_craftflow_planning_patterns(["craftflow:planning-patterns"])
  skill_craftflow_qa_strategy(["craftflow:qa-strategy"])
  skill_craftflow_skill_distillation(["craftflow:skill-distillation"])
  agent_architecture_scanner --> skill_craftflow_codebase_deepening
  agent_architecture_scanner --> skill_craftflow_diagram_design
  agent_bug_investigator --> skill_craftflow_debugging_patterns
  agent_bug_investigator --> skill_craftflow_test_driven_development
  agent_bug_investigator --> skill_craftflow_verification_before_completion
  agent_code_reviewer --> skill_craftflow_code_review_patterns
  agent_code_reviewer --> skill_craftflow_verification_before_completion
  agent_component_builder --> skill_craftflow_test_driven_development
  agent_component_builder --> skill_craftflow_code_generation
  agent_component_builder --> skill_craftflow_verification_before_completion
  agent_doc_syncer --> skill_craftflow_diff_driven_docs
  agent_doc_syncer --> skill_craftflow_verification_before_completion
  agent_integration_verifier --> skill_craftflow_verification_before_completion
  agent_plan_bakeoff_judge --> skill_craftflow_planning_patterns
  agent_planner --> skill_craftflow_planning_patterns
  agent_qa_executor --> skill_craftflow_qa_strategy
  agent_qa_executor --> skill_craftflow_verification_before_completion
  agent_qa_harness_builder --> skill_craftflow_qa_strategy
  agent_qa_harness_builder --> skill_craftflow_verification_before_completion
  agent_qa_researcher --> skill_craftflow_qa_strategy
  agent_silent_failure_hunter --> skill_craftflow_code_review_patterns
  agent_skill_author --> skill_craftflow_skill_distillation
  agent_skill_author --> skill_craftflow_verification_before_completion
  agent_triage_agent --> skill_craftflow_verification_before_completion
```

## Agent -> declared tools

| Agent | Declared tools |
|-------|----------------|
| `architecture-scanner` | `Read`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `LSP`, `Write` |
| `bug-investigator` | `Read`, `Edit`, `Write`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `LSP`, `WebFetch`, `TaskUpdate` |
| `code-reviewer` | `Read`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `LSP`, `WebFetch` |
| `component-builder` | `Read`, `Edit`, `Write`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `LSP`, `WebFetch`, `TaskUpdate`, `mcp__ai-craft-registry__registry_search`, `mcp__ai-craft-registry__registry_get`, `mcp__ai-craft-registry__registry_list` |
| `doc-syncer` | `Read`, `Edit`, `Write`, `Bash`, `PowerShell`, `Grep`, `Glob` |
| `doubt-verifier` | `Read`, `Bash`, `PowerShell`, `Grep`, `Glob`, `LSP` |
| `github-researcher` | `Read`, `Write`, `Edit`, `Bash`, `PowerShell`, `WebFetch`, `WebSearch`, `TaskUpdate` |
| `integration-verifier` | `Read`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `LSP`, `WebFetch` |
| `learn-distiller` | `Read`, `Bash`, `PowerShell`, `Grep`, `Glob` |
| `plan-bakeoff-judge` | `Read`, `Grep`, `Glob`, `LSP`, `Write`, `Edit`, `Bash`, `PowerShell` |
| `plan-gap-reviewer` | `Read`, `Grep`, `Glob`, `LSP` |
| `planner` | `Read`, `Edit`, `Write`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `LSP`, `WebFetch`, `TaskUpdate` |
| `qa-executor` | `Read`, `Write`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `WebFetch` |
| `qa-harness-builder` | `Read`, `Edit`, `Write`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `LSP`, `WebFetch` |
| `qa-researcher` | `Read`, `Grep`, `Glob`, `Bash`, `PowerShell`, `Skill`, `LSP`, `WebFetch` |
| `silent-failure-hunter` | `Read`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `LSP`, `WebFetch` |
| `skill-author` | `Read`, `Edit`, `Write`, `Bash`, `PowerShell`, `Grep`, `Glob` |
| `triage-agent` | `Read`, `Bash`, `PowerShell`, `Grep`, `Glob`, `Skill`, `LSP`, `WebFetch`, `Write` |
| `web-researcher` | `Read`, `Write`, `Edit`, `Bash`, `PowerShell`, `WebFetch`, `WebSearch`, `TaskUpdate` |

## Inventory

- 19 agents (`agents/*.md`)
- 40 skills (`skills/*/SKILL.md`)
- 35 hook scripts wired in `hooks/hooks.json`
