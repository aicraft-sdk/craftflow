# Testing Patterns

## Table of Contents
- [Arrange-Act-Assert](#arrange-act-assert)
- [Test Naming](#test-naming)
- [Near-Miss Negative Tests](#near-miss-negative-tests)
- [Behavior Over Internals](#behavior-over-internals)
- [Test Smells](#test-smells)
- [Pre-Run Sanity Check](#pre-run-sanity-check)

## Arrange-Act-Assert

Keep tests readable:

```typescript
it('rejects an empty email', async () => {
  // Arrange
  const input = { email: '' };

  // Act
  const result = await submitForm(input);

  // Assert
  expect(result.error).toBe('Email required');
});
```

If the test mixes many concerns, split it.

## Test Naming

Prefer names that describe user-observable behavior:
- `creates a task with pending status`
- `returns 401 without authentication`
- `shows validation error for empty title`

Avoid:
- `works`
- `test1`
- names that describe implementation details instead of behavior

## Near-Miss Negative Tests

Add rejection tests for values that are almost valid:
- boundary minus one
- wrong type with plausible shape
- missing required field
- expired or stale state

These catch the bugs happy-path tests miss.

## Behavior Over Internals

Ask: "What does the caller or user observe?"

Prefer:
- return values
- rendered output
- API status and payload
- visible side effects

Avoid asserting on:
- private fields
- internal state containers
- implementation-only helper details

## Test Smells

Common smells:
- giant setup blocks
- dependent tests
- mock-heavy tests that do not execute real logic
- assertions on implementation internals
- no assertions at all
- names that lie about behavior

If a test is hard to understand, it is not helping TDD.

## Pre-Run Sanity Check

Before running the suite:
- no test depends on execution order
- no test uses arbitrary sleeps where condition-based waits belong
- no test mocks the module it is supposed to verify
- assertions target behavior, not structure

If any check fails, fix the test before trusting the result.

## Property-based tests

A property says what must always be true; a generator (`fast-check`, `Hypothesis`, `jqwik`, `proptest`, Go's `rapid`
or `testing/quick`) tries many inputs and shrinks a failure to the smallest case. The agent can't fit its code to
inputs it never sees, which is the point. Use the project's existing library; add one only when the keep bar's
"large input space" row applies and the user agrees to the dependency.

## Pick the property, in this order

| Pattern | Says | Example |
|---|---|---|
| Round trip | save then load gives the same thing | `parse(format(x)) == x` |
| Boundary | a value never leaves its range | a total is never below zero; stock is never negative |
| Idempotence | doing it twice equals once | processing a webhook twice leaves the same state |
| Consistency | a fast version equals a slow, known-correct one | the cached lookup equals the plain query |

Good areas: pricing, permissions, parsing, dates, anything stored then read back.

## Rules

- One property is rarely enough. A total that always returns 0 never goes below 0. Pair every boundary property with a
  second that pins the value: with no coupon the total is the sum of price times quantity.
- Choose the properties from the rule, not from the code. An agent may propose them; the plan or the user confirms
  that each is true for this application. Record the source in the `TEST_GATE` row.
- Keep generators small and bounded (sizes, number ranges, a fixed seed in CI). A property that is slow or flaky
  gets run less, which defeats it.
- When it fails, keep the shrunk case as a plain example test next to the property ("no items, 1 cent coupon"), then
  fix the code. Never narrow the generator to hide the failing case.
- Bite check it: mutate the code once (`craftflow_bite_check.py`) and confirm the property fails.
