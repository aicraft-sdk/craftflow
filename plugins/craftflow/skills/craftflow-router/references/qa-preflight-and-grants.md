### QA grants negotiation

Runs once, router-inline, after `### QA capability discovery` has measured the machine and before `### QA repo set` and the research fan-out. `references/qa-research.md` points here for the `## Grants` block.

- **Propose only what the measurement shows this run needs.** A grant nothing will use is noise, and noise is how a user stops reading the question. Never propose the whole list.
- The grants are `mcp_servers, settings_changes, db_access, package_install, service_start, external_network, writes_outside_allowlist`. Each answer is `granted|denied|ask`. `ask` means: when an agent first needs it, it returns `STATUS: BLOCKED` with `NEXT_ACTION: gate`, and the router raises one batched question (`### QA grant gate`). An agent never asks.
- Ask the approval policy in the same question: `test_plan_approval: wait` (halt on the reviewed plan, the default) or `run`. The gate itself is owned by `references/qa-plan.md`.
- **No grant needed: no question.** Record every grant as `ask` and the policy as `wait`.
- **Grants are never automatic** (FR-007; unlike the upstream route, which accepts its own proposals under JUST_GO). Under JUST_GO a needed grant is still asked, in exactly one `AskUserQuestion`.
- **A non-interactive host cannot answer.** Use the detection of `route-advisory.md` `### Asking about a write handoff` (the three triggers: no `AskUserQuestion` tool, an error, no answer). Then ask nothing and never ask again: every grant stays `ask`, the policy stays `wait`, and the record carries `declined: non_interactive` and the matching `detail` (`tool_unavailable|tool_error|no_answer`). The first agent that needs a grant then reaches the grant gate, which stops there instead of asking (`### QA grant gate`).
- **Persist before any dispatch:** `qa.negotiation.grants` (all seven names), `qa.negotiation.test_plan_approval`, `qa.negotiation.users_words` (verbatim, or `null` when nothing was asked), `qa.negotiation.recorded_at`, and `qa.negotiation.declined` when the host was non-interactive. Then append `negotiation_recorded` (once) to the event log.
- **On resume** an artifact with no `qa.negotiation` (begun before this step existed) takes the defaults before the next dispatch: every grant `ask`, `test_plan_approval: wait`, and `negotiation_recorded` with `users_words: null`.
- Any grant the user changes outside the gate (a plan clarification's answer, a checkpoint's answer) is written the same way: `qa.negotiation.grants` and `grant_recorded`.

### QA Grants block

Every QA agent dispatch carries, after its task text, a `## Grants` section rendered from `qa.negotiation.grants`: one line per grant, `name: granted|denied|ask`, followed by exactly one of two sentences.

- **Acting dispatches** (`qa-research`, `qa-preflight`, `qa-build`, `re-qa-build`, `qa-execute`, `re-qa-execute`: the agents that touch a machine): `Do NOT ask the user anything: act within the grants; outside them return STATUS: BLOCKED, NEXT_ACTION: gate, GRANT_NEEDED naming the grant, and stop.`
- **Planning dispatches** (`qa-plan`, `qa-re-plan`, `qa-plan-review`, `qa-plan-review-2`: read-only): `Plan within these grants. A plan that needs a grant marked denied or ask is an open decision.` The planner returns `STATUS: NEEDS_CLARIFICATION` naming the grant in `USER_INPUT_NEEDED`; the reviewer records a FINDING. Neither asks the user.
- **Not QA agents** (`qa-review`, `qa-hunt`: the reviewer and hunter reading the harness): no block. They touch no machine and ask no one.

Render the block from the artifact at every dispatch, including tasks created before a compaction, never from a stored task description. The sentences live here and in the dispatches; an agent file states the duty, never the wording.

### QA grant gate

The gate is `qa_grant_needed`. On `STATUS: BLOCKED` with `NEXT_ACTION: gate` and a non-empty `GRANT_NEEDED` from any acting QA agent:

