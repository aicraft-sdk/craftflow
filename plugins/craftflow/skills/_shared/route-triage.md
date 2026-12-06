### TRIAGE preparation

TRIAGE answers a request to triage an issue or pull request ("triage incoming issues", "look at #12 and triage it", "triage the issue in ISSUE-12.md"). It is an advisory route: one `triage-agent` pass reads the issue, verifies it and either writes an agent-ready brief or asks the user a precise question. It never edits product code, never posts to an issue tracker (the agent only drafts a comment for the user) and never writes `.out-of-scope/` itself.

Announce `-> TRIAGE workflow (signals: ...)`. Run every `scripts/` helper named here from the loaded plugin (the router skill's Base directory + `/../../scripts`), never from the installed copy, which may be older. The Claude task graph is `references/triage-workflow.md`, the Cursor chain is `cursor-router/references/routes.md`, and `_shared/route-advisory.md` owns pauses, failure stops, terminal-only memory and the handoff. Put the issue reference, file or pasted text the user gave in `## Requirements`. Dispatch the agent with effort `medium`: append the `medium` steering directive as the last line of `## Task Context` and record it in `telemetry.effort`.

### TRIAGE states

A valid result is exactly one of five outcomes:

| Outcome | Agent result | Router action |
|---|---|---|
| ready-for-agent | `TRIAGED`, `STATE ready-for-agent`, a brief | terminal, then the handoff question |
| ready-for-human | `TRIAGED`, `STATE ready-for-human` | terminal, no offer |
| needs-info | `NEEDS_INFO` | pause at `needs_info` |
| wontfix | `WONTFIX` | pause at `wontfix_confirm` |
| domain ambiguity | `NEEDS_GRILLING` true | grill at `needs_grilling` |

The agent decides by its autonomous-transform table: a wontfix is a STOP (the agent never closes an issue itself), a bug it cannot reproduce is `NEEDS_INFO`, and domain ambiguity is `NEEDS_GRILLING`. The router never overrides a state.

### TRIAGE brief

The brief is `.craftflow/triage/{workflow_uuid}/brief.md` and stands alone: title, category, summary, current and desired behavior, key files, `## Acceptance criteria`, out of scope and evidence. `ready-for-agent` always has one. It is the handoff input; a draft tracker comment (`DRAFT_COMMENT`, always ending with an AI disclaimer line) is shown to the user and never posted.

### TRIAGE pauses

Every pause sets `pending_gate`, asks one question and ends the turn. None is automatic, JUST_GO included: under JUST_GO the route still pauses at `needs_info`, `wontfix_confirm` and `triage_grill_cap`, and runs the grill as PLAN brainstorming runs it. Each question must have been asked before its reply counts as an answer.

`needs_info`: ask the agent's `NEEDS_INFO_QUESTIONS` in one message. Any reply other than "end" or "stop" is the reporter's information: append it to the triage input in `## Requirements`, clear `pending_gate` and dispatch a second `phase:triage` task on the same workflow, never a new artifact or mint. "end" or "stop" is terminal with state `needs-info` (terminal memory, no handoff).

`wontfix_confirm`: show `WONTFIX_REASON` and the draft comment and ask for "yes" or "no". "yes" confirms: write the `.out-of-scope/` record (below), then terminal with state `wontfix`. "no" is terminal with state `ready-for-human`, no record. Any other reply is re-asked verbatim with `pending_gate` kept.

### TRIAGE grill

`NEEDS_GRILLING` sets `pending_gate` to `needs_grilling`. Seed `craftflow:brainstorming` with `NEEDS_INFO_QUESTIONS` (the open domain questions) and run it in the main context, one unresolved question at a time. While the grill runs every reply is a grill answer and the gate stays `needs_grilling`; it clears only when the design file `docs/plans/YYYY-MM-DD-<slug>-design.md` is saved and captured in `results.triage.design_file`. Then run the second `phase:triage` pass on the same workflow with the design path and the line "No more grilling" in `## Requirements`. A grill that ends with no design file is terminal with state `ready-for-human`.

A second `NEEDS_GRILLING` (from that second pass) is a human-action stop: set `pending_gate` to `triage_grill_cap`, run no third grill and ask the user for the domain answer. Any reply other than "end" runs one final `phase:triage` pass with the reply and "No more grilling" in `## Requirements`; "end" is terminal with state `ready-for-human`. A `NEEDS_GRILLING` from the final pass, or from any pass after it (a retry or a resumed `needs_info`), is a `triage_agent_failed` stop.

### TRIAGE out-of-scope record

Only the router writes `.out-of-scope/{slug}.md`, only after "yes" at `wontfix_confirm`, and only for a rejected enhancement: `CATEGORY` enhancement and a `WONTFIX_REASON` that does not start `already-implemented:`, `duplicate:` or `prior-rejection:`. Those three, and every bug, end with no record; an already-implemented issue is answered by pointing at the code in the reason. The slug is the lower-case, hyphenated concept and matches `^[a-z0-9][a-z0-9-]*$`; the router writes only `.out-of-scope/{slug}.md`, never another path, and the file holds the concept, the reason and the issue reference. An existing file is never overwritten. A declined, ended or failed WONTFIX writes nothing. A `WONTFIX_REASON` is free text or starts exactly `already-implemented:`, `duplicate:` or `prior-rejection:` followed by text; the validator rejects any other spelling of those prefixes, because the router reads the prefix.

### TRIAGE contract validation

Extract the agent's `verdict:`/`rationale:` block and validate it with `scripts/craftflow_contract_validate_pilot.py --agent triage-agent --workflow-uuid {workflow_uuid} --project {PROJECT_ROOT}`, which also checks the cross-field rules: STATUS and STATE pair up, `NEEDS_INFO` has at least one question, `ready-for-agent` has `BRIEF_PATH` equal to `.craftflow/triage/{workflow_uuid}/brief.md` exactly with the file on disk (a non-empty regular file, not a symlink, with an `Acceptance criteria` heading), and `BRIEF_PATH` outside that folder is invalid. A contract that is missing, rejected by the validator or answers the final pass with `NEEDS_GRILLING` is an agent failure: set `pending_gate` to `triage_agent_failed` and follow the failure law of `_shared/route-advisory.md`.

### TRIAGE terminal and handoff

The workflow is terminal at ready-for-agent, ready-for-human, a confirmed or declined WONTFIX, an ended pause, an ended grill or an ended failure stop. Run the Memory Update at that point and not before. When the parent has logged `memory_finalized` and the state is `ready-for-agent`, ask once, by `_shared/route-advisory.md`: BUILD for an enhancement or DEBUG for a bug, with the brief as input (`--input {brief_path} --input-kind brief --source-route TRIAGE`). JUST_GO never accepts it, and a host that cannot ask records `handoff_declined` with `non_interactive`. ready-for-human, needs-info, wontfix and failure end with no offer. A declined handoff is never re-offered.

### TRIAGE phases

The only TRIAGE phase tokens are `triage` and `memory-finalize`. Every agent pass (first, resumed, post-grill, final) is a `phase:triage` task on the same workflow; `memory-finalize` is the terminal Memory Update. The pauses, the grill and the out-of-scope write are router turns, not tasks.
