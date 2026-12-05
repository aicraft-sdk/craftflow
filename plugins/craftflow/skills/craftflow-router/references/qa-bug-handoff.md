### QA bug candidates

QA is advisory about product defects: it offers DEBUG and never starts it. The only class that may be a candidate is `defect`; `missing-input` and `wrong-guess` failures are classified, counted and reported, and never emitted as `BUG_CANDIDATES`, so the offer below never asks to "debug" an environment variable. The vocabulary is declared in `_shared/route-qa.md`.

**Persist after validation.** Only after a `qa-executor` return passes the validator of `qa-execute.md` write its `BUG_CANDIDATES` to the workflow artifact at `qa.bug_candidates` and append `bug_candidates_recorded`, before any offer: the user may decline now and want the bugs tomorrow, and a candidate that existed only in conversation is lost at compaction. The `--record` call of `qa-execute.md` does this write for the executor's return (an empty list too); then append `bug_candidates_recorded`. An invalid return persists nothing: its candidates are not trusted, and the retry returns them again.

**Merge key.** A candidate is identified by (phase, `scenario`, `repro_command`), `phase` being the returning phase. A valid return from a phase replaces that phase's stored candidate set: a retry that rewords a repro does not double it, and a later clean return retires the stale ones. Other phases' candidates stay. Persist each return once.

**Merge preflight's candidates too.** On a valid `qa-preflight` return store its `BUG_CANDIDATES` under the phase `qa-preflight` the same way, with the same event and the same ordering. A preflight BLOCK is terminal for that run, so the executor is never dispatched, and the DEBUG offer is then the only path for a defect found at T1 to T4. Left unmerged, the cheapest phase's real finding is the one the route would drop.

### QA DEBUG offer

After `memory_finalized` of the QA workflow, if `qa.bug_candidates` is non-empty, ask once, in its own message, through `_shared/route-advisory.md` (`### Asking about a write handoff`): "QA found {n} bug candidate(s). Start DEBUG for one?" with the highest-severity title as the recommended option, "a different one", and "not now, they are recorded in the QA report".

- The offer is asked once and never re-offered after a decline (`handoff_declined`, whether `user_declined` or `non_interactive`): check the parent log for `handoff_declined` and `handoff_started` before asking. The candidates stay in the artifact and the report, and the user can ask later.
- **Under JUST_GO it is still asked.** JUST_GO never auto-accepts DEBUG, and the handoff CLI refuses the target without a recorded `handoff_accepted`.
- **A non-interactive host** (the three triggers of `route-advisory.md`) asks nothing and records `--record-decline --reason non_interactive --detail tool_unavailable|tool_error|no_answer`; a clear no is `--record-decline --reason user_declined`.
- A clear yes is `--record-accept --parent {qa_wf} --target DEBUG --answer "<the reply, verbatim>"`, then mint the child:

```bash
python3 {plugin_root}/scripts/craftflow_workflow_handoff.py --project {PROJECT_ROOT} --parent {qa_wf} --target DEBUG --input .craftflow/qa/{qa_wf}/bug-context.md --input-kind bug-context --source-route QA --accepted-answer {accepted_event_id}
```

The input file holds the `## QA Bug Context` below for the chosen candidate, written by the router before the call. The child is a NEW DEBUG workflow, never a phase inside QA: QA may not edit product code and DEBUG must. Its artifact carries `handoff.source_workflow_uuid` (the QA workflow) and its attempt counting starts fresh; QA's run is not a failed debug attempt. Adopt the child as `route-advisory.md` `### Adopting the handoff child` says. The DEBUG task graph is unchanged; only the investigator's first dispatch gains the section.

### QA Bug Context scaffold

Built from the selected candidate and added to the investigator's first dispatch; the field names are the candidate's own.

```text
## QA Bug Context

Source: QA workflow {qa_workflow_uuid}, scenario "{scenario}" ({tier})
Severity: {severity}
Baseline: {regression|never_worked|unknown} - {baseline_evidence}

### Pre-built repro loop (VERIFY BEFORE TRUSTING)
Environment setup: {env_setup_command}
Repro command:     {repro_command}
Deterministic:     {repro_deterministic} {hit_rate}
Expected:          {expected}
Actual:            {actual}

### Environment
Mode: {env_mode}
Services required: {services_required}
Services stubbed:  {services_stubbed}

### Boundary observations (pipeline order, pre-filled matrix)
| # | Boundary | Kind | Expected | Actual | Result |
|---|----------|------|----------|--------|--------|
{one row per boundary_observations entry}
First failing boundary: {first_failing_boundary}

### Variants exercised
{variants_exercised}

### Evidence (verbatim)
{evidence}

### QA's suspicion (HINT ONLY - form your own hypothesis)
Suspected: {suspected_service}
Basis: {suspicion_basis}
```