1. Persist `{phase, grants, blocks}` to `qa.negotiation.pending_grant`.
2. Append `grant_requested` to the event log and set `pending_gate` to `qa_grant_needed`.
3. Raise exactly one `AskUserQuestion` naming every grant requested and what each blocks, batched. Under JUST_GO it is still asked. On a non-interactive host raise none: stop at this gate with the grants still `ask`.
4. On the answer write each grant into `qa.negotiation.grants` as `granted` or `denied`, append `grant_recorded`, clear `pending_grant` and `pending_gate`, and re-dispatch a fresh task of the blocked phase with the re-rendered `## Grants` block.

- **Cap: 2 re-dispatches per phase, then a `human_action` checkpoint** (counters `grant_research`, `grant_build`, `grant_execute` of the QA machines, capped by `qa_preflight_redispatch_max`) carrying the pending grants. A `denied` answer re-dispatches too: the agent then works without the grant and records what it blocks, never a product verdict, never a second request, never a scope finding.
- A `BLOCKED` return with an empty `GRANT_NEEDED` is not this gate's. A harness-builder return blocked by a denied grant alone (`NEXT_ACTION: abort`, nothing to ask) stops at a `human_action` checkpoint carrying its `BLOCKED_ITEMS`: only the user can change the plan or the grant. When the user changes the plan instead, route `qa-re-plan`.
- A `qa-preflight` return that carries `GRANT_NEEDED` beside prerequisites or a currency gate is still one question: the grant lines fold into the preflight batched ask (the `pending_grant` write and the `grant_requested` event still happen), and the preflight cap counts both.
- A request for a grant already `granted` or already `denied` is a contract violation, not a gate: record `failure_stop_gate` and set `pending_gate` to the requesting agent's `{agent}_failed` (`_shared/route-advisory.md`), with no question and no re-dispatch.
- A grant re-dispatch of `re-qa-build` is not a mutation-floor round: it does not count toward the 2 rounds of `qa-build-and-review.md`. It is capped by the 2 re-dispatches above, per phase.

### QA preflight

Dispatches `craftflow:qa-harness-builder` in `MODE: preflight`. It is its own phase because a preflight BLOCK arriving through `qa-build` would be indistinguishable from a build failure, and telling `missing-input` from `defect` is the point.

Create the task as `phase:qa-preflight`. Set `phase_cursor` to `qa-preflight` before dispatching: the bare parent value `qa` is a planning phase, and leaving the cursor there resumes the workflow at the wrong phase. Then:

```text
TaskCreate({
  subject: "CRAFTFLOW qa-harness-builder: Can this run happen?",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:qa-preflight\nplan:.craftflow/qa/{workflow_uuid}/test-plan.md\nscope:N/A\nreason:Measure the environment before anything expensive runs\n\nRun in MODE: preflight. Read .craftflow/qa/env/{env_key}/setup.md if it exists (T0). At T0 also measure branch currency for EVERY repo in the topology: enumerate the repo set from the feature map and env plan first, then per repo run git rev-parse --abbrev-ref HEAD, git rev-parse --short HEAD, git rev-list --count HEAD..{default_branch} and git status --porcelain, and emit a REPO_CURRENCY row for each. Emit a CURRENCY_GATE entry for every repo with commits_behind > 0 and for no other reason; a modified tree is a measured fact, never a gate trigger. Do NOT fast-forward, rebase or otherwise move any checkout. Then run checks in strict cost order T1 to T4 and STOP THERE. Never boot a service: report SERVICES_PROVISIONED: []. Classify every failing check as missing-input, wrong-guess or defect. Measure which human-owned prerequisites are ACTUALLY missing rather than transcribing the env plan's predicted list, and give every one a real acquisition recipe. Append everything measured to the setup record, never overwrite.\n\nDenied reads: {quarantine}\n\n## Grants\n{one line per qa.negotiation.grants entry: name: granted|denied|ask}\nDo NOT ask the user anything: act within the grants; outside them return STATUS: BLOCKED, NEXT_ACTION: gate, GRANT_NEEDED naming the grant, and stop.",
  activeForm: "Measuring the environment"
}) -> qa_preflight_task_id
TaskUpdate({ taskId: qa_preflight_task_id, addBlockedBy: [qa_plan_review_task_id, qa_replan_task_id, qa_plan_review_pass2_task_id] })
```

