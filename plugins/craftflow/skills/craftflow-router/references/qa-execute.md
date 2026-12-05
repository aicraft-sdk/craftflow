### QA execute dispatch

Runs when every review and hunt task of the last harness round has completed with no blocking finding (`references/qa-build-and-review.md`), or, in the probe variant, when `qa-build` has returned. Set `phase_cursor` to `qa-execute` before the dispatch.

Lay the report shape down here, not at plan time: a report skeleton sitting on disk from plan time reads as a run that produced nothing. A second execute run keeps the first report: rename it to `report.run-{n}.md` before the copy.

```text
Bash(command="cp \"{plugin_root}/templates/qa-report.template.md\" .craftflow/qa/{workflow_uuid}/report.md")
```

```text
TaskCreate({
  subject: "CRAFTFLOW qa-executor: Run test plan and report",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:qa-execute\nplan:.craftflow/qa/{workflow_uuid}/test-plan.md\nscope:N/A\nreason:Execute scenarios and produce report\n\nBring the environment up per the env plan, gate on readiness, execute every scenario in the test plan, assert all observation points, capture expected, actual and exit code per scenario, tear down, verify teardown, and write .craftflow/qa/{workflow_uuid}/report.md. report.md was seeded from templates/qa-report.template.md: fill that shape and keep every heading, including the ones whose answer is None. Classify every failing scenario with failure_class (missing-input | wrong-guess | defect), open the report with the failure-class counts, and emit BUG_CANDIDATES for defect-class failures only. Before any candidate, measure branch currency yourself, per repo the finding spans (git rev-parse --abbrev-ref HEAD, git rev-parse --short HEAD, git rev-list --count HEAD..{default_branch}, git status --porcelain), never copied from setup.md. Enumerate the sibling set before comparing. Do NOT edit test code or product code to make a run pass.\n\nDenied reads: {quarantine}\n\n## Grants\n{one line per qa.negotiation.grants entry: name: granted|denied|ask}\nDo NOT ask the user anything: act within the grants; outside them return STATUS: BLOCKED, NEXT_ACTION: gate, GRANT_NEEDED naming the grant, and stop.",
  activeForm: "Executing test plan"
}) -> qa_execute_task_id
TaskUpdate({ taskId: qa_execute_task_id, addBlockedBy: [qa_spec_reviewer_task_id, qa_standards_reviewer_task_id, qa_hunter_task_id] })
```

- The task is `phase:qa-execute`, blocked on every review and hunt task of the standard variant. The probe variant creates none of them, so there it is blocked on `qa_build_task_id` alone: a blocker naming a task that does not exist is not an ordering.
- The dispatcher maps `qa-execute` and `re-qa-execute` to `craftflow:qa-executor`. Fill `Denied reads:` from `intent.constraints` and the `## Grants` block from `qa.negotiation.grants` at every dispatch (`references/qa-preflight-and-grants.md`), never from a stored description.
- Record `git -C {tree} status --porcelain` right before the dispatch and compare it after the return: a difference outside `.craftflow/` while `TEST_CODE_TOUCHED` and `PRODUCT_CODE_TOUCHED` are both false is an invalid return (`qa_executor_failed`).
- Environment unavailability is BLOCKED, never FAIL, and a teardown failure is a workflow failure: the executor reports teardown as its own scenario and a leak forces FAIL.

### QA execute verdicts

Validate the return with `python3 "{plugin_root}/scripts/craftflow_contract_validate_pilot.py" --agent qa-executor --project {PROJECT_ROOT} --workflow-uuid {workflow_uuid} --phase {phase} --record --stdin`: a valid contract is stored as `results.qa_executor` (top-level `results`, never under `qa`) by that call, so hand-edit nothing; the TaskCompleted hook refuses to close the execute task before that record exists. `--project` and `--workflow-uuid` are how the validator proves `REPORT_FILE` is this workflow's own report on disk and filled: the seeded template does not pass (a placeholder left over, a `Verdict:` line other than STATUS, or a failure-class table that differs from `FAILURE_CLASS_COUNTS` is invalid). `--phase` is required with `--project`: a PASS must name exactly the scenario ids of `test-plan.md` (headings lead with the id), a `re-qa-execute` a subset of them. If the return ends with a `## Report (verbatim)` block (the host refused the executor's `Write`), save that block verbatim as `.craftflow/qa/{workflow_uuid}/report.md` first. `FAILURE_CLASS_COUNTS` is its `failure_class_counts` key. `proof_status` starts at `gaps_found` and becomes `passed` only on a valid PASS.

