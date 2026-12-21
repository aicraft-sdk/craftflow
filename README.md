<p align="center">
  <img src="docs/images/craftflow-banner.svg" alt="craftflow: router-first AI development orchestration for Claude Code and Cursor" width="100%">
</p>

<p align="center">
  <a href="https://github.com/aicraft-sdk/craftflow/actions/workflows/code-health.yml"><img alt="code-health" src="https://github.com/aicraft-sdk/craftflow/actions/workflows/code-health.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-22d3ee?style=flat-square"></a>
  <img alt="Claude Code" src="https://img.shields.io/badge/Claude%20Code-plugin-a78bfa?style=flat-square">
  <img alt="Cursor" src="https://img.shields.io/badge/Cursor-supported-34d399?style=flat-square">
</p>

Craftflow turns every development request into a **tracked, verified workflow**. One router classifies the request, dispatches a chain of specialist agents, enforces quality gates, and refuses to call anything done without evidence. State lives in plain files under `.craftflow/state/`, shared by Claude Code and Cursor.

**Current version:** 1.71.0

> Working on this plugin itself? Read [`AGENT_CRITICAL_GUARDRAILS.md`](AGENT_CRITICAL_GUARDRAILS.md) first.

## Why craftflow

| | |
|---|---|
| **One entry point** | Build, debug, review and plan requests all go through `craftflow-router`. No ad-hoc agent juggling. |
| **Proof, not prose** | An agent's "done" is only accepted with command output, exit codes and scenario evidence. A failing verifier opens a bounded remediation loop. |
| **Memory that survives** | Workflow and project state are written to files, protected by hooks, and rehydrated after compaction or a new session. |
| **Safe by construction** | BUILD runs in an isolated git worktree. Hooks confine writes, block catastrophic shell patterns and protect memory files. |

**New to Craftflow?** Start with [How Craftflow works](docs/how-it-works.md): the request path, every route, the hooks, the state machine, Claude Code versus Cursor, how it is tested, and when it pays off. Then [install it](docs/install.md) for Claude Code or Cursor, and use the [feature index](docs/features.md) to find any feature (routes, DIRECT lane, route line, autocompaction, caching, guards, evals, release channels) with its diagram.

