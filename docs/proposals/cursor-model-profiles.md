# Proposal: opt-in model profiles on Cursor

Status: applied 2026-12-22. Signed by Claude under David's one-time delegation ("sign it and run it", 2026-12-22). The `cursor-router` line is paid for by shortening its "Why generalPurpose always" section (net -233 bytes, ceiling 53382 holds). Still unverified live: that Cursor's Task tool accepts a `model` argument on David's plan. The fallback (retry once without `model`) covers a rejection.

## Why Cursor needs a different shape

Claude Code gets profiles from the `craftflow_model_override.py` hook (see `profiles` in the `models.json` section of the README). Cursor has no hook that rewrites a subagent's model, and custom agent names are not dispatchable (see `docs/router-rationale.md`). The router itself makes every `Task` call with `subagent_type: generalPurpose`, so the only place a model can be set is that call.

## Proposed change

1. A small script `scripts/craftflow_model_profile.py --role <role>` reads the same `models.json` files and `CRAFTFLOW_PROFILE`, picks the active profile, and prints the model for that role, or `inherit` when none is set. The profile schema gains a `cursor` slug map, because Claude aliases such as `sonnet` do not map to Cursor slugs.
2. One line in `skills/cursor-router/SKILL.md` where the Task dispatch is built: run the script for the dispatch's role and pass the printed value as `model`, omitting the field on `inherit`. If the Task tool rejects a slug, retry once without `model` and log it.
3. Default is `inherit`, so nothing changes without a config file.

## Open points before building

- Verify live on Cursor that `Task` accepts a `model` argument on the user's plan, and for which slugs.
- The cursor-router line has to be paid for under the prose budget ratchet: cut an equal number of bytes elsewhere in the same file.
- Measure on the second laptop: cost per task with `low` vs `inherit` on the same small-change prompts.