- **Blockers:** the three plan-review tasks, so the ordering is unchanged. In the probe variant those tasks are never created; there, block on `[qa_plan_task_id]` alone (probe: on qa-plan). A blocker naming a task that does not exist is not an ordering.
- **The result goes to `results.qa_preflight`, never `results.qa_harness_builder`.** One agent runs both phases, and a shared slot lets the build's return overwrite the measurement the build was gated on. Persist the contract to `qa.preflight`.
- Validate the return with `python3 "{plugin_root}/scripts/craftflow_contract_validate_pilot.py" --agent qa-harness-builder --stdin`.
- **The failure vocabulary** has three values: `missing-input` (only a human can supply it), `wrong-guess` (the env plan predicted wrongly), `defect` (the product is broken). A failed check with no class is invalid output. A `defect` also becomes a `BUG_CANDIDATES` entry; never offer DEBUG mid-run.
- **Four rules.** Preflight never boots a service (`SERVICES_PROVISIONED: []`). A missing prerequisite is `BLOCKED`, never `FAIL`. A checkout is never moved unasked: only an answered currency gate licenses a pull, and `qa-build` is bound identically. No product code is edited.
- `qa.qa_env_preflight` (capability discovery, read-only, before any dispatch) and `qa.preflight` (this phase, after plan review) are different keys for different questions; never conflate them.

### QA preflight batched ask

Router-owned; the agent never raises it. On `STATUS: BLOCKED` with a non-empty `HUMAN_PREREQUISITES` or a non-empty `CURRENCY_GATE`, two independent triggers and one question. A currency entry is a decision the human must make, not a prerequisite to acquire; do not force it into that list.

1. Persist the prerequisites verbatim to `qa.preflight.human_prerequisites`, the gate entries to `qa.preflight.currency_gate`, and the rest of the contract to `qa.preflight`.
2. Append `preflight_blocked` to the event log (plus `grant_requested` when the return also carries `GRANT_NEEDED`).
3. Set `pending_gate` to `qa_preflight_human_prerequisites`.
4. Raise exactly one `AskUserQuestion`, in its own message, listing every prerequisite with its `acquisition` recipe and what it blocks, every `CURRENCY_GATE` repo with its `commits_behind` and its three options (take the option text verbatim), and any folded grant. One batched question, whatever mix produced it, raised once and not drip-fed across a bring-up. It is a gate: it is raised under JUST_GO, and the workflow cannot advance until it is answered.

On the answer, re-dispatch a fresh `qa-preflight` task (set `phase_cursor` again first). There is no `re-qa-preflight` phase: its retry arrives from the user, in place.

**Cap: 2 re-dispatches, then the `human_action` stop `qa_preflight_blocked_cap`.** The third BLOCKED return raises no question and no fourth dispatch. It is a human-action stop, never automatic (its answers are in `route-advisory.md`). The stop carries the last measured `HUMAN_PREREQUISITES` and `CURRENCY_GATE` verbatim: two unresolved preflights is an environment the user must fix outside this workflow, and a third measurement has no evidence it will differ. The cap counts every gate that re-dispatches preflight.

### QA setup record

The setup record is `.craftflow/qa/env/{env_key}/setup.md`, created by the agent from `templates/qa-setup.template.md`. `{env_key}` is `{basename(repo)}-{env_mode}`. It is environment-scoped, machine-local and append-only, not a per-run workflow artifact: two features tested against one topology share nearly every fact.

- It records only what was measured: every row carries `How observed` and `Observed output`. A stable row whose re-probe disagrees becomes `superseded` (`SETUP_RECORD_STALE: true`); a derived row whose fingerprint no longer matches becomes `unverified`; a currency row is `volatile` and always re-checked.
- Pass the `env_key` in the dispatch and read `SETUP_RECORD` and `SETUP_RECORD_STALE` from the return into `qa.preflight`. Never write a secret's value into it.
- Where a measurement contradicts `env-plan.md`, the agent reports `ENV_PLAN_CORRECTIONS`. The measurement wins; surface each correction with the next plan or report.
