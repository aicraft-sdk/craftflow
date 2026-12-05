### QA preparation

QA builds and runs a test system over code that already exists and reports what it measured. It is an advisory route (`_shared/route-advisory.md`): it never writes product code, never edits the tests of the code under test, and offers DEBUG for a defect instead of starting it.

1. Announce `-> QA workflow (signals: {signals})`.
2. Scripts run from `{plugin_root}/scripts`, never from an installed copy. QA runs in the tree it was pointed at and offers no worktree: the harness it builds lives under `.craftflow/qa/{workflow_uuid}/`.
3. A QA workflow needs a session id; minting without one exits 2 and leaves nothing behind. Tell the user, and do not mint.
4. `proof_status` starts at `gaps_found` and becomes `passed` only on a valid executor PASS.
5. Read `references/qa-workflow.md` for the start and the task graph. Each later stage file is read when its stage is reached, not before. On a non-interactive host (`### QA gates and JUST_GO`) no stage ends a turn on a question, QA-versus-BUILD included (the announce is the routing decision, and a request to write tests over existing code is served here, committed tests being a BUILD offer after the report): assume, say so on screen and go on. The size of the repo is no reason to stop or ask: `qa_scope` sets the effort. There a halting gate is the end: record the end answer and run terminal memory, then stop. Stopping at the gate without both is a defect.

### QA scope

Record `qa_scope` once, before the research fan-out.

- **`probe`**: one service, one feature, integration tier only, an environment that already runs and a test command that already works. Reduced graph: no plan review, no harness review, no hunt.
- **`standard`**: the default, and always when the request spans services, includes a UI tier or needs provisioning.
- A `probe` escalates to `standard` only by `references/qa-build-and-review.md` `### QA probe escalation`. A preflight BLOCK never escalates it.

### QA isolation

- **Rule 1, planning mutates nothing.** During `qa`, `qa-research`, `qa-plan`, `qa-plan-review`, `qa-re-plan` and `qa-plan-review-2` no agent creates files outside `.craftflow/`, installs fixtures, provisions services or runs setup. The one write a plan phase makes outside it is the router's topology record, written by the topology CLI. No grant widens a planning phase.
- **`qa-preflight` is not a planning phase.** It probes the real environment (binds a port, stats a credential, runs `docker info`), which Rule 1 forbids during planning. Set `phase_cursor` to `qa-preflight` before dispatching it: a cursor left at `qa` reads as planning on resume.
- **Rule 2, Bash is a write surface.** Redirection, heredocs, `mkdir`, `rm`, package installs and container commands are mutations whatever the prompt calls them.
- **Rule 3, a denylist cannot stop content that arrives through another source.** A denied document quoted in a ticket, a merge request or an MCP response reaches an agent whole. The control is procedural: the agent recognises it, stops, self-reports and tags the affected findings. The router then records an artifact under `.craftflow/qa/{workflow_uuid}/research/`, checks whether the tagged facts were derived independently, and asks the user before the next dispatch: continue and exclude the tagged items, redo the step without the material, or abort.
- The QA isolation guard (`hooks/README.md`) enforces the denied reads and the planning-phase writes mechanically from the artifact's `phase_cursor`; Rules 1 to 3 remain the law where a hook cannot see.

### QA rules

- No QA agent edits product code. `qa-executor` also cannot edit tests: a run is made to pass by fixing the system, never the check.
- Environment unavailability is BLOCKED, never FAIL.
- A teardown failure is a workflow failure: teardown is its own scenario, and a leak forces FAIL.
- A scenario proven only against a stub is never PASS.
- Every dispatch carries `Denied reads:` and the `## Grants` block, rebuilt from `intent.constraints` and `qa.negotiation.grants` each time, never from a stored description.
- A QA agent never asks the user anything; the router owns every gate.

### QA failure vocabulary

One vocabulary, three values, declared here and used by `CHECKS[].classification` (preflight), `failure_class` (executor) and the Class column of `setup.md`:

- `missing-input`: only a human can supply it (a credential, a ticket, a decision).
- `wrong-guess`: the env plan predicted something the environment contradicted (a port, a command, a path).
- `defect`: the system under test misbehaves where the plan's expectation was sound.

Only `defect` is a bug candidate. `missing-input` and `wrong-guess` are classified, counted and reported, and never offered to DEBUG.

### QA gates and JUST_GO

- `qa_test_plan_approval` is automatic under JUST_GO (`auto: just_go`); the plan is still shown on screen.
- Never automatic, in normal or JUST_GO mode: `qa_grant_needed`, `qa_preflight_human_prerequisites`, `qa_source_contradiction`, `qa_rebuild_cap`, `qa_preflight_blocked_cap`, and the DEBUG offer.
- Each gate sets `pending_gate`, raises one question and halts. No Memory Update runs while one is pending.
- **On a non-interactive host the halting gates end the run:** at `qa_preflight_human_prerequisites`, `qa_source_contradiction`, `qa_rebuild_cap`, `qa_preflight_blocked_cap`, `qa_executor_failed`, `qa_grant_needed`, `qa_test_plan_approval` (wait mode) and the `human_action` checkpoints (`qa-human-checkpoint`, `qa-grant-cap-*`) ask nothing: take the end answer (`route-advisory.md`), record it, run terminal memory and stop with the reason on screen.
- **A non-interactive host** (the three triggers of `route-advisory.md` `### Asking about a write handoff`; check your tool list first, before drafting any question: `AskUserQuestion` absent, as in `claude -p`, is the first trigger) asks nothing before the first gate that needs a person: the sources question records no ticket and falls to detection, the repo-set confirmation takes the measured set, the topology confirmation takes the proposal derived from the repo, and where the tests live is not asked (QA writes only under `.craftflow/qa/`; committed tests are a BUILD handoff). State each assumption on screen; a question typed as prose ends a `claude -p` run, so none is asked. An interactive host, JUST_GO included, still asks every one.

### QA phases

`phase_cursor` of a QA workflow holds one of: `qa`, `qa-research`, `qa-plan`, `qa-plan-review`, `qa-re-plan`, `qa-plan-review-2`, `qa-preflight`, `qa-build`, `re-qa-build`, `qa-review`, `qa-hunt`, `qa-execute`, `re-qa-execute`. Set it before each dispatch. The mint passes `--workflow-type QA --phase qa`. The dispatcher maps `qa-execute` and `re-qa-execute` to `craftflow:qa-executor`, and the research, build, review and plan phases to their agents (`_shared/router-protocol.md`).
