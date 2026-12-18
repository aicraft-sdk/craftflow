<!-- Adapted from cc10x (MIT) @36c7b06 -->

# QA UI tooling, fixtures, flake sources and proving the suite can fail

## UI tier tooling

Two different tools for two different jobs. Use both, for what each is good at.

| Tool | Use it for | Do not use it for |
| ------ | ------------ | ------------------- |
| **Agentic browser** (`claude-in-chrome`) | **Discovery** — driving the real UI to enumerate what is actually there: every dropdown option, every filter value, what a role can see, what a page really renders | The deliverable. A browsing session is not an artifact; it cannot re-run next month without an agent and a live browser |
| **Playwright** | **The deliverable** — durable spec files that run headless, in CI, unattended, repeatably | Exploring an unfamiliar UI from scratch; it is slow going without knowing what is on the page |

**The pipeline is: explore agentically → enumerate → codify as Playwright specs.** Discovery feeds the input-space enumeration above; the specs are what `qa-execute` runs as a standalone regression suite forever after.

**Selector durability matters more than it seems.** Specs pinned to CSS classes or DOM position break on the next refactor and get deleted rather than fixed. Prefer roles, labels, and test ids — what a user perceives, not how it is currently marked up.

## Fixtures and determinism

- **Deterministic by construction:** fixed seeds, injected clock, controlled id generation. If a test can pass or fail depending on the wall clock, it will eventually do both.
- **Build data through the system's own front door** where practical — a fixture written directly into the DB can encode a state the application can never actually produce, and then you are testing fiction.
- **Fixtures are code.** They get reviewed. A fixture that drifts from the real schema produces tests that pass against a shape production never sends — the schema-incomplete-mock failure `integration-verifier` already watches for.
- **Where a fixture LIVES can change what the product does to it.** Many systems exclude paths by convention — anything under `test/`, `fixtures/`, `samples/`, `examples/`, `node_modules/`, a `.dockerignore` entry, a gitignore-derived skip list. A fixture scanned, indexed, or uploaded from such a path is silently skipped, and the scenario under-reports with no error and no log line. Stage fixtures at a path with none of those components, and prove the product actually consumed the fixture rather than inferring it from a green result.

## Flake sources, ranked

1. **Time** — sleeps, timeouts tuned to one machine, timezone, clock skew
2. **Order dependence** — a test that only passes after another test ran
3. **Shared state** — leftover rows, caches, singletons, ports
4. **Real network** — an external call in a test is a scheduled outage
5. **Under-gated readiness** — asserting before the system is up

**A flaky test is a broken test.** Re-run once to classify it, never repeatedly to reach green. Quarantine and fix; a suite people re-run until it passes is a suite that proves nothing.

## Proving the suite can fail

Before believing any harness: break the thing under test on purpose and confirm the test goes red. At minimum once per tier.

An assertion that has never been observed failing is unproven, and unproven assertions are how a suite drifts into decoration. This is the single highest-value check in the whole discipline, and it takes minutes.

**The inverse failure — asserting a state the code cannot produce.** Sometimes a scenario is unfalsifiable in the other direction: the state it checks for is unreachable, so the assertion can never fire at all. A status value the code never writes, an error branch with no caller, a field only a mock ever populates.

When you find one, assert the **absence** instead — "no row is written" is a real, checkable property, and it is usually the behaviour that actually matters. Reaching the unreachable state by writing a fixture past the application's own validators is testing fiction: it may still earn a place (the UI's handling of a shape it might one day receive is worth knowing), but label it as fiction in the plan so nobody reads its PASS as evidence about the product.

The tell is a scenario whose setup has to bypass the system's front door to exist.

## Building an end-to-end suite from nothing

Use when a project has no suite for its main journeys. The list of journeys is the step that matters; everything else
builds on it, and the code can't tell you what the business cares about.

1. **List the critical journeys** from the code (routes, forms, jobs), then ask the user to check the list. Pick by
   "what would you want to be woken up for": sign up, log in, pay usually; changing an avatar usually not. Then add
   how each fails: payment declined, item out of stock. Wait for the user's edits before building.
2. **Check the expected behavior** of each journey with the user. A test that locks in a bug is worse than none.
3. **Pick the framework** the project already uses; otherwise Playwright for the web.
4. **Make the most complex journey pass first** (checkout, not login) with seeded data and one command, so login,
   seeding and third-party stubs are solved once. Read that test closely; it is the pattern for the rest.
5. **Add the other journeys one by one**, each written and made to pass before the next. Find controls the way a user
   does (by label or role), wait for a visible result instead of sleeping, give each test its own user and data, and
   keep it hermetic (app, database and mocks all local).
6. **Prove each can fail**: break the feature on purpose and see the test go red. Then assert at two points so a
   hardcoded response can't pass (the total on the confirmation page and the order in the history).
7. **Wire it in**: put the one test command in CLAUDE.md or the README, list the folder in `.craftflow/test-guard.json`
   `contract`, enable `stop-verify` (`craftflow_stop_verify.py --enable`) with the few most important flows, and leave
   the full run to CI.

When one of these tests fails later, the contract is "don't change the test, make it pass": ask whether the test or the
app is wrong before editing either, and ask the user before changing an e2e test.

## Anti-patterns

| Anti-pattern | Why it is wrong |
| -------------- | ----------------- |
| Asserting only the final response | Proves the edge, not the pipeline |
| `expect(x).toBeTruthy()` | Passes for almost everything |
| `sleep` as readiness | Race condition with a comment |
| Catch-and-continue in setup/teardown | Turns a broken environment into a green run |
| Skipped tests reporting as passed | A lie with good manners |
| Re-running until green | Converts a real defect into a statistic |
| Fixtures written straight into the DB | Can encode states the app cannot produce |
| Testing against a shared live environment | Interference reads as flake; team learns to ignore red |
| Editing the test to make the run pass | Destroys the only thing QA produces |
