### QA BASE

Before the `qa-build` task becomes runnable, and again before every `re-qa-build` task becomes runnable, run `git -C {tree} rev-parse HEAD` and store it as `results.git_base_sha` (`unavailable` on failure), then append `phase_base_recorded`. `{tree}` is the resolved target repo of the run (`results.target_repo`). This is the BUILD mechanism (FR-008), unchanged: after the harness builder returns, run `python3 {plugin_root}/scripts/craftflow_review_package.py {BASE} --repo {tree} --out-dir {PROJECT_ROOT}/.craftflow/review` and pass its result as `## Review Base` to the review and hunt dispatches. A rebuild gets its own base, so a review never diffs against a stale one.

### QA harness build

Runs after the preflight task is unblocked and its return is stored (`references/qa-preflight-and-grants.md`). Record BASE, then:

```text
TaskCreate({
  subject: "CRAFTFLOW qa-harness-builder: Build test harness",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:qa-build\nplan:.craftflow/qa/{workflow_uuid}/test-plan.md\nscope:N/A\nreason:Build test environment and test suites\n\nRun in MODE: harness. Build the harness described by the test plan and environment plan: environment provisioning scripts (up, seed, health gate, down), integration tests, backend E2E scripts, UI automation, observability probes, the harness manifest, fixtures and cleanup verification. Do NOT modify product code. Stop if blocked, partial, or scope grows beyond the plan.\n\nDenied reads: {quarantine}\n\n## Grants\n{one line per qa.negotiation.grants entry: name: granted|denied|ask}\nDo NOT ask the user anything: act within the grants; outside them return STATUS: BLOCKED, NEXT_ACTION: gate, GRANT_NEEDED naming the grant, and stop.",
  activeForm: "Building test harness"
}) -> qa_build_task_id
TaskUpdate({ taskId: qa_build_task_id, addBlockedBy: [qa_preflight_task_id] })
```

- The task is `phase:qa-build`. **Exactly one blocker, deliberately:** preflight already inherits the plan-review blockers, so the ordering is the same. Do not re-add them.
- Record the return under `results.qa_harness_builder`; preflight's return stays in `results.qa_preflight`. Validate it with `python3 "{plugin_root}/scripts/craftflow_contract_validate_pilot.py" --agent qa-harness-builder --stdin`; an invalid contract is `qa_harness_builder_failed`.
- A `BLOCKED` return with `GRANT_NEEDED` goes to the grant gate in `references/qa-preflight-and-grants.md`, which re-dispatches `qa-build`.
- **Hard boundary.** The builder never touches product code. A product that is untestable as written (no seam, no health endpoint, no log line) is a finding, reported in `TESTABILITY_BLOCKERS` and `SCOPE_INCREASES`; the router offers a BUILD for the seam, never a refactor inside QA. `PRODUCT_CODE_TOUCHED: true` is a FAIL.
- **A checkout is never moved unasked** in this phase either: only an answered currency gate licenses a pull.

### QA mutation floor rounds

The builder returns `PROOF_STATUS: gaps_found` when the mutation floor is unmet (that field is what the router reads as "floor met": `passed` only with an `assertion_falsified`). The floor's three branches live in `agents/qa-harness-builder.md` and are not restated here. The router may close the gap with a `re-qa-build` round:

```text
TaskCreate({
  subject: "CRAFTFLOW qa-harness-builder: Close the unmet mutation floor",
  description: "wf:{workflow_uuid}\nkind:remfix\norigin:qa-harness-builder\nphase:re-qa-build\nplan:.craftflow/qa/{workflow_uuid}/test-plan.md\nscope:N/A\nreason:{true finding source} {finding}: {named unfloored properties, tiers and waves, or the review finding}\n\nUnfloored or failing: {the named provable properties, tiers and waves, or the blocking finding verbatim}. Every `outcome: blocked` entry from the previous round with its `blocked_reason` verbatim: {list}. For each unfloored item, falsify a named assertion and record `applied_evidence` and `failing_assertion`, or move it to `TESTABILITY_BLOCKERS` naming the seam the product does not offer. Fix each review finding at its cited location. Do NOT modify product code.\n\nDenied reads: {quarantine}\n\n## Grants\n{one line per qa.negotiation.grants entry: name: granted|denied|ask}\nDo NOT ask the user anything: act within the grants; outside them return STATUS: BLOCKED, NEXT_ACTION: gate, GRANT_NEEDED naming the grant, and stop.",
  activeForm: "Closing the mutation floor"
}) -> qa_rebuild_task_id
TaskUpdate({ taskId: qa_rebuild_task_id, addBlockedBy: [qa_build_task_id] })
```

- **`kind:remfix` with `origin:qa-harness-builder`, `phase:re-qa-build` and `scope:N/A`.** The origin is never the router and never the reviewer: those origins resolve to the product builder on the dispatcher's remediation rows, an agent holding a product-code licence in the one phase that forbids it. The harness builder is the agent whose own suite is being repaired, so the origin is true, and the dispatcher row for the pair routes to it. **The true finding source goes in `reason:`** (`code-reviewer`, `silent-failure-hunter` or the mutation floor), because `scope:` takes only its enum value.
- **Append `remediation_history` on creation**: `{ts, phase, reason, cycle_number}`, `cycle_number` being the workflow's running remediation count from 1. The circuit breaker counts those entries. The QA-local cap and the artifact's entry count are two counters that must agree; where they disagree the artifact is authoritative.
- **Every round carries changed input**: the named unfloored items plus every `blocked_reason` of the round before. Never "try again"; the changed input is what makes the round legal.
- **Cap 2 rounds, then a user checkpoint** at the stop `qa_rebuild_cap` (a human-action stop, never automatic; its answers are in `route-advisory.md`), not a silent third. An unprovable suite is a decision, not a retry. The stop carries the last return's `TESTABILITY_BLOCKERS` and open findings.
- `TESTABILITY_BLOCKERS` and `SCOPE_INCREASES` lead to a BUILD offer through the handoff law (`route-advisory.md`): asked once, still asked under JUST_GO, never automatic. They are the honest exit, never a silent pass.

### QA harness review

OD-1 (approved): QA reviews the harness on two isolated axes, as BUILD standard does (ADR-0083), plus the hunt. When `qa-build` (or a `re-qa-build`) returns `PASS` with the mutation floor met, create all three tasks in one message, blocked on the build task. Each carries `## Review Base` and `Denied reads:`:

```text
TaskCreate({
  subject: "CRAFTFLOW code-reviewer: Review harness, {axis} axis",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:qa-review\nplan:.craftflow/qa/{workflow_uuid}/test-plan.md\nscope:N/A\nreason:Review the test harness\n\nReview the harness code at the paths in the builder's ARTIFACTS_CREATED and the manifest at its HARNESS_MANIFEST. Judge it as production code: it is.\nREVIEW_AXIS: {axis}\n\n{for spec: the Spec axis judges the harness against the approved scenario ids in .craftflow/qa/{workflow_uuid}/test-plan.md: every planned scenario id has a runnable implementation, no planned scenario is silently dropped, and every assertion could fail. For standards: the Standards axis judges the code quality, readiness gating, teardown and error handling, and ignores the plan.}\n\nDenied reads: {quarantine}\n\n## Review Base\n{BASE sha and package path}",
  activeForm: "Reviewing test harness"
}) -> qa_spec_reviewer_task_id, qa_standards_reviewer_task_id
TaskCreate({
  subject: "CRAFTFLOW silent-failure-hunter: Hunt silent failures in harness",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:qa-hunt\nplan:.craftflow/qa/{workflow_uuid}/test-plan.md\nscope:N/A\nreason:Audit harness for silently passing tests\n\nThe surface is the harness code at ARTIFACTS_CREATED and the manifest at HARNESS_MANIFEST. Hunt the harness-specific failure mode: assertions that cannot fail, swallowed errors in setup, teardown that ignores its own exit code, waits that mask races, and skipped tests that report as passed.\n\nDenied reads: {quarantine}\n\n## Review Base\n{BASE sha and package path}",
  activeForm: "Hunting harness failures"
}) -> qa_hunter_task_id
TaskUpdate({ taskId: <each of the three>, addBlockedBy: [qa_build_task_id] })
```

