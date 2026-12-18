# Contributing to Craftflow

Thanks for your interest. This repository is a published mirror: it is produced from `tools/craftflow-plugin/` in [aicraft-sdk/ai-craft](https://github.com/aicraft-sdk/ai-craft), so pull requests opened directly here cannot be merged without breaking the release. Please open an issue first; accepted changes are made in the source repository.

## Before you change anything

- Read [`AGENT_CRITICAL_GUARDRAILS.md`](AGENT_CRITICAL_GUARDRAILS.md).
- Router prose (`skills/craftflow-router/**`, `cursor-router`, `router-protocol.md`) and the prose budgets are signed by the maintainer. Do not edit them in a drive-by change; describe the proposal in an issue.
- Write the failing test first, then the fix. Keep changes small and say which tests you ran.

## Releases

Releases are automatic and `CHANGELOG.md` is generated. Do not edit released sections.
