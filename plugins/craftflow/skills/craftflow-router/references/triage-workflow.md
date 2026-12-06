### TRIAGE start

Read `_shared/route-triage.md` first; this file is only the Claude Code task graph. Mint the workflow with the `references/workflow-start.md` "Parent workflow creation" helper, passing `--workflow-type TRIAGE --phase triage` (the parent task's `phase:` is `triage` too), then create the agent task below. A pre-minted handoff child never takes this path.

### TRIAGE task graph

```text
TaskCreate({
  subject: "CRAFTFLOW triage-agent: Triage {issue_ref}",
  description: "wf:{workflow_uuid}\nkind:agent\norigin:router\nphase:triage\nplan:N/A\nscope:N/A\nreason:Advisory issue triage\n\nTriage the issue and write .craftflow/triage/{workflow_uuid}/brief.md when it is ready for an agent.",
  activeForm: "Triaging the issue"
}) -> triage_task_id
```

The dispatcher row `triage` maps the task to the `triage-agent` agent. Put the issue reference or text in `## Requirements` and pass `Parent Workflow ID:` so the agent can name the brief folder. Every later pass (after `needs_info`, after the grill, the final pass after `triage_grill_cap`, a retry) is another task of this template on the same workflow with `reason:Second pass` and the new input in `## Requirements`; never mint again. Completion is router-owned under task-tool fallback: when `capabilities.task_tools_available` is false follow `references/task-tool-fallback.md`, and mark the agent task completed from its validated Router Contract.

### TRIAGE after the agent

1. Validate the contract (`{plugin_root}/scripts/craftflow_contract_validate_pilot.py --agent triage-agent --workflow-uuid {workflow_uuid} --project {PROJECT_ROOT}`, never the installed copy) and handle a failure as `_shared/route-triage.md` `### TRIAGE contract validation` says: `triage_agent_failed` is answered "retry" or "end" only.
2. Act on the valid state as `_shared/route-triage.md` says: show the brief path and the draft comment for a `TRIAGED` result; pause at `needs_info`, `wontfix_confirm` or `triage_grill_cap` and end the turn (never automatic, JUST_GO included: under JUST_GO the route still pauses); run the grill for the first `NEEDS_GRILLING`, then the second pass with "No more grilling" in `## Requirements`. A grill that ends with no design file is terminal with state `ready-for-human`, and a `NEEDS_GRILLING` from the final pass or any pass after it is `triage_agent_failed`, not a third grill.
3. On "yes" at `wontfix_confirm` write the `.out-of-scope/` record yourself, only for a rejected enhancement (a `WONTFIX_REASON` that does not start `already-implemented:`, `duplicate:` or `prior-rejection:`) and never over an existing file, under a slug matching `^[a-z0-9][a-z0-9-]*$`; "no" writes nothing and ends in state `ready-for-human`; any other reply is re-asked verbatim. The agent never writes `.out-of-scope/`.
4. Create the Memory Update task only at a terminal state (completed, `needs-info` ended, declined, `ready-for-human`, or `workflow_failed`), never while a gate or failure stop is pending. A memory target file that does not exist yet is created first from the `craftflow:session-memory` template, and is never a reason to stop before `memory_finalized`:

```text
TaskCreate({
  subject: "CRAFTFLOW Memory Update: Persist triage learnings",
  description: "wf:{workflow_uuid}\nkind:memory\norigin:router\nphase:memory-finalize\nplan:N/A\nscope:N/A\nreason:Persist captured Memory Notes. ROUTER ONLY: execute inline. Follow references/memory-finalize.md § Memory Update task instructions (read it now if not in context). Never spawn Agent() for this task.",
  activeForm: "Persisting triage learnings"
}) -> memory_task_id
```

5. Once `memory_finalized` is logged and the state is `ready-for-agent`, ask the handoff question once and in the same turn, as `_shared/route-advisory.md` `### Asking about a write handoff` says (BUILD for an enhancement, DEBUG for a bug, brief path in the question). On a clear yes record it and mint:

```bash
python3 {plugin_root}/scripts/craftflow_workflow_handoff.py --project {PROJECT_ROOT} --parent {workflow_uuid} --target {BUILD|DEBUG} --input {brief_path} --input-kind brief --source-route TRIAGE --accepted-answer {accepted_event_id}
```

`{plugin_root}` is the router skill's Base directory + `/../..` (the loaded plugin, never the installed copy). Read the `child_workflow_uuid=` line and adopt the child as `_shared/route-advisory.md` `### Adopting the handoff child` says. A host that cannot ask records `handoff_declined` with `non_interactive` and mints nothing. Every other terminal state offers nothing.
