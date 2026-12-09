# Distill gates

Read at verifier PASS. The gates run after it, before the Memory Update task; fast path and DEBUG use the first two, standard BUILD the last two. Task shapes: `references/verify-dispatch.md` (`### Distill gate task shapes`).

#### Learn-Distill Gate

`learn-distill` is dispatched at the end of BUILD (standard and fast-path) and DEBUG workflows ONLY when `remediation_history` in the workflow artifact is non-empty (i.e., at least one remediation cycle ran). This prevents per-build cost for clean workflows.

When gated out (empty `remediation_history`): skip `learn-distill` entirely, proceed directly to `memory-finalize`.
When gated in: run `craftflow_learn_scan.py` via Bash, pass output to learn-distiller, append `learn_distilled` to event log, then proceed to `memory-finalize`.

Fast-path note: fast-path BUILD with a clean verifier pass never enters the gate (empty `remediation_history`). Fast-path BUILD that escalated (verifier fail → escalation → re-verify) will have `remediation_history` populated and runs `learn-distill` exactly like standard BUILD.

#### Skill-Distill Gate

`skill-distill` is dispatched at the end of BUILD (standard and fast-path) and DEBUG ONLY when the skill-candidate ledger has at least one new `gate_eligible` candidate not already `promoted`/`rejected`. This is a separate, more specific gate than Learn-Distill's above — it does not depend on `remediation_history` at all, and it can fire on a clean pass (no remediation needed) if the ledger has an eligible candidate left over from prior workflows.

