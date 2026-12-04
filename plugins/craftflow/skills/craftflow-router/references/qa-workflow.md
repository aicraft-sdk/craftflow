### QA start

Read `_shared/route-qa.md` first; this file is only the Claude Code task graph. Mint the workflow with the `references/workflow-start.md` "Parent workflow creation" helper, passing `--workflow-type QA --phase qa` (the parent task's `phase:` is `qa`). QA needs a session id: without one the mint exits 2 and nothing is written. A pre-minted handoff child never takes this path.

Then create the state folder:

```text
Bash(command="mkdir -p .craftflow/qa/{workflow_uuid}")
```

Resolve `qa_scope` (`_shared/route-qa.md` `### QA scope`) and record it under `qa.qa_scope`.

### QA task graph

Standard variant, in order. Each stage file is read when its stage starts, and `phase_cursor` is set before each dispatch.

1. `references/qa-research.md`: capability discovery, repo set, sources, quarantine, then the `qa-research` fan-out and its consolidation.
2. `references/qa-preflight-and-grants.md` `### QA grants negotiation`: the batched grant question, once, before any dispatch that carries a `## Grants` block.
3. `references/qa-plan.md`: topology gate, then the `qa-plan` dispatch.
4. `references/qa-plan-review.md`: `qa-plan-review`, and `qa-re-plan` with `qa-plan-review-2` only on findings; at most 2 passes.
5. `references/qa-plan.md` `### QA test-plan approval`: the `qa_test_plan_approval` gate.
6. `references/qa-preflight-and-grants.md` `### QA preflight`: `qa-preflight`, then its setup record.
7. `references/qa-build-and-review.md`: `qa-build`, then `qa-review` and `qa-hunt`; `re-qa-build` rounds under the rebuild cap.
8. `references/qa-execute.md`: `qa-execute`, verdicts, topology write, then the Memory Update.
9. `references/qa-bug-handoff.md`: candidates persisted before the Memory Update, the DEBUG offer after `memory_finalized`, and the re-run after a verified fix.

### QA probe graph

The probe variant runs `qa-research`, `qa-plan`, the approval gate, `qa-preflight`, `qa-build` and `qa-execute`. It creates no plan-review, review or hunt task, so `qa-preflight` and `qa-execute` block on the previous task of this list and the approval follows `qa-plan` directly.

### QA task-tool fallback

Completion is router-owned. When `capabilities.task_tools_available` is false follow `references/task-tool-fallback.md`: keep the same order, hold each task's state in the workflow artifact, and mark a task completed only from its validated Router Contract.
