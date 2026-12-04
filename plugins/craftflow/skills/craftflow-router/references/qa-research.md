### QA capability discovery

Read-only, runs once, before any QA agent dispatch. Record results under `qa.qa_env_preflight`; the env plan consumes them.

- **Inventory the session's own tooling first.** Enumerate the MCP servers, skills, plugins and agents this session actually has, and plan to use them. Ticket and spec access, log access and UI driving often come from tooling, not from the repo. Discover at runtime; never hardcode a list.
- **Nothing is unavailable until a check that could have found it came back empty.** This holds for a tool, an MCP server, a repo, a path, a credential file. Never ask the user whether something exists on their machine: "do you have that repo cloned?" outsources a measurement one command can take, and returns a belief where `ls` returns a fact. Measure first, then ask what to do about what you measured.
- Detect and record each of these as available or unavailable:
  - container runtime: `docker info`, `podman info`
  - orchestration: `docker-compose.yml`, `compose.yaml`, `Tiltfile`, `skaffold.yaml`, `kind`, `k3d`
  - test-harness libraries: `testcontainers` in the dependency manifest
  - UI automation: Playwright installed, a browser-automation skill, `claude-in-chrome` tools
  - cloud ephemeral environments: project-declared tooling
  - log access: local stdout, or a hosted log platform (skill or MCP server)
- If nothing is available, do not fail: record `qa_env=none_detected` and route the env plan to `manual_instructions` mode. The plan documents the environment a human must provide and the workflow stops at a `human_action` checkpoint instead of pretending it can provision.
- A probe command blocked by the sandbox records `qa_env_preflight=degraded` and the run continues.

### QA repo set

Read-only, runs once, before the research fan-out. Enumerate every repository the feature's traced path touches, including ones this workflow does not intend to test, and measure whether each is present on this machine. Record the set under `results.qa_repo_set`: one entry per candidate with `present: true|false` and, when present, the resolved absolute path.

- Derive candidates from the request, the target repo's outbound calls and clients, its dependency manifest and any design docs found, not from what the user named. The repo nobody mentioned is the one this step exists to surface.
- Measure each candidate. A repo is absent only after a check that could have found it came back empty.
- **Recall the topology record.** Run `python3 "{plugin_root}/scripts/craftflow_qa_topology.py" resolve --repos {every present path}`, persist its JSON under `results.topology` and append `topology_resolved` (`match`, `slug`) to the event log. Put the outcome on the same screen as the repo set:
  - `one`: name the record, its `status` and `updated_at`.
  - `none`: say this is a first-time reconstruction, name the `derived_slug` the resolver minted (from the lexicographically first member, never a human-chosen name) and that the record is written under it when the plan returns.
  - `tie`: list the candidates and ask which one on this same screen; the pick is mandatory and is the slug for this run only (the `slug` field of `results.topology`), never persisted as an alias.
  - `superset`: say the record will be extended with the new members on write, never forked into a second record.
  - Print every entry of a non-empty `warnings` list on this screen, and name a renamed file when a later `write` returns a non-null `corrupt_renamed`.
- The record lives at `topology/{slug}/topology.md` under `$CRAFTFLOW_QA_HOME` (default `~/.craftflow/qa`). It is machine-local memory, not a workflow artifact.
- **Show the set on screen**: every candidate, its measured presence, its path. Get explicit confirmation of which repos are in scope for the code lane split. Dispatch the fan-out only after that confirmation. On a non-interactive host the confirmation takes the measured set and a `tie` takes the first candidate (`_shared/route-qa.md`): state both and dispatch.
- **Re-measure and re-present when the sources step surfaces a repo this set does not contain.** A ticket most often names the adjacent service nothing in the code points at. Fold the re-presentation into that step's own on-screen confirmation; do not raise a second gate.

This gate cannot be deferred to the topology gate in `qa-plan`: that runs after the fan-out has returned, when every lane is spent and an offer can be honoured only by re-running research. A repo excluded here is excluded from the feature map, the test plan and the harness, silently.

### QA sources

Resolve the available input sources and record `qa_sources`, each `available` or `unavailable`:

- `code`: always available.
- `spec_docs`: repo docs, `DESIGN.md`, `docs/**`, a wiki via a docs skill or MCP server.
- `tickets`: an issue tracker, and merge or pull requests from the code-review platform.
- `craftflow_artifacts`: `- Plan:` and `- Design:` in `activeContext.md ## References`, and `.craftflow/state/workflows/*.json`.

**The order is fixed: ask, detect, show, confirm.**

1. **Ask** the user which ticket, spec or epic this effort belongs to. One question beats an hour of wrong inference. On a non-interactive host (`_shared/route-qa.md` `### QA gates and JUST_GO`) ask nothing: state the assumption that no ticket is known and go to detect.
2. If they do not know or do not say, **detect**: branch name, recent commit subjects, `activeContext.md ## Current Focus`, open merge requests touching the feature's files.
3. **Show** what was found on screen, in the conversation and not only in a file, and **confirm** explicitly before any researcher is dispatched.
4. Only then mark sources `available`.

A test plan built from the wrong ticket tests the wrong system, and the failure is silent: everything passes against the wrong spec.

### QA quarantine

Before any researcher is dispatched, when the workflow implies quarantined material (a comparison baseline, out-of-scope repos, material that would bias the result), ask the user. On a non-interactive host ask nothing: state the assumption that nothing is quarantined beyond what the request names, record no `Denied reads:` entry and continue.

