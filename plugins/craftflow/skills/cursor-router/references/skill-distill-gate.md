# 5a. Skill-Distill Gate (Sequential BUILD-Tail Step)

(moved verbatim from SKILL.md; the section number is kept so `§ 5a` references resolve here)

This section wires the post-implementation skill-distillation feature's `skill-distill`
phase into Cursor's task-dispatch model, replacing the "deferred to v2" status this file
previously carried. It mirrors Claude Code's `references/build-graph-standard.md` "#### Skill-
Distill Gate" and the shared doc's
(`{CF}/skills/_shared/skill-distill-approval.md`) §
"Skill-Distill Approval Flow" in intent, using this file's own established mechanisms
instead of `TaskCreate`/`AskUserQuestion`
(neither exists in Cursor): a real `Task` dispatch (§ 5's dispatch loop) for the
gate-check body, and a router-own-turn plain-text question/answer exchange for the
approval decision — a dispatched `generalPurpose` subagent has no channel back to the
real user, the same reasoning § 4b gives for why brainstorming runs inline instead of
dispatched.

Learn-distill and doc-syncer remain deferred to v2 in this file (§ 5's Simplified
Execution Model). This gate does not depend on either and does not wire them.

### When this runs

After the BUILD (or DEBUG) chain's final phase — `integration-verifier` — completes and
passes § 6 Post-Agent Validation, and BEFORE § 8 Memory Finalization. If a worktree was
created (§ 4a), complete § 4a Step 5 (merge + cleanup) first; this gate still runs before
Memory Finalization, after any worktree merge.

**Session Settings opt-out:** Before Step 1, read `activeContext.md ## Session
Settings`. If `SKILL_DISTILL: skip` is present (this setting is shared with Claude Code
via the common `.craftflow/state/` memory tier), skip this entire gate — do not run the
ledger query, do not dispatch `skill-author` — and proceed directly to § 8 Memory
Finalization.

### Step 1 — Gate check (router's own turn, no dispatch)

Run via the Shell tool:
```bash
python3 {CF}/scripts/craftflow_skill_ledger.py \
  --query --ledger .craftflow/state/project/skill-candidates.json
```
Parse the returned `candidates` array. A candidate is gate-eligible when BOTH:
- `distinct_workflows >= 2`
- `status == "candidate"` (not `"proposed"`, `"promoted"`, or `"rejected"`)

- **Zero eligible candidates** → skip this entire gate. Proceed directly to § 8 Memory
  Finalization. Do not dispatch `skill-author`; do not touch `cursor-wf.json`'s
  `pending_skill_approval` field.
- **One or more eligible** → pick the one with the highest `distinct_workflows` (ties
  broken by earliest `first_seen`) and continue to Step 2.

### Step 2 — Dispatch `skill-author` via a real `Task` call

Build the § 5 dispatch prompt exactly per the standard template, with:
- `{agent-name}` = `skill-author`
- Agent file: `{CF}/agents/skill-author.md` (see this
  file's own Agent File Paths table)
- Task Phase: `skill-distill`
- `## Requirements`: `Candidate id: {candidate_id}. Read this candidate from the ledger
  at .craftflow/state/project/skill-candidates.json, apply the anti-slop rubric, and
  stage a proposal or emit STATUS: SKIPPED per your own agent contract.`

Invoke `Task` ONCE (`subagent_type: generalPurpose`, foreground/blocking) — the same
single-agent invocation shape § 5's execution loop uses for any non-parallel phase. Wait
for its result and validate the returned Router Contract per § 6's contract-extraction
rules (a missing or malformed contract is a BLOCKED case, same as any other phase).

### Step 3 — Handle the result

- `STATUS: SKIPPED` (requires non-empty `SKIP_REASON`) → passing state. Advance directly
  to § 8 Memory Finalization. No question is asked.
- `STATUS: FAIL`, or the `Task` call itself fails/times out (§ 6's "tool-call-level
  failure" case) → do NOT block the workflow tail. A failed proposal attempt is not a
  code defect — `skill-author` output is a proposal-authoring/availability signal, not a
  correctness signal for the current BUILD/DEBUG phase. Note the failure in this
  workflow's memory notes, leave the candidate's ledger status untouched (it will be
  retried the next time this gate fires on a future workflow), and proceed directly to
  § 8 Memory Finalization.
- `STATUS: COMPLETE` (requires non-empty `PROPOSAL_PATH` and `CANDIDATE_ID`) → `Read()`
  `{CF}/skills/_shared/skill-distill-approval.md` now
  (the four options, the exact promote/reject invocations, the re-ask rule), then continue
  to Step 4. This is the only outcome that pauses the workflow for a human answer.

### Step 4 — Synchronous confirmation-based approval (router's own turn)

Cursor has no `AskUserQuestion` tool. This step runs in the router's OWN main-session
turn — never inside a dispatched `Task` subagent, which has no channel back to the real
user (see § 4b's identical reasoning for why brainstorming is not dispatched).

1. Read `PROPOSAL.md` from the staged proposal directory
   (`.craftflow/state/project/skill-proposals/{candidate_id}/PROPOSAL.md`) to build the
   evidence-trail summary.
2. Before asking, persist the pending state to `cursor-wf.json` — the same file this
   file already uses to self-track in-progress phase state ad hoc (see § 6 "When a phase
   fails", which writes `pending_gate` into `cursor-wf.json` the same way):
   ```json
   "pending_skill_approval": {
     "candidate_id": "{candidate_id}",
     "proposal_path": ".craftflow/state/project/skill-proposals/{candidate_id}/"
   }
   ```
   This is what lets a resumed/interrupted session pick the flow back up correctly — see
   "Resume behavior" below.
3. In your OWN response text (not a `Task` dispatch), present the evidence-trail summary
   and ask the user to choose exactly one of these four options, worded plainly since
   there is no structured-choice tool:
   ```
   Skill-Distill proposal ready for candidate {candidate_id}:
   {evidence-trail summary from PROPOSAL.md}

   Choose one:
   1) Approve — promote this skill now
   2) Approve + register in SKILL_HINTS — promote AND add to patterns.md ## Project SKILL_HINTS
   3) Reject — discard this proposal permanently (revivable only if recurrence doubles)
   4) Defer — leave it staged, ask again next time this gate fires
   ```
   End your turn here and wait for the user's next message as the answer — the Cursor
   substitute for `AskUserQuestion`: a plain synchronous question in chat, with the reply
   arriving as the next user turn.
4. **Non-matching reply:** if the user's next message does not clearly match one of the
   four options (exact label, number, or unambiguous restatement), re-ask the same
   question verbatim. Never guess, never silently fall through to a default — same rule
   Claude Code's `AskUserQuestion` gate uses.
5. On a clear answer, take the matching action and then clear `pending_skill_approval`
   back to `null` in `cursor-wf.json`:
   - **Approve** → run:
     ```bash
     python3 {CF}/scripts/craftflow_skill_promote.py \
       --approve {candidate_id} --project-root "$(git rev-parse --show-toplevel)" \
       --ledger .craftflow/state/project/skill-candidates.json \
       --proposals-dir .craftflow/state/project/skill-proposals
     ```
     Exit 0 → the skill now exists at `.claude/skills/{name}/SKILL.md` (synced to
     `.cursor/skills/{name}`); the ledger entry is marked `promoted`. Non-zero exit → do
     NOT clear `pending_skill_approval`; surface the script's stderr to the user and
     stop.
   - **Approve + register in SKILL_HINTS** → run the identical promote command above,
     PLUS add the new skill's id to `.craftflow/state/project/patterns.md ## Project
     SKILL_HINTS` as part of § 8 Memory Finalization's normal persistence step (never a
     direct ad hoc edit outside that flow).
   - **Reject** → do NOT run the promote script. Run:
     ```bash
     python3 {CF}/scripts/craftflow_skill_ledger.py \
       --reject {candidate_id} --reason "{user-stated or inferred reason}" \
       --ledger .craftflow/state/project/skill-candidates.json
     ```
   - **Defer** → no script action. Leave the candidate's ledger `status` unchanged
     (`proposed`/`candidate`); it remains gate-eligible and resurfaces next time this
     gate fires.
6. Proceed to § 8 Memory Finalization only after the approval decision is resolved.
   Approve, Approve+SKILL_HINTS, Reject, and Defer all resolve it — Defer resolves it by
   explicitly choosing to leave the candidate as-is; it does not mean "skip the
   decision."

### Fail-closed default (JUST_GO-equivalent)

This file's JUST_GO-equivalent is `AUTO_PROCEED: true` in `activeContext.md ## Session
Settings` (§ 2 Memory Load's JUST_GO rule). Same fail-closed default as Claude Code's
`AskUserQuestion` gate:
- **Never** auto-select **Approve** or **Approve + register in SKILL_HINTS** under
  `AUTO_PROCEED: true` — both require an explicit human answer regardless of this
  setting.
- Auto-select **Reject** only when a router-derivable reason exists (the candidate
  signature duplicates an already-`promoted`/`rejected` ledger entry, or another
  objective, router-checkable rubric condition). Log the derived reason in
  `activeContext.md ## Decisions`.
- Otherwise, the fail-closed default is **Defer** — never silently Approve. Log the
  auto-Defer in `activeContext.md ## Decisions`.

### Resume behavior

If `cursor-wf.json` has a non-null `pending_skill_approval` when a session resumes (§ 3
Workflow Preparation's resume check), re-surface the exact same evidence-trail question
from Step 4.3 before continuing any further workflow progress. Do not silently drop the
pending approval and do not silently re-dispatch `skill-author` again for the same
`candidate_id` while an approval decision is still pending.
