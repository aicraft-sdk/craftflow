# Ship policy: craftflow

This file says how changes reach this repository and which ones may merge without the owner.
It is stage 8 of the software factory model.

**Status:** draft, auto-merge not enabled.

## Changes land in the source monorepo, not here

This repository is published from `tools/craftflow-plugin/` in aicraft-sdk/ai-craft. Every merge
there that touches that path cuts a release and fast-forwards this repository.

- Do not open or merge pull requests in this repository. Open them in ai-craft instead.
- A change merged here directly breaks the next publish until it is ported back.

## In ai-craft, every craftflow change stops for the owner

Because each merge publishes a release, a PR touching `tools/craftflow-plugin/**` always waits
for the owner's yes, even when it was asked for, stays in scope and is green. Merge it with a
merge commit, never squash, so the subtree history the publish step splits stays intact.

The owner also reviews, whatever else the PR does:

- `docs/router-policy-map.md`: only the owner signs its rows; an agent never does.
- Router baselines, fixtures and scripts listed in ai-craft's `CODEOWNERS`.
- Any ratchet baseline, ruff per-file-ignore or `hook-mode.json` change
  (see `AGENT_CRITICAL_GUARDRAILS.md`).
- Version fields and released `CHANGELOG.md` sections: the release pipeline writes them.

The rest of the rules (scope, green checks, a clean review pass, `needs-david` asks) are in
ai-craft's `docs/ai/SHIP_POLICY.md`.