The investigator may not form a hypothesis before it has a deterministic repro loop, and building that loop is usually its most expensive phase. QA already has one: the failed scenario with an exact command against an environment it can describe, and its observation points are the boundary matrix the investigator would otherwise build by hand. The loop is still to be verified before it is trusted.

### QA anti-anchoring

`suspected_service` travels only with its `suspicion_basis`, always labelled as a hint, never phrased as a conclusion and never stripped of its basis to save tokens. QA observed behaviour from outside and did not read the code path; passing its guess as a finding makes the investigation converge fast on the wrong layer. A candidate with a `suspected_service` and no `suspicion_basis` omits the whole suspicion block. Everything else in the scaffold is observed evidence and passes through verbatim.

### QA re-run

When the QA-seeded DEBUG child's log has `memory_finalized` and its artifact has `proof_status` passed (a verified fix), mint the re-run automatically, with no question in normal and JUST_GO mode and one announce line `-> re-running the QA scenario that found it (source: {qa_wf})`:

```bash
python3 {plugin_root}/scripts/craftflow_workflow_handoff.py --project {PROJECT_ROOT} --parent {debug_wf} --target QA --source-qa-wf {qa_wf} --source-route DEBUG
```

An unverified fix mints nothing, and one verified fix mints one re-run: read the parent's log first and mint nothing when it already carries `handoff_started` with target QA and this `source_qa_wf`. The same guard applies to the DEBUG mint above (`handoff_started` for target DEBUG). Adopt the child as `route-advisory.md` says; it is a fresh QA workflow whose `source_wf` is the ORIGINAL QA workflow (the original ended with `memory_finalized` and is never reopened). The CLI copies the source's `Denied reads:` entries and `qa.negotiation` into it, so the executor runs under the same quarantine and grants.

The child reads `references/qa-bug-handoff.md` and then `references/qa-execute.md`, sets `phase_cursor` to `re-qa-execute`, seeds its own report from the template and dispatches:

```text
TaskCreate({
  subject: "CRAFTFLOW qa-executor: Re-run the scenario that found it (re-qa-execute)",
  description: "wf:{regression_workflow_uuid}\nkind:agent\norigin:router\nphase:re-qa-execute\nplan:.craftflow/qa/{source_qa_wf}/test-plan.md\nscope:N/A\nreason:Regression-run the scenario that surfaced {finding_title} after the DEBUG fix verified\n\nNOT a DEBUG task and NOT a resume of the original QA workflow. You are a fresh qa-executor run whose source workflow is {source_qa_wf}. Read that workflow's saved test plan and its built harness; execute ONLY the originating scenario plus its setup and teardown; assert the same observation points; apply the full evidence protocol with teardown verified and the scenario accounting reconciled for the subset you ran. Write your report to .craftflow/qa/{regression_workflow_uuid}/report.md and never overwrite the source workflow's report.md. Emit BUG_CANDIDATES only for defect-class failures. Never edit product code or tests.\n\nDenied reads: {quarantine}\n\n## Grants\n{one line per qa.negotiation.grants entry: name: granted|denied|ask}\nDo NOT ask the user anything: act within the grants; outside them return STATUS: BLOCKED, NEXT_ACTION: gate, GRANT_NEEDED naming the grant, and stop.",
  activeForm: "Re-running the originating scenario"
}) -> re_qa_execute_task_id
```

- **A new QA workflow, not a resume and not a DEBUG task.** Reopening the source artifact would falsify its own rollups, and a QA phase cannot run inside a DEBUG workflow.
- **`plan:` is the source's `test-plan.md`**; `scope:N/A` with the finding in `reason:`, because the scope enum has no per-scenario value.
- **A new report, never overwritten.** The re-run never overwrites the source's `report.md`: the fix's proof is a new artifact that cites the old one. The re-run follows `references/qa-execute.md` for verdicts and for a candidate it finds, which is a new offer in the child workflow, not a re-offer of the old one.
- A unit test proves the root cause is fixed; re-running the end-to-end scenario proves the user-visible symptom is gone, which is what QA originally claimed was broken.