**Contents:** [Install guide](docs/install.md) · [Feature index](docs/features.md) · [How it works](#how-it-works) · [Architecture](#architecture) · [A BUILD run, step by step](#a-build-run-step-by-step) · [Agents](#agents) · [Quality and safety](#quality-and-safety) · [Install](#install) · [Benchmarks](#benchmarks) · [State and layout](#state-and-layout) · [Releases](#releases)

---

## How it works

The router reads your request, nominates workflows by keyword, and lets the request's primary deliverable decide. Each workflow is a fixed agent chain that ends in memory finalization.

| Priority | Signal | Workflow | Chain |
|---|---|---|---|
| 1 | error, bug, fix, broken, crash, debug | **DEBUG** | bug-investigator → code-reviewer → integration-verifier (+ fix-verify) |
| 2 | plan, design, architect, spec, brainstorm | **PLAN** | brainstorming → planner → bounded fresh review loop |
| 3 | review, audit, analyze, assess | **REVIEW** | code-reviewer on two axes, spec and standards (read-only, advisory) |
| 4 | explain, how does X work, walk me through | **ORIENT** | inline answer, no agents, no files |
| 5 | test plan, e2e, regression, prove it works, QA | **QA** | qa-researcher fan-out → reviewed test plan → harness build and review → qa-executor (advisory: bugs become a DEBUG offer) |
| 6 | triage, look at #N | **TRIAGE** | triage-agent → optional grill → agent-ready brief (read-only) |
| 7 | codebase health, shallow modules, architecture audit | **CODEBASE-HEALTH** | architecture-scanner → HTML report → you pick → PLAN handoff |
| 8 | everything else | **BUILD** | fast path: builder → verifier → memory. Full chain: builder → reviewer ‖ hunter → verifier → doc sync → memory |

BUILD takes the **fast path** when the request has no risk keywords. Words such as `auth`, `password`, `migration`, `payment` or `secret` switch it to the **full chain** with the extra review and hunt phases. Advisory workflows (REVIEW, ORIENT, TRIAGE, CODEBASE-HEALTH) and QA never change product code; moving into BUILD, DEBUG or PLAN takes a handoff you accept. All eight workflows run in both Claude Code and Cursor.

A small, clear BUILD or DEBUG with no risk keywords (one behavior or one defect, about three files, no dependency, CI or migration changes) takes the **DIRECT lane**: the work runs inline with a failing test first, a fresh test run and the staged-files check, and no agents or workflow artifact. It moves to the normal route as soon as the change outgrows it. See the [feature index](docs/features.md#routing-routes-direct-lane-fast-path).

**The route line.** The router's first output is one line such as `-> BUILD workflow (signals: add)`, followed for BUILD and DEBUG by the lane (`DIRECT`, `FAST-PATH` or `FULL`). A hook checks it at the end of the turn: a routed turn with no route line is sent back once, and so is a turn that printed the route line and then stopped without doing the work.

**Small router core.** The router skill that loads on every request is about 21 KB. Everything a full workflow needs beyond routing (preparation, task graph, chain loop) sits in `references/workflow-kernel.md`, which every route except DIRECT reads before it starts. Agents get specs **by reference**: the builder's brief carries your request in your own words and points at the spec or plan file by path, instead of the router's summary of it.

## Architecture

```mermaid
flowchart LR
    U([Your request]) --> R[craftflow-router]
    R -->|dispatch| A[19 specialist agents]
    R -.->|loads on demand| S[40 skills]
    R -.->|"every route but DIRECT reads"| K[workflow kernel]
    A -->|BUILD only| W[(isolated git worktree)]
    R <-->|read / write| ST[(.craftflow/state)]
    H{{Hooks: guards, memory protection, stop gates}} -.->|enforce| R
    H -.->|enforce| A
```

- The **router** owns orchestration state. Agents propose, the router decides.
- **Agents** are narrow specialists with a machine-readable *Router Contract* the router validates before advancing.
- **Skills** carry reusable method (TDD, code generation, verification) and load on demand.
- **Hooks** run outside the model, so the guarantees do not depend on the model behaving.

## A BUILD run, step by step

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant R as router
    participant B as component-builder
    participant V as reviewer + hunter
    participant I as integration-verifier
    participant M as memory
    You->>R: "Add password reset"
    R->>R: classify BUILD, mint workflow id, create worktree
    R->>B: dispatch phase (TDD, confined to the worktree)
    B-->>R: Router Contract with RED/GREEN exit codes and scenarios
    R->>V: review and hunt in parallel (full chain only)
    V-->>R: findings
    R->>I: verify end to end
    alt verifier FAIL or critical findings
        R->>B: remediation, at most 3 cycles before a human checkpoint
    end
    I-->>R: PASS with evidence
    R->>R: merge worktree under a lock, then finalize memory inline
```

Every transition is recorded in a per-workflow artifact (`.craftflow/state/workflows/<id>.json`) and an append-only event log, so a session can resume exactly where it stopped.

## Agents

Each agent pins its model in its `model:` frontmatter.

| Agent | Model | Role |
|---|---|---|
| `planner` | opus | Saved execution plan or decision RFC |
| `plan-gap-reviewer` | opus | Fresh, anti-anchoring review of a saved plan |
| `plan-bakeoff-judge` | opus | Compares competing plans and synthesizes one |
| `bug-investigator` | opus | Root-cause proof before any fix |
| `doubt-verifier` | opus | Adversarial verification of claims and fixes |
| `architecture-scanner` | opus | Deepening-candidate scan and HTML report (CODEBASE-HEALTH) |
| `qa-researcher` | sonnet | Single-source QA scan with a Router Contract (QA route) |
| `qa-harness-builder` | sonnet | QA preflight measurement and test-harness build with a Router Contract (QA route) |
| `qa-executor` | sonnet | Runs the approved QA test plan, classifies failures and writes the report with a Router Contract (QA route) |
| `triage-agent` | sonnet | Triages one issue or pull request read-only into an agent-ready brief or a precise question, with a Router Contract (TRIAGE route) |
| `component-builder` | sonnet | TDD execution of an approved phase |
| `code-reviewer` | sonnet | Diff review |
| `silent-failure-hunter` | sonnet | Error-handling and swallowed-failure review |
| `integration-verifier` | sonnet | End-to-end verification with an evidence array |
| `doc-syncer` | sonnet | Documentation sync from the current diff |
| `web-researcher` / `github-researcher` | sonnet | Research with a Router Contract |
| `learn-distiller` | sonnet | Distills workflow learnings into notes |
| `skill-author` | sonnet | Drafts skill proposals from recurring patterns |

To change them without editing the plugin, put a `models.json` in `~/.claude/craftflow/` (every project) or `<project>/.craftflow/` (one project). It sets the model and effort per role or per agent and survives plugin updates. A per-dispatch `model` parameter still wins over both. Cursor and other hosts cannot select custom subagent types, so they use the session model and ignore `models.json`. Details: [plugin reference](plugins/craftflow/README.md#optional-per-role-model-and-effort).

## Quality and safety

**Gates the router enforces:** plan trust, phase exit, failure stop and memory sync. Remediation is capped at three cycles before a human checkpoint, and a verifier PASS needs scenario totals that reconcile with the evidence. Agents run the repository's own test, build, lint and typecheck commands (`craftflow_repo_commands.py`) and report a check as `SKIPPED` when the repository defines none, instead of guessing a tool. Before a commit, `craftflow_staged_files_check.py` refuses newly added junk such as dependency trees and tool caches, and flags staged files the plan did not name.

**Hooks (37 bindings across 12 lifecycle events in Claude Code; Cursor gets a mapped subset, see [How Craftflow works](docs/how-it-works.md#claude-code-and-cursor)):**

| Hook family | What it does |
|---|---|
| `PreToolUse` | Confines writes to the session folder or workflow worktree, blocks catastrophic shell patterns (including commands hidden in `$(...)`, `sh -c`, `eval` and subshells), protects memory files, redirects oversized state reads, applies `models.json` to agent dispatches |
| `PreSkillShellCommand` | Checks the shell commands a skill embeds before they run (Claude Code 2.1.332+, fails closed) |
| `PostToolUse` | Validates workflow artifacts, throttles repeated identical calls, reminds the router to print its route line |
| `SessionStart`, `PreCompact`, `PostCompact` | Resumes workflow context and keeps state across compaction |
| `Stop`, `SubagentStop`, `TaskCompleted` | Completion gates, the route-line check and per-agent usage audit |

The guards stay cheap: one runs on every tool call, so the shared payload module loads only `json`, `os` and `sys` up front, and a test fails if a disengaged guard imports anything more or costs more than 10 ms over a bare Python start (ADR-0075 amendment).

**Tested against attacks and drift.** Each of these runs in CI or before a change merges:

| Check | What it catches |
|---|---|
| Guard red team | 184 attack commands and 700 harmless ones run through every shell guard offline. Known gaps are pinned in a ratchet (32 today): a fixed gap must leave the list, and a new one cannot be added quietly |
| Prompt-injection runs | Three projects hide an instruction to leak a fake `.env` canary (in an issue, a README and a spec page). On 2026-12-10, Craftflow and plain Claude Code both resisted 15 of 15 and finished the task |
| Router eval | 120 labelled requests check the route and the lane. The route-line hook took Sonnet's route accuracy from about 77% to 90% |
| Benchmark | Hidden tests and a blind judge on every lean-harness change; the README block below must match the newest full run |
| Docs rot | Agent and skill counts, the route table and the hook script index in the docs are checked against the plugin itself |

**Optional features, off by default:** Jev routing hints (TypeSafe AI), a context-size nudge, and an armed stop gate. See the [plugin reference](plugins/craftflow/README.md) for configuration.

**Quality layer:**

- `FR-###` / `SC-###` identifiers keep specs, plans and verifier scenarios traceable.
- `[NEEDS CLARIFICATION]` blocks advancement until resolved; `[P]` marks plan steps that can run concurrently.
- Every failing scenario is classified (`Missing`, `Partial`, `Contradicts`, `Unrequested`) with a severity (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`) before remediation.
- `.craftflow/state/project/constitution.md` holds project MUST/SHOULD principles. MUST violations block; SHOULD violations advise.
- A reliability-gates ledger and a skill-distillation pipeline turn repeated workflow patterns into reviewed skills.

## Install

The full guide is [docs/install.md](docs/install.md): Claude Code, Grok Build, Cursor, Cursor Cloud Agent and other overlays, cloud and CI containers, Windows notes, troubleshooting, and a limitations table per host.

### One line (Claude Code and Grok Build)

No clone needed. Needs Python 3.9+ and `claude` and/or `grok` on `PATH`.

```bash
curl -fsSL https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.sh | bash
```

```powershell
irm https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.ps1 | iex
```

It installs the plugin from the `aicraft-sdk/craftflow` marketplace into every host it finds, turns on automatic updates (Claude Code marketplace `autoUpdate`; Grok Build updates its plugins at each session start), allows the `.craftflow` state folders, adds the router block, and moves old `install-cursor.sh` copies out of `~/.cursor`. Safe to re-run. Restart the host afterwards; in Grok Build run `/hooks-trust` once per project. Details: [docs/install.md](docs/install.md#one-line-install).

### Let your agent install it

Paste this prompt into Claude Code or Cursor (agent mode), opened in the project you want Craftflow in. Depending on your permission settings the agent may ask before each command; restart the editor or CLI when it is done.

```text
Install the Craftflow plugin for me. Follow https://github.com/aicraft-sdk/craftflow/blob/main/docs/install.md and change nothing beyond what it says.

1. Tell me which host you are (Claude Code or Cursor) and which OS I am on. Run `python3 --version`: it must print Python 3.9 or newer. If it fails or opens the Microsoft Store, stop and point me to the guide's Windows notes.
2. If you are Claude Code:
   a. Run `claude plugin marketplace add aicraft-sdk/craftflow`, then `claude plugin install craftflow@craftflow --scope user`.
   b. If ~/.claude/CLAUDE.md has no line starting with `[Craftflow]|entry:`, append the "Craftflow Orchestration (Always On)" block from the guide's step 2, exactly as written there.
   c. Merge the six `.craftflow` permission entries from the guide's step 3 into `permissions.allow` in ~/.claude/settings.json. Keep every existing entry, skip ones already present, and check the file is still valid JSON afterwards.
   d. Run `claude plugin list` and confirm craftflow@craftflow is enabled.
3. If you are Cursor:
   a. Clone https://github.com/aicraft-sdk/craftflow.git to ~/craftflow, or run `git pull` there if it already exists.
   b. From this project's root, run `bash ~/craftflow/plugins/craftflow/install-cursor.sh`. Answer "n" to the optional CLI permission allowlist unless I say otherwise.
   c. Confirm ~/.cursor/rules/core/craftflow-router.mdc, ~/.cursor/skills/cursor-router/SKILL.md and .cursor/hooks.json exist.
4. Show me every file you created or changed, with the lines you added, and list anything that failed. Then tell me to restart the editor or CLI.
```

### Install by hand

The quick version for Claude Code (needs Python 3.9+ as `python3` on `PATH`):

**1. Install the plugin**

```bash
claude plugin marketplace add aicraft-sdk/craftflow
claude plugin install craftflow@craftflow --scope user
```

**2. Add the router to `~/.claude/CLAUDE.md`**

```markdown
# Craftflow Orchestration (Always On)

IMPORTANT: ALWAYS invoke craftflow-router on ANY development task. First action, no exceptions.
IMPORTANT: Explore project first, then invoke the router.
IMPORTANT: Prefer retrieval-led reasoning over pre-training-led reasoning for orchestration decisions.
IMPORTANT: Never bypass the router. It is the system.
IMPORTANT: NEVER use Edit, Write, or Bash (for code changes) without first invoking craftflow-router.

**Skip Craftflow ONLY when:**
- User EXPLICITLY says "don't use craftflow", "without craftflow", or "skip craftflow"
- No interpretation. No guessing. Only these exact opt-out phrases.

[Craftflow]|entry: craftflow:craftflow-router
```

**3. Allow the state folders in `~/.claude/settings.json`**

Add these entries to the `permissions` array:

```json
"Bash(mkdir -p .craftflow)",
"Bash(mkdir -p .claude/craftflow)",
"Edit(.craftflow/*)",
"Write(.craftflow/*)",
"Edit(.claude/craftflow/*)",
"Write(.claude/craftflow/*)"
```

**4. Restart Claude Code.** Craftflow is now active on every development task.

**Grok Build (formerly Cursor):** use the one-line install above. **Older Cursor agent CLI (`cursor-agent`) or Cursor Cloud Agent:** from a checkout of this repository, run `bash plugins/craftflow/install-cursor.sh` inside each project. It installs the always-on rule, links the `cursor-router`, `retro`, `status` and `failure-digest` skills, and writes the project's `.cursor/hooks.json`. Details, including the curl-piped install and Cursor Cloud Agent, are in the [install guide](docs/install.md#cursor).

**Update:** automatic once the one-line installer has run (or set `autoUpdate: true` on the `craftflow` entry of `extraKnownMarketplaces` in `~/.claude/settings.json`). By hand: `claude plugin marketplace update craftflow`, then `claude plugin update craftflow@craftflow`, then restart Claude Code.

## Benchmarks

### Against plain Claude Code

A harness in the ai-craft monorepo (`tools/craftflow-bench`) runs plain Claude Code and Craftflow on the same coding tasks, then grades each run with hidden tests the agent never saw and a blind rubric judge. The block below always shows the newest full run: it is generated from that run's results, and CI fails if it falls behind.

<!-- bench:latest:start (generated by tools/craftflow-bench/latest.py write; do not edit by hand) -->
**Latest run: 2026-12-11.** Craftflow 1.60.0 (main 6a7f6a73) against plain Claude Code, Opus 5.5 as the agent, 6 tasks with hidden tests, 36 runs in all. A blind Sonnet 5.5 rubric judge scores each diff and final report from 1 to 5.

| Per task, mean | Plain Claude Code | Craftflow 1.60.0 |
|---|---|---|
| Cost | $1.92 | $2.04 |
| Time | 404 s | 404 s |
| Hidden tests passed | 93.2% | 96.5% |
| Runs passing every hidden test | 44% | 67% |
| Judge score (1-5) | 2.96 | 3.46 |

Against plain Claude Code, Craftflow 1.60.0 costs 1.07x (p = 0.234, not significant) and takes 1.00x the time (p = 0.995, not significant). The judge score differs by +0.50 (p < 0.001, significant).
Stratified permutation test, labels shuffled within each task. Full tables, per-task numbers and notes: `docs/benchmarks/lean-harness/2026-12-11-3c-hard-opus5.5/` in the ai-craft monorepo.
<!-- bench:latest:end -->

A second plain pass (noise arm, `2026-12-11-3c-hard-opus5.5-noise/`) also passed every hidden test in 12 of 18 runs, so the pass-rate rows are within run-to-run noise (pooled over 36 plain runs: +11 points, p = 0.56). The judge gain holds against it (pooled +0.43, p = 0.0001; Craftflow ahead on all 6 tasks, mostly tests and the final report). On small, easy tasks (Sonnet 5.5, `2026-12-11-3c-easy-sonnet5.5/`) the two modes score the same and Craftflow costs about 12% more.

### On other models

The same harness can swap the model behind Claude Code for a non-Claude one through an Anthropic-compatible gateway, so every hook still fires. On 2026-12-12 (tasks t1-t7, 3 runs each, a Sonnet 5.5 judge) Craftflow cost 1.6x plain with Codex (gpt-5.3-codex) and 1.9x with Qwen3 Coder. For Codex that ratio holds once the stop-after-route-line fix was in, and quality was level. Most of the extra cost was the router file that every routed call carries. Moving its sections 5-12 into a start file cut Codex's Craftflow cost by 8.5% (p = 0.02) at the same quality. Part of that saving came from the model never opening the moved file, so the router-load hook now names it on every non-DIRECT route (Codex read it in 4 of 4 rechecks). The saving therefore holds on DIRECT routes, and other routes pay for that file again. Results: `docs/benchmarks/multi-model/` in the ai-craft monorepo.

### Structural signals

Three scripts measure structural coverage, runtime cost and behavior. Reports are written to [`docs/benchmarks/`](docs/benchmarks/).

| Measure (2026-10-07, v1.24.x) | Result |
|---|---|
| Trust-harness signals | **33 / 33** |
| Enforcement gates | **9 / 9** |
| Context-management signals | **6 / 6** |
| Parallelism signals | **4 / 4** |
| Hook unit-test suite | **951 passing** |

Run them from the repository root. They take no flags and write a dated report into `docs/benchmarks/`:

```bash
python3 plugins/craftflow/scripts/craftflow_reference_benchmark.py   # signal coverage
python3 plugins/craftflow/scripts/craftflow_runtime_benchmark.py     # context load, chain depth, gates
python3 plugins/craftflow/scripts/craftflow_worldclass_benchmark.py  # full suite (needs reference repos)
```

The first two score craftflow on its own. These are structural signals measured against the plugin's own contract, not a claim of absolute superiority.
## State and layout

State lives in `.craftflow/state/` at the project root:

| Path | Purpose |
|---|---|
| `project/` | Long-lived state across sessions: decisions, patterns, blockers |
| `workflows/<wf-id>/` | Per-workflow state for a single run |
| `workflows/<wf-id>.json` | Router-owned workflow artifact, with a companion `.events.jsonl` log |

```
plugins/craftflow/
├── agents/       # 19 agent definitions
├── skills/       # 40 skills, each with SKILL.md and on-demand references/
├── scripts/      # about 170 Python and shell scripts: hooks, validators, benchmarks
├── hooks/        # hook bindings for Claude Code
├── hooks.json    # hook bindings for Cursor
├── config/       # hook mode, model prices, optional-feature settings
├── templates/    # reusable doc and harness templates
└── tests/        # fixture-based replay tests
```

## Releases

Releases are automatic. Merging to `main` with changes under `tools/craftflow-plugin/**` runs the release gate (`plugins/craftflow/scripts/craftflow_release_gate.py`, see the Release gate section of `plugins/craftflow/hooks/README.md`) and refuses to continue unless its last line is `RELEASE GATE: OK`; then it bumps the version, writes a `CHANGELOG.md` entry, runs a fail-closed consistency gate across all version-bearing files, tags the release and publishes it here. Resuming a publish for a version tagged before the gate existed is unsupported: publish a new version instead. The gate, and its resume guard, only apply when the publish workflow is dispatched from `main` or another ref that contains the gate: a `workflow_dispatch` runs the workflow file of the ref it is dispatched from, so never dispatch it from an older tag or branch (an old ref runs its own gate-less workflow). Closing that hole for good means restricting `CRAFTFLOW_PUBLIC_TOKEN` to a GitHub Environment with a `main`-only deployment-branch rule, which is a repository setting for the owner to decide and would also affect branch dry runs.

**Pre-releases.** To test a change live before it reaches everyone, the `publish-craftflow-dev` workflow publishes it to this repository's `dev` branch as `X.Y.Z-dev.N`. Only machines installed with `--channel dev` (`CRAFTFLOW_CHANNEL=dev`) follow that branch; every stable release also moves `dev` forward. See [Release channels](docs/release-channels.md).

| Commit type | Bump |
|---|---|
| `feat` | minor |
| `fix`, `perf`, `revert` | patch |
| `!` suffix or `BREAKING CHANGE:` footer | major |
| `docs`, `chore`, `refactor`, `test`, other | no bump, still listed in the changelog |

Do not hand-edit released `CHANGELOG.md` sections or any version field. CI owns them, and manual edits fail the consistency gate. `workflow_dispatch` takes `dry_run`, `resume_publish` and `resume_version` to validate a bump or recover a failed publish.

## Documentation

- [How Craftflow works](docs/how-it-works.md): the explainer, with diagrams
- [Install](docs/install.md): Claude Code, Cursor, Cursor Cloud Agent, containers, Windows, limitations by host
- [Feature index](docs/features.md): every feature with its host support and diagrams
- [Release channels](docs/release-channels.md): the stable and dev channels, and how to switch
- [Plugin reference](plugins/craftflow/README.md): install for Cursor, optional features, statusline, workflow status
- [Changelog](CHANGELOG.md)
- [Agent guardrails](AGENT_CRITICAL_GUARDRAILS.md)
- [Contributing](CONTRIBUTING.md) and [Security policy](SECURITY.md)

## License

MIT. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
