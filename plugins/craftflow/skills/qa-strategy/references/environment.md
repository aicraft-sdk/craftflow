<!-- Adapted from cc10x (MIT) @36c7b06 -->

# QA test environment: isolation, readiness, topology, contradictions

## Test environment

### Isolation model

Ranked by strength:

1. **Ephemeral everything** — fresh DB, fresh services per run. Strongest; slowest.
2. **Fresh data, shared services** — services stay up, schema/data reset between runs. Usually the right trade.
3. **Namespaced in a shared environment** — every run scopes itself by a unique prefix/tenant. Only when 1 and 2 are impossible; leaks are hard to detect and the failure mode is cross-run interference that looks like flake.

**Never test against an environment someone else is using.** A suite that intermittently fails because a colleague was clicking around teaches the team to ignore red.

### Readiness, not sleeping

`sleep 30` is a race condition with a comment. Gate on a real signal — health endpoint 200, port accepting, migration complete, topic created — with a bounded timeout and a loud failure.

An under-gated environment produces failures that *look like product bugs*. That is precisely how a team learns to distrust its own suite.

### Teardown

Teardown must verify itself. "Ran `docker compose down`" is not evidence; "`docker ps` shows nothing from this run" is. A suite that leaks will eventually make its own machine unable to run it.

### Determining the topology — recall, then verify, then ask only the deltas, then confirm on screen

Never silently infer how to run the system — and never make the user the memory. The order is fixed:

1. **Recall** the topology record (`results.topology`; what the last run confirmed and what the last execution corrected).
2. **Verify** fingerprints and re-probe every volatile fact.
3. **Ask only the deltas.**
4. **Present on screen and get explicit confirmation.**

Write the confirmed topology to `env-plan.md` and to the record *after* the user confirms it, not before.

**First-time reconstruction is bounded.** Walk this list in order, stop when it is exhausted, and record what is still unknown as a gap: (1) compose `services` / `depends_on`; (2) k8s manifests, Helm charts, Tiltfile, Skaffold; (3) Procfile, Makefile, package-manager scripts; (4) Dockerfile `EXPOSE` / `HEALTHCHECK`; (5) `*_URL`-style env reads and client constructors in code; (6) README run sections. A deployed environment the user names, or deploy manifests reveal, is recorded as `ground_truth` and its service graph seeds the member and service lists.

### Settle contradictions with a probe, not with a preference

When the feature map records a contradiction about something the plan depends on — which tenant a record lands under, which queue is consumed, which identity is resolved, which of two documented shapes the wire actually carries — **the environment can usually answer it, and a document cannot.**

Write the first scenario as a probe: drive the smallest real path that exposes the disputed value, read it back, bind it to a plan variable, and enumerate one branch per outcome *including* a branch where neither expected answer appears and the run stops. Then place the probe in the bring-up sequence as a **gate**, before anything that consumes what it binds.

Picking the likelier answer instead is what makes contradictions expensive. The plan does not fail at the contradiction — it fails ten scenarios later as a mount fault, an empty queue, or a broker error, and the run gets spent debugging the harness instead of the product.

### A stub inside the process under test can be the bug

Some controls can only be applied by injecting something into the process you are measuring — a clock shim, a module preload, a patched global, a stubbed transport. That is sometimes the only lever available, and it is legitimate. It is also a stub *inside* the thing under test, which means a failure it causes is indistinguishable from a product failure until someone looks.

When you must do it: name it as a risk in the plan, keep the patch as narrow as the assertion requires, and prefer patching a value over patching a mechanism. Patching `Date.now` moves thresholds. Patching the timer wheel moves the event loop into orderings the product never produces — the first is an observation aid, the second is a source of fiction.

And prove it applied. A shim that silently failed to load produces a scenario that passes for the wrong reason.