- **An invalid, missing or unparseable contract** (including a PASS whose report is not on disk, and a request for a grant that is already granted or denied) is `qa_executor_failed`: record `failure_stop_gate`, set `pending_gate`, and follow the failure law of `_shared/route-advisory.md`. The answers are "retry" (re-dispatch the same task) and "end"; there is no skip. Each retry is the user's answer, so the loop is human-bounded: no automatic retry and no counter; the `qa-executor-failed` gate of the QA machines (event INVALID, then RETRY or END) models it. A non-interactive host takes "end" (`_shared/route-qa.md`). No Memory Update runs while it is pending.
- **A valid FAIL or BLOCKED return is a result, not a failure.** It is never `qa_executor_failed` and starts no remediation loop of its own. Show the report path, the failure-class counts of the report, the failing scenarios with their classes, the bug candidates, `COVERAGE_GAPS`, `LEAKED_RESOURCES` and `TEARDOWN_EVIDENCE`, the `TEST_CODE_TOUCHED` and `PRODUCT_CODE_TOUCHED` flags, and the accumulated `deferred_findings` (in the same turn as the DEBUG offer), then continue to the memory step.
- **BLOCKED with `GRANT_NEEDED`** goes to the grant gate (`references/qa-preflight-and-grants.md`), which re-dispatches `qa-execute` under its cap of 2. A scenario blocked by a `denied` grant is in the report and the gate does not fire.
- **`REMEDIATION_NEEDED: true`** (`HARNESS_ISSUES` that undermine the evidence) is a harness bug, never a product verdict: it is a `re-qa-build` round of `references/qa-build-and-review.md`, counted by the same cap, followed by a fresh review pair and a fresh `qa-execute` task.
- **No QA PASS without `report.md` on disk.** Prose is not a report. A run whose report is missing is a failed contract, however the summary reads.

### QA regression run

`qa-execute` is re-runnable as a fresh workflow, with no research, planning or build. A regression run is a new QA workflow whose `source_wf` names the QA workflow whose saved `test-plan.md` and built harness it reuses. Mint it with the handoff CLI (`_shared/route-advisory.md`): `scripts/craftflow_workflow_handoff.py --project {PROJECT_ROOT} --parent {finalized_wf} --target QA --source-qa-wf {qa_wf} --source-route {ROUTE}`, where the parent is the finalized QA workflow itself for a regression the user asked for, or the DEBUG workflow that fixed a QA-seeded bug (`references/qa-bug-handoff.md`). **The mint is idempotent:** read the parent's log first and mint nothing when it already carries `handoff_started` with target QA and this `source_qa_wf` (a compaction or resume must not start a second run).

- The CLI copies every `Denied reads:` entry from the source workflow's `intent.constraints` and its `qa.negotiation` into the child, so the `## Grants` block and the `Denied reads:` line render from what the user already decided. Re-read both at every dispatch as usual.
- The child's task is `phase:qa-execute` (`re-qa-execute` for the re-run after a DEBUG fix), with `plan:` pointing at the source workflow's `test-plan.md`: the saving is legal because the plan is a durable artifact the executor reads rather than rebuilds. Seed the child's own `.craftflow/qa/{child_wf}/report.md` from the template; a regression run never overwrites the source's `report.md`, which is the durable record of what was wrong.
- It never ran the topology gate: its `results.topology` is null, so its memory step skips the topology write.

### QA memory and topology write

Before the Memory Update, update the topology record. This is router-inline, never an agent:

```text
python3 "{plugin_root}/scripts/craftflow_qa_topology.py" write {slug} --from .craftflow/qa/{workflow_uuid}/env-plan.md --corrections .craftflow/qa/env/{env_key}/setup.md --status executed --repos {paths}
```

- It folds in the `setup.md` corrections and the executor's observed facts; the write never replaces gotchas already in the record. `--repos` and an exit 2 or exit 1 are handled exactly as in `### QA topology gate` of `references/qa-plan.md` (only paths without a `: no member` warning; a failed write stops at the `human_action` checkpoint with the error line shown). On success append `topology_written` (`status: executed`).
- A run whose `results.topology` is null or absent (a regression run, or a workflow begun before the topology existed) skips the write and appends `topology_written` with `status: skipped`.
- Then create the Memory Update task, blocked on the execute task. The topology write and the candidate persistence of `references/qa-bug-handoff.md` both happen before the Memory Update task becomes runnable; no Memory Update exists while a pause gate, a failure stop or a human-action stop is pending (`_shared/route-advisory.md`).

```text
TaskCreate({
  subject: "CRAFTFLOW Memory Update: Persist QA learnings",
  description: "wf:{workflow_uuid}\nkind:memory\norigin:router\nphase:memory-finalize\nplan:N/A\nscope:N/A\nreason:Persist captured Memory Notes. ROUTER ONLY: execute inline. Follow references/memory-finalize.md § Memory Update task instructions (read it now if not in context). Never spawn Agent() for this task.",
  activeForm: "Persisting QA learnings"
}) -> memory_task_id
TaskUpdate({ taskId: memory_task_id, addBlockedBy: [qa_execute_task_id] })
```

Surface `deferred_findings` with the report after `memory_finalized`, then run the DEBUG offer of `references/qa-bug-handoff.md`.
