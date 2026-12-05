### QA topology gate

Router-inline, before the `qa-plan` task is dispatched: steps 1 to 4 run in the router, the plan agent writes `env-plan.md` from the confirmed topology (step 5), and the router writes the record when the task returns (step 6). A plan written to a file the user never looked at is not an approved plan, and a bad topology produces failures that look like product bugs, which is how a team learns to distrust its own suite.

1. **Recall.** Read `results.topology`. For `one` or `superset` the record is the starting proposal. For `none` it is a first-time reconstruction: follow the bounded evidence checklist in `skills/qa-strategy/SKILL.md` ("Topology evidence checklist"), stop when it is exhausted and record the gaps.
2. **Verify.** For `one`, `superset` and a resolved `tie`, run `python3 "{plugin_root}/scripts/craftflow_qa_topology.py" verify {slug} --repos {paths}`, with `--repos` limited to the paths the recall's `resolve` did not warn about with `: no member`. A `none` run has nothing to verify. `unverified` means re-probe, and every volatile fact (ports, start commands, reachable-at) is re-probed regardless: a fingerprint is a freshness hint, not a proof.
3. **Ask only the deltas**: what the record cannot answer and what `verify` flagged. Never re-ask what the record already says.
4. **Show** the proposed topology on screen and get explicit confirmation. On a non-interactive host the proposal is the confirmation: state it on screen, write `Confirmed with user: yes (assumed, non-interactive host)` and go on; it is derived from the repo, not asked.
5. The plan agent writes `env-plan.md` only after that confirmation.
6. **Write the record when `qa-plan` returns**, before the plan-review task is unblocked (in the probe variant: before the preflight task is unblocked): `python3 "{plugin_root}/scripts/craftflow_qa_topology.py" write {slug} --from .craftflow/qa/{workflow_uuid}/env-plan.md --status confirmed --repos {paths}`.
   - `{slug}` is the recalled record's slug, the user's `tie` pick, or `derived_slug` from `results.topology` for a `none` run.
   - `--repos` is only the paths without a `: no member` warning; such a path produces no member and would make `write` exit 2. A warning without that mark is a partly parsed remote and its path stays in.
   - Exit 2 from `write` or `verify`, or exit 1 from `write`, is the router's failure, not the user's: stop at the phase's `human_action` checkpoint and show the one-line `{"error": ...}` it printed. On success append `topology_written` (`status: confirmed`).
   - Print every `refused` entry `write` returns as its section, line number and shape, never the value: the user sees which secret-shaped lines were left out. Print the `unhashed` list beside it: those fingerprint files were unreadable and are not pinned.
   - Exit 1 from `resolve` means no recall (treat the run as `none`); exit 1 from `verify` means `unverified`. Neither is ever read as confirmed.
   - `env-plan.md` does not exist until the plan agent writes it, so the write cannot be earlier. A run that aborts after this point must not lose the one expensive thing it produced; this is the one write a plan phase makes outside `.craftflow/`.

### QA plan dispatch

Copy the templates; never improvise structure:

```text
Bash(command="mkdir -p .craftflow/qa/{workflow_uuid} && cp \"{plugin_root}/templates/qa-test-plan.template.md\" .craftflow/qa/{workflow_uuid}/test-plan.md && cp \"{plugin_root}/templates/qa-env-plan.template.md\" .craftflow/qa/{workflow_uuid}/env-plan.md")
```

The planner fills them in place. A section that does not apply is marked `N/A — <reason>`, never deleted. The mandatory sections (test plan sections 2 and 7, env plan sections 9 and 10) are exactly what an optimistic plan omits.

```text
TaskCreate({
  subject: "CRAFTFLOW planner: Design test plan and environment for {feature}",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:qa-plan\nplan:N/A\nscope:N/A\nreason:Design test scenarios and test environment\n\nRead the feature map at .craftflow/qa/{workflow_uuid}/feature-map.md and the capability discovery results from the workflow artifact. Produce TWO artifacts: (1) .craftflow/qa/{workflow_uuid}/test-plan.md, a scenario matrix covering happy path, error handling and edge cases, where every scenario names its observation points across UI, API, DB, queue and logs, and every group of controls states the reduction technique applied (every-option-once, pairwise, boundary values, full combinatorial) and what it leaves uncovered; (2) .craftflow/qa/{workflow_uuid}/env-plan.md, how the test environment is built, wired, seeded, gated on readiness and torn down. Cover the User Action Inventory from the feature map: reduce it deliberately, never silently. Cover the Behaviour-varying surface the same way: every BEHAVIOUR_SURFACE entry in feature-map section 6b is reduced by a named technique in the coverage-by-behaviour-dimension table with its uncovered remainder stated; limits get N-1, N and N+1; every env-plan flag row names the entry it fixes. Order the scenarios into WAVES with objectives, dependencies and a stop-if condition. Wave 1 is the thinnest slice that proves the pipeline is wired, including any probe that binds a variable later waves consume. Reconcile every rollup: scenario ids across coverage-by-class, coverage-by-tier and the waves must all equal the stated total, with the arithmetic shown. Both artifacts must be executable by an agent that has not read this conversation. Never edit product code and create no file outside .craftflow/: this phase plans the test system, it builds and repairs nothing.\n\nDenied reads: {quarantine}\n\n## Grants\n{one line per qa.negotiation.grants entry: name: granted|denied|ask}\nPlan within these grants. A plan that needs a grant marked denied or ask is an open decision: return STATUS: NEEDS_CLARIFICATION naming the grant in USER_INPUT_NEEDED. Do not ask the user.\n\n## SKILL_HINTS\ncraftflow:qa-strategy\n\n## Target Plan File\n.craftflow/qa/{workflow_uuid}/test-plan.md",
  activeForm: "Designing test plan"
}) -> qa_plan_task_id
TaskUpdate({ taskId: qa_plan_task_id, addBlockedBy: [researcher_task_id_{source}, ...] })
```

- The planner is the existing `craftflow:planner`; `## Target Plan File` points it at the QA artifact instead of `docs/plans/`.
- When the task returns, run `python3 "{plugin_root}/scripts/craftflow_qa_plan_gates.py" sections --dir .craftflow/qa/{workflow_uuid}`. Exit 2 names a missing, empty or reasonless `N/A` mandatory section: send the planner back for it, do not unblock review. Any other exit code blocks the same way. Then run the topology write (step 6 above).

### QA test-plan approval

The gate is `pending_gate="qa_test_plan_approval"`. It applies when the last review pass returns `PASS` (pass 1, or pass 2 after an amendment). In the probe variant it follows `qa-plan` directly, because the deliverable is the same. Do not unblock `qa_preflight_task_id` until the approval is recorded as `test_plan_approved` in the event log and `pending_gate` is cleared.

- **Wait (default).** Show the plan on screen: the scenario total with its arithmetic, the waves with their stop-ifs, every reduction technique from both coverage tables and what each leaves uncovered, the open contradictions, the env mode and the real-time cost. Set `pending_gate="qa_test_plan_approval"`, raise exactly one question (approve, or say what to change) and halt.
- **JUST_GO** (`AUTO_PROCEED: true` in `project/activeContext.md ## Session Settings`). The plan is approved automatically: raise no question, append `test_plan_approved` with `auto: just_go` in the event's `details` (`{"auto": "just_go"}`), clear `pending_gate` and continue. The plan is still shown on screen; only the halt is dropped.
- A plan the user never looked at is not an approved plan, so under JUST_GO the on-screen summary is not optional.
