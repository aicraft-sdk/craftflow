### ORIENT

Announce `-> ORIENT workflow (signals: {matched keywords})`, then `Read()` `tools/craftflow-plugin/plugins/craftflow/skills/_shared/route-orient.md` and answer inline with the read-only tools you already have (search, read, symbol or reference lookup).

- No `cursor-wf.json` is written: ORIENT creates no workflow state.
- No `Task` dispatch, no subagent, no todo list and no Memory Update.
- Stop at understanding. A follow-up change request re-routes from scratch.

### CODEBASE-HEALTH

Announce `-> CODEBASE-HEALTH workflow (signals: {matched keywords})`, then `Read()` `tools/craftflow-plugin/plugins/craftflow/skills/_shared/route-codebase-health.md` and `tools/craftflow-plugin/plugins/craftflow/skills/_shared/route-advisory.md`. Write `cursor-wf.json` as at any workflow start, with type `CODEBASE-HEALTH` and `phase:codebase-health`. The chain is advisory: it never edits product code.

1. Scanner: invoke `Task` once (`subagent_type: generalPurpose`, foreground) with the `architecture-scanner` agent brief (the file in this skill's Agent File Paths table), Task Phase `codebase-health` and the request in `## Requirements`. Validate the returned Router Contract by the route file's `### CODEBASE-HEALTH contract validation`; a failure sets `pending_gate: architecture_scanner_failed`.
2. Report: print the project-relative `REPORT_PATH`. Do not open it.
3. Choice: ask in plain text, listing every candidate by number plus "None". Set `pending_gate: candidate_choice` in `cursor-wf.json` and stop; the next user turn is answered by `### Cursor route gate answers`. Under JUST_GO there is no question: pick as the route file says and go to the grill.
4. Grill: run `craftflow:brainstorming` inline in your own turn (never dispatched), seeded with the picked candidate card. Record the saved design in `results.codebase_health.design_file`; `pending_gate` stays `candidate_choice` until then.
5. Terminal: run the Memory Update inline and append `workflow_completed` (§ 8 step 8). `NO_CANDIDATES` and a declined choice end here with no handoff.
6. Handoff: a saved design hands off to PLAN with no question, by `### Advisory handoff (Cursor)` with `--host cursor --target PLAN --input {design_file} --input-kind design --source-route CODEBASE-HEALTH`; announce `-> handing off to PLAN (design: {path})`.

### QA (Cursor chain)

Announce `-> QA workflow (signals: {matched keywords})`, then `Read()` `tools/craftflow-plugin/plugins/craftflow/skills/_shared/route-qa.md` and `tools/craftflow-plugin/plugins/craftflow/skills/_shared/route-advisory.md`. Write `cursor-wf.json` as at any workflow start, with type `QA` and `phase_cursor: qa`. The chain is advisory: it never edits product code and never edits the tests of the code under test.

- One `Task` per agent (`subagent_type: generalPurpose`, foreground), with the agent brief from this skill's Agent File Paths table. Each brief says to `Read()` `tools/craftflow-plugin/plugins/craftflow/skills/qa-strategy/SKILL.md` first, because a `generalPurpose` Task does not load an agent's `skills:` frontmatter.
- Stamp `phase_cursor` and the phase status in `cursor-wf.json` before each Task, and set the Task Phase to the stamped value. `qa-preflight` is stamped as itself, never left at `qa`.
- Order: `qa-research` (one Task per source), grants negotiation, `qa-plan`, `qa-plan-review` (`qa-re-plan` and `qa-plan-review-2` only on findings), `qa_test_plan_approval`, `qa-preflight`, `qa-build`, `qa-review` and `qa-hunt`, `qa-execute` by the `qa-executor` agent (`re-qa-execute` after a DEBUG fix). The probe scope skips the review, hunt and plan-review tasks. The stage law is the `qa-*.md` files named by `references/qa-workflow.md`.
- Every Task carries `Denied reads:` and the `## Grants` block. A returned contract is validated by `### Cursor QA contracts`; a failed contract sets `pending_gate` to `{agent}_failed`.
- A bug candidate is persisted to the workflow artifact first. The DEBUG offer follows `### Advisory handoff (Cursor)` and is asked once, even under JUST_GO.

### Cursor QA contracts

These rows are the contract checks the QA chain applies. A Cursor `generalPurpose` Task never loads an agent's `skills:` frontmatter, so the brief names the skill file to Read by path.

| Agent | Contract check |
|---|---|
| qa-researcher | Validate with `scripts/craftflow_contract_validate_pilot.py --agent qa-researcher --stdin`. `STATUS=PASS` needs full or partial `SOURCE_COVERAGE` with a non-empty `USER_FLOW` or `SYSTEM_FLOW`, or empty or unavailable coverage with a `SOURCE_COVERAGE_REASON`; `STATUS=BLOCKED` needs `NEXT_ACTION: gate`, a non-empty `GRANT_NEEDED` and `BLOCKING true`; `STATUS=PASS` needs `BLOCKING false`, and with partial coverage a `SOURCE_COVERAGE_REASON` or a `GAPS` entry; a `complete: false` surface entry needs a `GAPS` entry. The brief tells the agent to Read `skills/qa-strategy/SKILL.md` first. |
| qa-harness-builder | Validate with `scripts/craftflow_contract_validate_pilot.py --agent qa-harness-builder --stdin`. The dispatch names `MODE: preflight` or `MODE: harness`. A preflight needs `SERVICES_PROVISIONED: []` (a non-empty value is a FAIL), and a non-empty `HUMAN_PREREQUISITES` or `CURRENCY_GATE` is `STATUS=BLOCKED` with `NEXT_ACTION: gate`, never PASS or FAIL; every failing check carries a `classification` of `missing-input`, `wrong-guess` or `defect`. A harness `STATUS=PASS` needs `RERUN_CLEAN` and `TEARDOWN_VERIFIED` true and at least one `assertion_falsified` mutation, and a `survived` mutation is a FAIL. `PRODUCT_CODE_TOUCHED: true` is a FAIL in both modes. The brief tells the agent to Read `skills/qa-strategy/SKILL.md` first. |
| qa-executor | Validate with `scripts/craftflow_contract_validate_pilot.py --agent qa-executor --project . --workflow-uuid {wf} --phase {phase} --stdin`; project and uuid are how the validator proves the workflow's own `.craftflow/qa/{wf}/report.md` is on disk and filled. `STATUS=PASS` needs every scenario passed, none blocked or failed, teardown clean, the environment ready and the report on disk; any blocked scenario forces BLOCKED; a leaked or not_run teardown forces FAIL; touched test or product code forces FAIL. Only `defect` failures become bug candidates. The brief tells the agent to Read `skills/qa-strategy/SKILL.md` first. |

### TRIAGE

Announce `-> TRIAGE workflow (signals: {matched keywords})`, then `Read()` `tools/craftflow-plugin/plugins/craftflow/skills/_shared/route-triage.md` and `tools/craftflow-plugin/plugins/craftflow/skills/_shared/route-advisory.md`. Write `cursor-wf.json` as at any workflow start, with type `TRIAGE` and `phase:triage`. The chain is advisory: it never edits product code and never posts to an issue tracker.

1. Agent: invoke `Task` once (`subagent_type: generalPurpose`, foreground) with the `triage-agent` agent brief (the file in this skill's Agent File Paths table), Task Phase `triage` and the issue reference or text in `## Requirements`. Validate the returned Router Contract by the route file's `### TRIAGE contract validation`; a failure, or a `NEEDS_GRILLING` from the final pass or any pass after it, sets `pending_gate` to `triage_agent_failed`.
2. Result: `TRIAGED` shows the brief path and the draft comment and is terminal. `NEEDS_INFO` asks the questions in plain text, sets `pending_gate: needs_info` and stops; JUST_GO still pauses. `WONTFIX` shows the reason and the draft comment, asks "yes" or "no" in plain text, sets `pending_gate: wontfix_confirm` and stops. `NEEDS_GRILLING` sets `pending_gate` to `needs_grilling` and runs `craftflow:brainstorming` inline in your own turn (never dispatched), seeded with `NEEDS_INFO_QUESTIONS`; the gate stays until the design is saved in `results.triage.design_file`, and a grill that ends with no design file is terminal with state `ready-for-human`. A second `NEEDS_GRILLING` sets `pending_gate: triage_grill_cap`, runs no third grill, asks for the domain answer in plain text and stops.
3. Later passes (after `needs_info`, after the grill, the final pass after `triage_grill_cap`, a retry): another `Task` of step 1 on the same workflow and the same `cursor-wf.json`, with the new input in `## Requirements` and "No more grilling" after a grill; never a new workflow.
4. Out-of-scope record: on "yes" at `wontfix_confirm` you write `.out-of-scope/{slug}.md` yourself, only for a rejected enhancement (a `WONTFIX_REASON` that does not start `already-implemented:`, `duplicate:` or `prior-rejection:`) and never over an existing file, under a slug matching `^[a-z0-9][a-z0-9-]*$`; the agent never writes it.
5. Terminal: run the Memory Update inline and append `workflow_completed` (§ 8 step 8). `ready-for-human`, `needs-info`, `wontfix` and a failure end here with no handoff.
6. Handoff: `ready-for-agent` asks once, in plain text, through `### Advisory handoff (Cursor)` with `--host cursor --target {BUILD|DEBUG} --input {brief_path} --input-kind brief --source-route TRIAGE` (BUILD for an enhancement, DEBUG for a bug); JUST_GO never accepts it, and a `cursor-agent -p` run that ends with the question unanswered leaves `pending_handoff` set.

### Advisory handoff (Cursor)

`Read()` `tools/craftflow-plugin/plugins/craftflow/skills/_shared/route-advisory.md` for the matrix, timing and never-re-offer law; this section is only the Cursor binding. A Cursor parent is finalized by `workflow_completed`, so every handoff call passes `--host cursor`:

```text
python3 tools/craftflow-plugin/plugins/craftflow/scripts/craftflow_workflow_handoff.py --host cursor --project . --parent {parent_wf} --target {PLAN|BUILD|DEBUG|QA} --input {path} --input-kind {design|brief} --source-route {ROUTE}
```

`--task-tools-available` is inherited from the parent artifact; pass it only to override.

- PLAN and the QA re-run mint with no question. On `child_workflow_uuid=` or `already_handed_off=`, adopt the child (`route-advisory.md` `### Adopting the handoff child`) and rewrite `cursor-wf.json` for it as at any workflow start, with `pending_handoff: null`. `workflow_completed` (appended at § 8 step 8) is the finalization signal.
- BUILD and DEBUG are asked in plain text. Set `pending_handoff` in `cursor-wf.json` to `{parent_wf, target, input_path, question}`, ask the `question`, and stop. A `cursor-agent -p` run that ends with the question unanswered leaves `pending_handoff` set: it is pending, not declined, and the next user turn answers it.

### Cursor handoff answers

Applied by § 1's precedence check while `pending_handoff` is non-null. The first reply that matches a row wins; nothing else routes the message.

| Reply | Action |
|---|---|
| "yes", "(a)", "accept", "go ahead" | Run `craftflow_workflow_handoff.py --record-accept --parent {parent_wf} --target {target} --answer "<the reply, verbatim>"`, then `craftflow_workflow_handoff.py --project . --parent {parent_wf} --host cursor --target {target} --input {input_path} --accepted-answer <accepted_event_id>`; rewrite `cursor-wf.json` for the child with `pending_handoff: null` |
| "no", "(b)", "decline", "skip" | Run `craftflow_workflow_handoff.py --record-decline --reason user_declined --parent {parent_wf}`; set `pending_handoff: null` |
| anything else | Re-ask `pending_handoff.question` verbatim and keep `pending_handoff` |

### Cursor route gate answers

Applied by § 1's precedence check when `pending_gate` does not start with `phase_`. Each route phase whose agent fails sets `{agent}_failed`; later route phases add their own gate rows here. Any other reply, including "skip" and "(b)", is re-asked verbatim: no route gate offers skip, because every route phase is mandatory.

| `pending_gate` | "retry" | "end" |
|---|---|---|
| `architecture_scanner_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `triage_agent_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `qa_researcher_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `qa_harness_builder_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `qa_executor_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `planner_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `plan_gap_reviewer_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `code_reviewer_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `silent_failure_hunter_failed` | re-dispatch the same task; clear `pending_gate` | record `workflow_failed`; run terminal memory; clear `pending_gate` |

| `pending_gate` | Reply | Action |
|---|---|---|
| `candidate_choice` | any reply once a candidate is picked (the grill is running) | the grill answer; `pending_gate` stays `candidate_choice` until the design file is saved |
| `candidate_choice` | a listed candidate number | record the pick and run the grill on that candidate |
| `candidate_choice` | "None" | terminal declined: run the Memory Update, append `workflow_completed`, no handoff; clear `pending_gate` |
| `candidate_choice` | a fresh unrelated request | terminal declined: run the Memory Update, append `workflow_completed`, no handoff; clear `pending_gate` |
| `candidate_choice` | anything else | re-ask the same question verbatim and keep `pending_gate`; a fresh unrelated request is the row above, not this one |
| `qa_test_plan_approval` | "approve" | append `test_plan_approved`; clear `pending_gate`; stamp `qa-preflight` and dispatch it |
| `qa_test_plan_approval` | a change request | run `qa-re-plan` with the change in `## Requirements`, then `qa-plan-review-2`; `pending_gate` stays until the plan is approved |
| `qa_grant_needed` | each grant named granted or denied | write the grants into `qa.negotiation.grants`; append `grant_recorded`; clear `pending_gate`; re-dispatch the blocked phase (cap 2) |
| `qa_preflight_human_prerequisites` | "done" or the currency choices | re-dispatch a fresh `qa-preflight` (stamp `phase_cursor` first); clear `pending_gate` |
| `qa_source_contradiction` | the authoritative source | record it in the feature map; clear `pending_gate`; continue to `qa-plan` |
| `qa_rebuild_cap` | "another round: <notes>" | run one more `re-qa-build` round with the notes, recorded as user-authorized; clear `pending_gate` |
| `qa_rebuild_cap` | "end" | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `qa_preflight_blocked_cap` | "done" | re-run `qa-preflight` once; clear `pending_gate` |
| `qa_preflight_blocked_cap` | "end" | record `workflow_failed`; run terminal memory; clear `pending_gate` |
| `needs_info` | "end" or "stop" | terminal with state `needs-info`: run the Memory Update, append `workflow_completed`, no handoff; clear `pending_gate` |
| `needs_info` | any other reply (the reporter's information) | append it to the triage input in `## Requirements`, clear `pending_gate`, dispatch the second `phase:triage` pass on the same workflow, never a new artifact |
| `needs_grilling` | any reply (the grill is running) | the grill answer; `pending_gate` stays `needs_grilling` until the design file is saved, then dispatch the second `phase:triage` pass on the same workflow |
| `wontfix_confirm` | "yes" | write `.out-of-scope/{slug}.md` for a rejected enhancement only, then terminal with state `wontfix`: run the Memory Update, append `workflow_completed`, no handoff; clear `pending_gate` |
| `wontfix_confirm` | "no" | terminal with state `ready-for-human` and no `.out-of-scope/` record: run the Memory Update, append `workflow_completed`, no handoff; clear `pending_gate` |
| `wontfix_confirm` | anything else | re-ask the same question verbatim and keep `pending_gate` |
| `triage_grill_cap` | "end" | terminal with state `ready-for-human`: run the Memory Update, append `workflow_completed`, no handoff; clear `pending_gate` |
| `triage_grill_cap` | any other reply (the user's domain answer) | run one final `phase:triage` pass on the same workflow with the reply and "No more grilling" in `## Requirements`; clear `pending_gate`; run no third grill |