- **Grammar, stated once.** Record each answer as one string appended to the workflow artifact's `intent.constraints`: `Denied reads: <path>[, <path>...] — <reason>`. Paths are project-relative or absolute, separated by `, `; a trailing `/` means a directory; the separator before the reason is ` — ` (space, em dash, space); a string without that separator has an empty reason. `tests/fixtures/qa-denied-reads-cases.json` owns this grammar and the replay tests it; no other file restates it.
- **Fill rule, at every dispatch.** Fill the `Denied reads:` line of every QA agent dispatch from the current artifact's `intent.constraints`, never from a stored task description or from memory, including pending tasks and tasks created after a compaction. Join the `Denied reads:` entries, taking from each only the text after `Denied reads: ` so the prefix is never doubled, with `; ` between entries. The line is `Denied reads: None` only when `intent.constraints` holds no valid entry. When it is not `None`, add once after the line: "Do not read these by any channel; if any of it reaches you anyway, say so in your report and tag the findings it affected."
- A QA agent that reads denied material by any channel says so in `DENIED_READ_INCIDENTS` and tags the affected findings. The router excludes tagged findings from consolidation and tells the user; it does not discard the whole lane.
- **Resume rule.** On resume, re-read `intent.constraints` before the next dispatch; the fill rule then rebuilds every scaffold, so the quarantine survives compaction and fresh sessions.

### QA research fan-out

Fan-out is the default here. Each source is comprehensible alone, and all researchers are read-only, so there is no write surface to collide on.

Create one task per source marked `available` in `qa_sources`:

```text
TaskCreate({
  subject: "CRAFTFLOW qa-researcher: Scan {source}",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:qa-research\nplan:N/A\nscope:{source}\nreason:Build feature understanding from {source}\n\nScan ONLY the {source} surface. Report what this source says the feature does, from both the user's side and the system's side. Report gaps and anything this source contradicts. Do not read the other sources.\n\nDenied reads: {quarantine}\n\n## Grants\n{one line per qa.negotiation.grants entry: name: granted|denied|ask}\nDo NOT ask the user anything: act within the grants; outside them return STATUS: BLOCKED, NEXT_ACTION: gate, GRANT_NEEDED naming the grant, and stop.",
  activeForm: "Scanning {source}"
}) -> researcher_task_id_{source}
```

`{source}` is `code`, `spec_docs`, `tickets` or `craftflow_artifacts`; the `## Grants` block is rendered per `references/qa-preflight-and-grants.md`.

- **Scope isolation is deliberate.** Each researcher reads one source and is blind to the others. A researcher that reads both ticket and code reconciles them in its head and the contradiction, the highest-value output of this step, disappears.
- **Split the code lane per repo.** When the feature spans several services, dispatch one code researcher per repository over the repo set confirmed above, with `scope:code:{repo}`. Cross-repo contract mismatches (a field one service sends and another never reads) are the signature defect of a multi-service feature and vanish when one agent reconciles all the repos.
- **Declaring the other side out of scope does not make it testable by stub.** A stub authored from one side's belief cannot disagree with that side, so the scenario it serves goes green whether or not the real service reads the field. When an adjacent repo is present and its wire is in the traced path, it gets a lane. When it is genuinely absent the harness may stub it, but every scenario that depends on that stub carries an `unproven by stub` row in the test plan's known-gaps table, saying that a green run is consistent with the real service never having read the field. The scenario stays in the wave count and the id rollups, is excluded from the coverage `Cases` column, and the difference is carried in the uncovered column. A gap silently deducted from a total is indistinguishable from an arithmetic error; a gap with a row is a finding.
- **Anti-anchoring.** When `## Project Patterns` or any memory section is itself one of the sources a lane reads (`craftflow_artifacts` most often), omit it from the other lanes' scaffolds. Injecting it everywhere leaks one lane into all of them.
- Validate each return with `python3 "{plugin_root}/scripts/craftflow_contract_validate_pilot.py" --agent qa-researcher --stdin`. A `BLOCKED` return with `NEXT_ACTION: gate` raises one batched grant question and re-dispatches; it is not a failure.

### QA consolidation

After all researchers return, the router merges them inline, with no agent, into `.craftflow/qa/{workflow_uuid}/feature-map.md`, copied from `{plugin_root}/templates/qa-feature-map.template.md`. The router has seen every lane, raises the gates only a user can answer, and needs the result for every later decision; an agent would relocate the same context and force a re-read.

- Contradictions between sources are recorded, never resolved by the router: resolving one is a user decision or a QA finding. A contradiction is two sources disagreeing with each other about what the product should do; a source asking for behaviour the code does not have is a test target, expected to fail as a defect, and raises no gate.
- The `Changes what we test?` column is the filter. A contradiction with no test-design consequence is documentation debt and belongs in section 8. Keep only the two or three that decide whether the run measures anything in section 3, marked `blocking`, and settle each by a probe scenario or by the user before the plan is trusted.
- Section 8 must leave the workflow. Live defects, stale artifacts and product disagreements found here outlive the test effort: show them with the feature map instead of letting them die in an artifact nobody re-opens.
- When consolidation surfaces a contradiction that changes what should be tested, halt on `pending_gate="qa_source_contradiction"` and ask the user which source is authoritative. Never plan against an unresolved contradiction.
- Exclude findings a researcher tagged as sourced from denied material, and list them for the user.
