<!-- Adapted from cc10x (MIT) @36c7b06 -->

# QA input space, behaviour surface and edge cases

## Input-space coverage — enumerate exhaustively, then reduce deliberately

The goal is to cover **as many user actions and chains of actions as possible**: every option in a dropdown, every date class, every filter, every combination that a real user could produce.

### Step 1 — enumerate the full input space (do this exhaustively)

For every interactive surface in the flow, list every option a user can actually pick:

- every dropdown / select — **every** option, not "a representative one"
- every filter, toggle, checkbox, radio
- every date field — today, past, future, boundary of range, invalid, empty
- every free-text field — its equivalence classes
- every navigation path that reaches the same screen
- every chain — the ordered sequences of actions a user strings together

**Discover, do not assume.** Options are usually data-driven; reading the component tells you a `<select>` exists, not what is in it at runtime. Drive the real UI to enumerate actual values (see *UI tier tooling* below). An enumeration built from the code alone will miss the options that only appear for certain roles, tenants, or feature flags.

Record the full enumeration in the test plan even when you will not execute all of it. **The enumeration is the coverage claim.** What you skip must be visible.

### Step 2 — reduce with a technique, not by taste

Full combinatorial coverage is not achievable and pretending otherwise produces an unbuildable plan: 5 filters × 4 options each is 1,024 combinations; add a date and a sort and you are past 10,000. Nobody runs that suite, so in practice it never gets written, and you end up with *less* coverage than an honest reduction would have given.

Reduce with a named technique, and **record which one you used and what it leaves uncovered**:

| Technique | Use for | What it costs |
| ----------- | --------- | --------------- |
| **Every-option-once** | dropdowns, radio groups | Each option exercised at least once. Misses interactions between options. |
| **Pairwise (all-pairs)** | combinations of 3+ independent controls | Every *pair* of values co-occurs in some case. Collapses 1,024 → ~25. Misses 3-way interactions, which are rare. |
| **Equivalence classes** | free text, numbers, dates | One representative per class of behavior. Misses defects inside a class. |
| **Boundary values** | anything with a range | 0, 1, max, max+1, empty, null. Where most defects actually live. |
| **Full combinatorial** | 2 controls with few values, or a genuinely safety-critical path | Complete. Only affordable when the space is tiny. |

**Default recipe:** every-option-once for single controls, pairwise across combinations, boundary values on every range, plus full combinatorial on any combination that is known to be risky (billing, permissions, anything where two settings interact by design).

**Pairwise is the highest-leverage tool here.** Most combination defects come from two settings interacting, not five. All-pairs buys the large majority of that value for a small fraction of the runs.

### Step 3 — chains, not just single actions

A user action rarely stands alone. Cover the sequences too:

- **the primary chain** — the full path a real user walks, end to end
- **back / re-entry** — leave mid-flow and return; is state preserved or correctly discarded?
- **re-application** — apply a filter, change it, clear it, apply another
- **order variation** — does filter-then-search behave like search-then-filter?
- **repetition** — the same action twice; the same submit double-clicked

Chains are where state bugs live, and they are almost never found by testing actions in isolation.

### Auth, flags and config, and declared limits are coverage dimensions, not setup details

A feature's behaviour varies along three non-UI dimensions the researcher reports as `BEHAVIOUR_SURFACE`: **auth** (roles, entitlements, tenants), **flag / config** (flags, settings, config keys), and **limit** (declared caps). Each is a dimension to vary, not a constant to set — the env plan fixes a value, the test plan covers the values.

A feature shipped behind a flag has **two live code paths in production**, and only one of them is new. Both need coverage:

| State | What it proves | Why it gets skipped |
| ------- | ---------------- | --------------------- |
| Flag ON | The feature works | Nobody skips this one |
| Flag OFF | The old path still works, or the feature is cleanly absent | Feels redundant — it is not |
| Toggled mid-session | State written under one path is readable under the other | Rarely considered at all |

**The OFF path is where the expensive incidents live.** A flag gets rolled back precisely when something is already going wrong, and that is the worst possible moment to discover the rollback does not restore a working system. If a flag is genuinely one-way, that is a finding to surface, not a row to skip.

Where **entitlements** or plan tiers exist alongside flags, they are independent gates. `flag-on + entitlement-off` must degrade correctly rather than 500 — a combination almost no plan covers, because each gate is usually tested alone.

**Limits take boundary values.** For a declared limit N, cover N-1, N and N+1; the N+1 case is where a declared-but-unenforced cap shows up, and that is a finding rather than a gap. Record every reduction in the test plan's coverage-by-behaviour-dimension table with what it leaves uncovered.

**Confirm a flag applied, do not confirm it was set.** Asserting that the config call returned 200 proves the call returned 200. Caches, restart requirements, and per-pod config all break the leap from "set" to "in effect", and they break it silently.

### Edge cases worth a default look

- boundaries: 0, 1, max, max+1
- concurrency: two of the same request at once; the same idempotency key twice
- ordering: out-of-order and duplicate messages
- time: expiry, timezone, clock skew, retry after timeout
- identity: unauthorized, wrong tenant, expired token
- data: unicode, very long strings, null vs. absent