- The tasks are `phase:qa-review` (two, one `REVIEW_AXIS: spec` and one `REVIEW_AXIS: standards`) and `phase:qa-hunt`, dispatched in one message, with the sequential fallback when parallel dispatch is unavailable. Each reviewer sees only its own axis: the axes are isolated, so a well-written harness that misses planned scenarios is caught by the spec axis alone. The spec axis reads the scenario ids from `.craftflow/qa/{workflow_uuid}/test-plan.md`.
- The reviewer is `craftflow:code-reviewer`, the hunter `craftflow:silent-failure-hunter`. Neither is a QA agent for grants purposes: no `## Grants` block.
- The hunter is non-negotiable here: a harness that swallows errors does not fail, it reports PASS while proving nothing.

### QA review consequences

`code-reviewer` returns `APPROVE` or `CHANGES_REQUESTED`, and the hunter a clean or non-clean verdict; the failure stop gate halts only on `FAIL` or `BLOCKED`, so neither verdict reaches it. These rules are therefore router-owned:

- **A blocking finding halts advancement to `qa-execute`.** A `CHANGES_REQUESTED` on either axis, or a hunt finding that blocks (an assertion that cannot fail, a swallowed setup error, a teardown that ignores its own exit code, a skipped test reported as passed), stops the route here. Do not create the execute task until the finding is closed.
- **The consequence is a `re-qa-build`** from the template above: `kind:remfix` `origin:qa-harness-builder` `scope:N/A`, with the finding and its true source (`code-reviewer` or `silent-failure-hunter`) in `reason:`. It is counted by the same cap 2 and the same circuit breaker. It adds no phase token.
- **Minors do not evaporate.** Non-blocking Minors from `qa-review` or `qa-hunt`, and `HARNESS_ISSUES` that do not warrant a rebuild, append to the workflow artifact's `deferred_findings` array as `{source, phase_id, finding, severity: minor}`. QA's surfacing point is the report: show the accumulated array with `report.md`, in the same turn as the DEBUG offer.
- **A completed `re-qa-build` re-enters a fresh `qa-review`/`qa-hunt` pair**, blocked on the rebuild task exactly as the first pair was blocked on `qa-build`. It is never the shared re-review loop: no `re-review`, no `re-hunt`, no `re-verify`. The admission proof is the harness builder's own `MUTATION_CHECKS`, `RERUN_CLEAN` and `TEARDOWN_VERIFIED` evidence, not the product-fix triple (`COVERING_TESTS`, `TEST_COMMAND`, `TEST_OUTPUT`): QA's remfix is the test, so that triple could never be satisfied and the precondition gate would hang a correct round.
- The shared Rule matrix and Re-Review Loop of `remediation-and-research.md` and `SKILL.md` are route-neutral and unedited; this block is the QA carve-out, and `SKILL.md` section 11 points here.

### QA probe escalation

`qa_scope` escalates from probe to standard before the workflow advances when the harness builder reports non-empty `SCOPE_INCREASES` in either mode, or `BLOCKED_ITEMS` in `MODE: harness` with any entry other than a `denied grant:` item (a refused grant is the user's decision, not a scope finding). Note: a preflight `BLOCKED_ITEMS` never escalates, and neither does a `CURRENCY_GATE`: a missing prerequisite or a stale checkout is the ordinary result of a cheap first check, and promoting probe over one would make the cheapest scope the most expensive the moment anything is unset.
