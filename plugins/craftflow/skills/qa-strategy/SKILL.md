---
name: qa-strategy
description: "Internal skill. Use craftflow-router for all development tasks."
allowed-tools: Read Grep Glob Bash LSP
user-invocable: false
---
<!-- Adapted from cc10x (MIT) @36c7b06 -->

# QA Strategy

The QA route's test-system design discipline. It reaches the planner through SKILL_HINTS and a plan reviewer as a file to Read by path.

**Core:** A test suite's value is not how many tests it has. It is how much you would believe a green run.

## Tier selection

Unit proves local behavior, integration proves boundary wiring, E2E proves system truth. QA owns the outer two, plus UI.

| Tier | Proves | Use when |
|---|---|---|
| `integration` | one boundary really works | route to service, service to DB, producer to consumer, cache and side effects |
| `e2e_backend` | a flow across services really works | the value is produced by services cooperating |
| `ui` | a human can actually do the thing | the deliverable is something a person operates |

Choose the cheapest tier that can still fail for the right reason. Do not push everything down: defects that survive unit coverage live between components (serialization, transaction boundaries, retry storms, partial failures) and appear only where the components are real.

## The scenario matrix

Every feature gets scenarios in three classes. A plan with only the first is a demo.

| Class | Question |
|---|---|
| `happy-path` | Does it work when everything cooperates? |
| `error-handling` | When a dependency fails, does the system fail correctly (status, message, rollback, log)? |
| `edge-case` | Empty, one, many, max, concurrent, duplicate, out-of-order, expired, unauthorized? |

For each boundary the flow crosses ask: slow, down, garbage, partial, or succeeding after the caller gave up? The best single question: when this fails halfway, what state is left behind?

## Coverage dimensions beyond the UI

The researcher reports `BEHAVIOUR_SURFACE` in three non-UI dimensions. Each is varied by the test plan, not fixed by the env plan.

- **auth**: roles, entitlements, tenants. Entitlement-off with flag-on must degrade, not 500.
- **flag / config**: a flag has two live production paths. Cover ON, OFF and toggled mid-session. Confirm the flag applied, not that it was set.
- **limit**: a declared cap N takes N-1, N and N+1. A declared but unenforced cap is a finding, not a gap.

Record every reduction in the test plan's coverage-by-behaviour-dimension table.

## Reduction techniques and what each leaves uncovered

Enumerate the full input space, then reduce with a named technique. The enumeration is the coverage claim; what is skipped must be visible.

| Technique | Use for | Leaves uncovered |
|---|---|---|
| Every-option-once | dropdowns, radio groups | interactions between options |
| Pairwise | 3+ independent controls | 3-way interactions |
| Equivalence classes | free text, numbers, dates | defects inside a class |
| Boundary values | any range (0, 1, max, max+1, empty, null) | the interior |
| Full combinatorial | tiny spaces, safety-critical paths | nothing, but rarely affordable |

Default recipe: every-option-once for single controls, pairwise across combinations, boundaries on every range, full combinatorial only where two settings interact by design (billing, permissions). Cover chains too: the primary chain, back and re-entry, re-application, order variation, repetition. Detail: `skills/qa-strategy/references/input-space.md`.

## Observation points

A scenario that asserts only the final response tests the response, not the pipeline. Name what is observable at each stage.

| Point | Asserts |
|---|---|
| UI | what a person sees |
| API | status, shape, headers |
| DB | rows written, in the right state |
| Queue | messages published, right payload |
| Logs | each stage ran and said so |

Logs are the only cheap proof that a middle stage executed. Assert level, message and structured fields, never a substring of a formatted line. State the log access method per environment in the plan.

## Topology evidence checklist

Never silently infer how to run the system, and never make the user the memory. Order is fixed: recall the record, verify fingerprints and re-probe volatile facts, ask only the deltas, present on screen and get explicit confirmation. Write the confirmed topology after confirmation, never before.

First-time reconstruction is bounded; walk in order, stop when exhausted, record the rest as a gap:

1. compose `services` and `depends_on`
2. k8s manifests, Helm charts, Tiltfile, Skaffold
3. Procfile, Makefile, package-manager scripts
4. Dockerfile `EXPOSE` and `HEALTHCHECK`
5. `*_URL`-style env reads and client constructors
6. README run sections

A deployed environment the user names, or deploy manifests reveal, is recorded as ground truth. When a contradiction concerns something the plan depends on, write the first scenario as a probe that reads the disputed value from the environment, bind it to a plan variable, and place it as a gate before anything that consumes it. Picking the likelier answer is what makes contradictions expensive. Detail: `skills/qa-strategy/references/environment.md`.

## Isolation

Ranked by strength: (1) ephemeral everything, (2) fresh data over shared services (usually the right trade), (3) namespaced in a shared environment (only when 1 and 2 are impossible). Never test against an environment someone else is using. Gate readiness on a real signal with a bounded timeout, never `sleep`. Teardown must verify itself: "ran `docker compose down`" is not evidence, "`docker ps` shows nothing from this run" is.

## Fixture lifecycle

- Deterministic by construction: fixed seeds, injected clock, controlled ids.
- Build data through the system's own front door where practical; a fixture written straight into the DB can encode a state the app cannot produce.
- Fixtures are code and get reviewed; a drifted fixture passes against a shape production never sends.
- Where a fixture lives can change what the product does to it (`test/`, `fixtures/`, `examples/`, ignore lists). Stage fixtures at a path with none of those components and prove the product consumed them.
- A stub inside the process under test can be the bug: name it as a risk, keep it narrow, patch a value not a mechanism, and prove it applied.

## Flake sources, ranked

1. time (sleeps, machine-tuned timeouts, timezone, clock skew)
2. order dependence
3. shared state (rows, caches, singletons, ports)
4. real network
5. under-gated readiness

A flaky test is a broken test. Re-run once to classify, never repeatedly to reach green; quarantine and fix.

## Coverage lens (for plan review)

Ask of any QA plan:

- Is the unreduced enumeration recorded, with the technique and what it leaves uncovered?
- Does every scenario name its observation points, including logs?
- Do error-handling scenarios exist per boundary, with partial-failure state?
- Are flag OFF, auth and limit dimensions covered or listed as gaps?
- Does the coverage table reconcile with the scenario count?
- Can every assertion fail? An assertion never seen failing is unproven; assert absence when a state is unreachable, and label fiction as fiction.
- Do teardown verification and re-runnability exist, or an `N/A` with a reason?

Tooling, fixtures in depth, flake handling and the proof discipline: `skills/qa-strategy/references/tooling-and-proof.md`.

## Anti-patterns

Asserting only the final response; `toBeTruthy()`; `sleep` as readiness; catch-and-continue in setup or teardown; skipped tests reported as passed; re-running until green; fixtures written straight into the DB; a shared live environment; editing the test to make the run pass.

## Artifact templates

Copy the skeleton and fill it in place. Never delete a section: mark it `N/A — <reason>`. The sections most often dropped (coverage reduction, known gaps, teardown verification, re-runnability) are exactly what an optimistic plan omits.

| Artifact | Template |
|---|---|
| `test-plan.md` | `{plugin_root}/templates/qa-test-plan.template.md` |
| `env-plan.md` | `{plugin_root}/templates/qa-env-plan.template.md` |
| `feature-map.md` | `{plugin_root}/templates/qa-feature-map.template.md` (router-owned, inline consolidation) |
| `topology.md` | `{plugin_root}/templates/qa-topology.template.md`, machine-local and system-keyed, rendered by `scripts/craftflow_qa_topology.py`; secret locations, never values |