**Gate check:** `python3 {plugin_root}/scripts/craftflow_skill_ledger.py --query --ledger .craftflow/state/project/skill-candidates.json`. A candidate qualifies when `distinct_workflows >= 2` (`gate_eligible()`'s own threshold — plain `--query` does not pre-filter, so the router applies this filter itself) AND `status == "candidate"` (excludes `proposed`, `promoted`, `rejected`). Note: `status` is one of `candidate|proposed|promoted|rejected` only — "stale" is never an assignable status value; stale `candidate` entries (>90 days, no new evidence) are instead pruned (deleted outright) by `--prune`, never transitioned to a "stale" status.

**When gated out** (no qualifying candidate): skip `skill-distill` entirely, proceed to `learn-distill`'s own gate check (if not already evaluated) or directly to `memory-finalize` if that gate is also gated out.

**When gated in:** dispatch `skill-author` with the chosen candidate id. After it returns:
- `STATUS: COMPLETE` → apply the Skill-Distill Approval Flow (`_shared/skill-distill-approval.md`, was § 8) — `AskUserQuestion` with Approve / Approve + register in SKILL_HINTS / Reject / Defer — before proceeding to `memory-finalize`. Append `skill_proposed` to the event log, then `skill_promoted` or `skill_rejected` once the user's choice is executed (no event for Defer — the candidate is unchanged). Under `JUST_GO=true`, this gate is a de facto REVERT-class gate (fail-closed default `Defer`) — see that file's JUST_GO carve-out (was § 8's); never auto-select Approve or Approve + SKILL_HINTS.
- `STATUS: SKIPPED` → passing state, append `skill_distill_skipped` (if not already logged this workflow) and proceed straight to `memory-finalize`, no `AskUserQuestion`. (Distinct from `skill_candidates_observed`, which is reserved for the unconditional `--observe` step at memory-finalize — see `references/memory-finalize.md → ## 13. Memory Finalization`.)
- `STATUS: FAIL` or no return (stuck/timeout) → `skill-author` is NOT a `kind:remfix` origin (no code-defect remediation applies to a proposal-authoring failure). Do not create a REM-FIX task and do not block the chain. Append `skill_distill_failed` to the event log with the failure reason if available, leave the candidate's ledger status unchanged (still `candidate`, so it is flagged for retry the next time this gate fires on a future workflow), and proceed straight to `memory-finalize` using `chain_tail_task_id` as it stood before this gate fired.

Runs identically on standard BUILD, both fast-path variants (clean and escalated) and DEBUG — the gate check has no fast-path-specific behavior, unlike Learn-Distill's `remediation_history` dependency.

`skill-author` is deliberately NOT a `kind:remfix` origin. A `skill-distill` task returning
`STATUS: FAIL` (or never returning) is not a code defect for `component-builder` to fix — it
is a proposal-authoring/availability issue. See `## 6.` and `distill-gates.md → #### Skill-Distill Gate`
for the exact non-blocking handling: no REM-FIX is created, the chain is never stalled
waiting on this agent.

#### Learn-Distill Gate: standard BUILD

`learn-distill` runs at the end of BUILD (standard and fast-path) ONLY when `remediation_history` in the workflow artifact is non-empty (at least one remediation cycle already ran this workflow).

**Gate check:** Read `remediation_history` from the workflow artifact.

- Empty → skip `learn-distill` task creation entirely. `chain_tail_task_id` stays unchanged.
- Non-empty →

```text
TaskCreate({
  subject: "CRAFTFLOW learn-distiller: Distill recurring failure signatures",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:learn-distill\nplan:{plan_file or 'N/A'}\nscope:N/A\nreason:Non-empty remediation_history triggered the recurrence gate\n\nRun `python3 {plugin_root}/scripts/craftflow_learn_scan.py` via Bash, read this workflow's remediation_history and event log, and distill any recurring failure signature into project/patterns.md ## Common Gotchas per your own agent contract. Emit a Router Contract when done.",
  activeForm: "Distilling recurring failure signatures"
}) -> learn_distill_task_id
TaskUpdate({ taskId: learn_distill_task_id, addBlockedBy: [chain_tail_task_id] })
```

Set `chain_tail_task_id = learn_distill_task_id`. After `learn-distiller` completes, append `learn_distilled` to the event log.

#### Skill-Distill Gate: standard BUILD

A separate, more specific gate than Learn-Distill's above: it fires only when the skill-candidate ledger already has at least one gate-eligible candidate not already `promoted`/`rejected` — not on every workflow, and independent of whether the Learn-Distill Gate fired.

**Gate check** (run once, regardless of whether the Learn-Distill Gate above fired):

```bash
python3 {plugin_root}/scripts/craftflow_skill_ledger.py --query --ledger .craftflow/state/project/skill-candidates.json
```

Parse the returned `candidates` array. A candidate is eligible for this gate when BOTH:
- `distinct_workflows >= 2` (the same threshold `gate_eligible()` applies internally for `--backtest`; plain `--query` does not pre-filter, so the router applies this filter itself)
- `status == "candidate"` (not `"proposed"`, `"promoted"`, or `"rejected"` — a candidate already `"proposed"` is mid-review and must not be re-proposed). `status` is one of `candidate|proposed|promoted|rejected` only — "stale" is never an assignable status value; stale `candidate` entries (>90 days, no new evidence) are pruned (deleted outright) by `--prune`, never transitioned to a "stale" status.

- Zero candidates satisfy both → skip `skill-distill` task creation entirely. `chain_tail_task_id` stays unchanged.
- One or more satisfy both → pick the one with the highest `distinct_workflows` (ties broken by earliest `first_seen`) and create:

```text
TaskCreate({
  subject: "CRAFTFLOW skill-author: Propose skill from candidate {candidate_id}",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:skill-distill\nplan:{plan_file or 'N/A'}\nscope:N/A\nreason:Ledger has a gate_eligible candidate not already promoted/rejected\n\nCandidate id: {candidate_id}\n\nRead this candidate from the ledger, apply the anti-slop rubric, and stage a proposal or emit STATUS: SKIPPED per your own agent contract.",
  activeForm: "Distilling a project skill proposal"
}) -> skill_distill_task_id
TaskUpdate({ taskId: skill_distill_task_id, addBlockedBy: [chain_tail_task_id] })
```

Set `chain_tail_task_id = skill_distill_task_id`. After `skill-author` returns:
- `STATUS: COMPLETE` → apply the Skill-Distill Approval Flow (`_shared/skill-distill-approval.md`, was § 8) before Memory Update proceeds.
- `STATUS: SKIPPED` → passing state — proceed straight to Memory Update, no `AskUserQuestion`.
- `STATUS: FAIL` or no return (stuck/timeout) → `skill-author` is NOT a `kind:remfix` origin; do not create a REM-FIX task and do not block the chain. Log an event describing the failure, leave the candidate's ledger status unchanged (flagged for retry next time the gate fires), and proceed straight to Memory Update.
