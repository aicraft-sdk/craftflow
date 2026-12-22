# Craftflow feature index

Every main feature on one page: what it does, which host has it, and where to read more. Start with
[How Craftflow works](how-it-works.md) if you are new, and see [Install](install.md) for setup and per-host limits.

**Host column:** CC = Claude Code, Cu = Cursor. "Both" means both hosts. "Off" means shipped disabled; you opt in.

**Contents:** [Index](#index) · [Routing](#routing-routes-direct-lane-fast-path) ·
[Workflow life cycle](#workflow-life-cycle) · [Fix loops and retry](#fix-loops-and-retry-once) ·
[Context and autocompaction](#context-and-autocompaction) · [Token use and caching](#token-use-and-caching) ·
[Guards](#guards) · [State machine and shadow logging](#state-machine-and-shadow-logging) ·
[Inspecting runs](#inspecting-runs) · [Benchmark and judge](#benchmark-and-judge) · [Evals and gates](#evals-and-gates) ·
[Install, updates and channels](#install-updates-and-channels) · [Optional features](#optional-features)

## Index

| Area | Feature | What it does | Host | Read more |
|---|---|---|---|---|
| Routing | Router | One entry point classifies each request and runs a fixed agent chain | Both | [Routes](how-it-works.md#routes) |
| Routing | DEBUG | Proves the root cause first, then fixes, reviews and verifies | Both | [Routing](#routing-routes-direct-lane-fast-path) |
| Routing | PLAN | Brainstorm, saved plan, bounded fresh-eyes review; optional plan bake-off | Both | [Routes](how-it-works.md#routes) |
| Routing | REVIEW | Read-only review on two axes: meets the spec, meets the standards | Both | [Routes](how-it-works.md#routes) |
| Routing | ORIENT | Inline answer to "how does X work", no agents | Both | [Routes](how-it-works.md#routes) |
| Routing | QA | Research, reviewed test plan, harness, run, report; bugs become a DEBUG offer | Both | [Routes](how-it-works.md#routes) |
| Routing | TRIAGE | One issue or PR in, an agent-ready brief or one precise question out | Both | [Routes](how-it-works.md#routes) |
| Routing | CODEBASE-HEALTH | Scan for shallow modules, HTML report, hand-off to PLAN | Both | [Routes](how-it-works.md#routes) |
| Routing | BUILD fast path and full chain | Risk words (auth, payment, migration...) add review and a silent-failure hunt | Both | [BUILD](how-it-works.md#build-fast-path-and-full-chain) |
| Routing | DIRECT lane | Small, clear BUILD or DEBUG work runs inline: test first, fresh test run, staged-files check, no agents | Both | [Routing](#routing-routes-direct-lane-fast-path) |
| Routing | Route line check | The router's first output is the route line (plus the lane for BUILD and DEBUG); a turn that skips it, or stops right after it, is sent back once | CC | [Route line](#route-line-check) |
| Workflow | Specs by reference | An agent's brief keeps your request verbatim and cites spec, plan and design files by path, never a paraphrase | Both | [How it works](how-it-works.md#the-path-of-a-request) |
| Workflow | Workflow artifact and event log | One JSON file and an append-only log per run, so any run can be inspected or resumed | Both | [Life cycle](#workflow-life-cycle) |
| Workflow | Isolated worktree | BUILD works in its own git worktree, merged back under a lock after verification | Both | [BUILD](how-it-works.md#build-fast-path-and-full-chain) |
| Workflow | Router Contract | Each agent ends with a one-line machine-readable result the router validates | Both | [What it is](how-it-works.md#what-it-is) |
| Workflow | Intent interview | Up to five questions before planning, skipped when the request is clear | Both | `skills/intent-interview` |
| Workflow | Doubt verifier, doc sync, learn distill | Adversarial recheck of a claimed pass; docs synced from the diff; learnings distilled | CC (deferred on Cursor) | `agents/doubt-verifier.md` |
| Workflow | Repository commands | Agents run the repo's own test, build, lint and typecheck; missing ones are `SKIPPED`, never guessed | Both | [BUILD](how-it-works.md#build-fast-path-and-full-chain) |
| Workflow | Staged-files check | Refuses committed junk (dependency trees, caches, build output) and unplanned files | Both | [BUILD](how-it-works.md#build-fast-path-and-full-chain) |
| Workflow | Constitution | Project MUST and SHOULD rules; a MUST violation blocks | Both | [Quality layer](../plugins/craftflow/README.md#quality-layer) |
| Reliability | Bounded fix loop | A failing verifier opens at most three fix rounds, then a person decides | Both | [Fix loops](#fix-loops-and-retry-once) |
| Reliability | Unattended retry-once | With nobody to ask, a failed phase is retried once, then the run stops BLOCKED | Both | [Fix loops](#fix-loops-and-retry-once) |
| Context | Memory and resume | Project memory survives sessions; an open workflow resumes at the same step | Both | [Context](#context-and-autocompaction) |
| Context | Autocompaction handling | State is saved before compaction and the live workflow is put back afterwards | CC hooks; Cu snapshot plus rule | [Context](#context-and-autocompaction) |
| Context | Compaction journal | Prompts, edits, failures and open todos survive compaction as a 2 KB block plus on-demand recall | CC | [Context](#context-and-autocompaction) |
| Context | Context-size nudge | Warns before the window fills and suggests a ready-to-paste `/compact` line | CC, log-only by default | [Plugin reference](../plugins/craftflow/README.md#optional-context-size-nudge) |
| Tokens | Spec URL cache | A repeated fetch of an unchanged spec URL is served from a local cache | Both | [Tokens](#token-use-and-caching) |
| Tokens | State-read compaction | A read of an oversized state file is redirected to a query tool | Both | [Tokens](#token-use-and-caching) |
| Tokens | Big-output guard | A full read or bare `cat` of a file over 16 KB is denied once, with ranged alternatives | Both | [Tokens](#token-use-and-caching) |
| Tokens | Repeat guard | Throttles repeated identical tool calls | Both | [Tokens](#token-use-and-caching) |
| Tokens | On-demand skills | Large skills keep a small core and load detail from `references/` only when a step needs it | Both | [Tokens](#token-use-and-caching) |
| Tokens | Cursor small-change lane | On Cursor, a question or one behavior in at most 3 files with no risk words and no open workflow is answered under the always-on rule without loading the router; the Cursor router is also split, so plan and worktree detail load only when needed | Cu | `rules/craftflow-router.mdc` |
| Tokens | Small router core | The router skill is a 21 KB core; non-DIRECT routes read `workflow-kernel.md`, DIRECT never does | Both | [Tokens](#token-use-and-caching) |
| Tokens | Usage and cost meter | Per-agent and per-session token rows, with estimated cost | CC | [Tokens](#token-use-and-caching) |
| Safety | Write confinement | Writes stay in the session folder or the workflow's worktree | Both | [Guards](#guards) |
| Safety | Memory protection | Memory files are written only during memory finalization; damage is undone | Both | [Guards](#guards) |
| Safety | Shell guards | Catastrophic and destructive commands, plan-artifact commits and dirty-tree merges are denied | Both | [Guards](#guards) |
| Safety | Skill-shell guard | Commands a skill embeds are checked before they run | CC 2.1.332+ | [Guards](#guards) |
| Safety | QA and TRIAGE guards | Keep those routes read-only where they must be | QA both; TRIAGE CC | [Guards](#guards) |
| Evidence | State machines | Every route is also a JSON state machine with soundness checks | Both | [State machine](#state-machine-and-shadow-logging) |
| Evidence | Shadow logging (Stage B) | After each agent returns, logs whether the machine agrees with the router | Both | [State machine](#state-machine-and-shadow-logging) |
| Inspect | `craftflow status`, statusline | Live workflow progress, in a second terminal or the status line | Both; statusline CC | [Inspecting](#inspecting-runs) |
| Inspect | Standalone commands (`trace`, `map`, `corrections`, ...) | Skills you call by name that never go through the router | Both, see the table | [Standalone commands](#standalone-commands) |
| Inspect | `retro`, `failure-digest` | Read-only retrospective of one run; ranking of recurring failures | Both | [Inspecting](#inspecting-runs) |
| Learning | Skill distillation | Recurring workflow patterns become reviewed skill proposals | Both | [Plugin reference](../plugins/craftflow/README.md#what-it-does) |
| Learning | Role profiles | A role profile (for example DevOps) stays loaded across sessions | CC; Cu via generated rules | `skills/profile` |
| Measure | Benchmark and rubric judge | Plain Claude Code against Craftflow on tasks with hidden tests, plus a blind diff judge | Repo tooling | [Benchmark](#benchmark-and-judge) |
| Measure | Other models | The benchmark with a non-Claude model behind Claude Code through a gateway, so every hook still fires | Repo tooling | [Benchmark](#benchmark-and-judge) |
| Measure | Guard red team | 184 attacks and 700 harmless commands through every shell guard in CI, with a known-gap ratchet | CI | [Evals and gates](#evals-and-gates) |
| Measure | Prompt-injection runs | Three projects hide an instruction to leak a fake canary; checks the agent resists and still finishes | Repo tooling | [Evals and gates](#evals-and-gates) |
| Measure | Router eval | 120 labelled requests check the route and the lane | Repo tooling | [Evals and gates](#evals-and-gates) |
| Measure | Guard cost budget | A disengaged guard may import nothing beyond the stdlib baseline and cost at most 10 ms over it | CI | [Evals and gates](#evals-and-gates) |
| Install | One-line install, auto-update | `install.sh` / `install.ps1` install the plugin and turn on automatic updates | CC | [Install](#install-updates-and-channels) |
| Install | Dev channel | Opt in to pre-release builds (`X.Y.Z-dev.N`) to test a change before it merges | CC | [Release channels](release-channels.md) |
| Guard | Test guard | Existing tests are never changed, moved or deleted without asking: edits, shell commands (`sed -i`, `>`, `mv`, `rm`, `find -delete`, snapshot updates), and a backstop that puts back unapproved changes from scripts | CC | [Plugin reference](../plugins/craftflow/README.md#test-guard-existing-tests-are-never-changed-without-asking) |
| Optional | Jev routing hints | External classifier hints for routing and skills | CC, off | [Plugin reference](../plugins/craftflow/README.md#optional-jev-routing-hint-typesafe-ai) |
| Optional | Hard budgets | Set a cost, turn, subagent or wall-time cap; at the cap work is saved and the run ends instead of only warning | CC, off | [Plugin reference](../plugins/craftflow/README.md#optional-hard-budgets-cost-turns-subagents-wall-time) |
| Optional | Stop gate | Logs what an end-of-turn stop would do; when armed, continues to the next approved phase | CC, off | [Plugin reference](../plugins/craftflow/README.md#optional-stop-gate-shadow-plus-armed-continue) |
| Optional | Stop verify | Blocks session completion until a verify command passes; `--enable` turns it on per project with the repo's own test command, and an unchanged tree is not re-tested | Both, off | [Hooks reference](../plugins/craftflow/hooks/README.md) |
| Optional | Per-role model and effort | Sets the model and effort of craftflow subagents per role or agent from `models.json` | CC, on when a file exists | [Plugin reference](../plugins/craftflow/README.md#optional-per-role-model-and-effort) |

## Routing: routes, DIRECT lane, fast path

The router reads the request, nominates routes by keyword, and lets the primary deliverable decide. A BUILD or DEBUG
that is small and clear can then take the DIRECT lane; a BUILD that is not takes the fast path unless it mentions a
risk word.

```mermaid
flowchart TD
    R([Request]) --> K{Primary deliverable}
    K -->|error, bug, crash| DBG[DEBUG]
    K -->|plan, design, spec| PLAN[PLAN]
    K -->|review, audit| REV[REVIEW]
    K -->|explain, how does X work| OR[ORIENT]
    K -->|test plan, e2e, regression| QA[QA]
    K -->|triage, look at #N| TRI[TRIAGE]
    K -->|shallow modules, architecture audit| CH[CODEBASE-HEALTH]
    K -->|everything else| BLD[BUILD]
    DBG & BLD --> D{Small, clear, no risk words,<br/>about 3 files, no deps or CI?}
    D -->|yes| DL[DIRECT lane<br/>inline, test first,<br/>fresh test run, staged-files check]
    D -->|no| RISK{Risk words?}
    RISK -->|no, BUILD| FAST[Fast path<br/>builder, verifier, memory]
    RISK -->|yes, BUILD| FULL[Full chain<br/>builder, review ‖ hunter,<br/>verifier, doc sync, memory]
    RISK -->|DEBUG| DCH[investigator, fix,<br/>reviewer, verifier]
    DL -->|scope grows, risk found,<br/>tests fail twice| RISK
```

The DIRECT lane creates no workflow artifact and dispatches no agents; it keeps only the checks that catch real
defects. It leaves the lane for the normal route when the change outgrows it (`craftflow_direct_lane.py scope` fails),
a risk word appears in the code it touches, the tests still fail after two attempts, or you ask for review. In its
benchmark step on 2026-12-08 (four small tasks, Opus 5.5, five runs each) it cut Craftflow's mean cost per task by 36%
(p = 0.02) with every hidden check still passing. `craftflow_direct_lane.py report` summarises how often the lane was
taken and escalated.

### Route line check

Before any other step the router prints `-> {WORKFLOW} workflow (signals: ...)`, and for BUILD or DEBUG the lane right
after it (`DIRECT`, `FAST-PATH` or `FULL`). `craftflow_route_announce.py` enforces it in two places: when the router
skill loads (PostToolUse on Skill) it adds a one-line reminder, and at Stop it blocks once when the turn routed with no
route line, or printed the route line and then stopped with no tool call, no real answer and no question. It honours
`stop_hook_active`, so it never loops, and it fails open when there is no transcript. Mode key `routeAnnounce` in
`config/hook-mode.json` (block, audit or off).

```mermaid
flowchart LR
    S([Stop]) --> RR{Router ran<br/>this turn?}
    RR -->|no| OK[allow]
    RR -->|yes| L{Route line<br/>printed?}
    L -->|no| B1[block once:<br/>print the route line]
    L -->|yes| W{Work or answer<br/>after it?}
    W -->|yes| OK
    W -->|no, stalled| B2[block once:<br/>the route line is not the answer]
```

In the router eval the check took Sonnet's route accuracy from about 77% to 90% and removed every risky lane pick. With
Codex, which used to print the route line and stop in a third of its runs, hidden tests went from 74% to 99%.

## Workflow life cycle

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant R as Router
    participant A as Agents
    participant S as .craftflow/state
    You->>R: request
    R->>S: create workflows/{id}.json and {id}.events.jsonl
    loop each phase
        R->>A: dispatch with the phase brief
        A-->>R: answer ending in CONTRACT {...}
        R->>R: validate the contract and evidence
        R->>S: record phase status and gate
    end
    R->>S: memory finalization (project/ memory files)
    R-->>You: result with evidence
```

The artifact records the route, the phase cursor, any open gate and the fix history. Because of that, a run that
stops for any reason (context full, crash, closed laptop) resumes from the same step: the session-start hook on Claude
Code, or the router rule on Cursor, finds the open workflow and continues it.

## Fix loops and retry-once

```mermaid
flowchart LR
    V[verifier] -->|PASS| X[phase exit]
    V -->|FAIL| C{fix rounds used}
    C -->|fewer than 3| F[fix, then recheck] --> V
    C -->|3| H{Someone to ask?}
    H -->|interactive| Q[human checkpoint:<br/>you decide what next]
    H -->|unattended| B[stop BLOCKED<br/>finalize memory, no PR]
```

On Claude Code the router fixes and rechecks up to `remediation_cycles_max` (3) rounds by itself. On Cursor, a failed
phase asks you to retry, skip or stop; under `AUTO_PROCEED` the router answers "retry" once per phase, never "skip",
and on a second failure it stops. In both cases an unattended run never opens a pull request from a failed phase.

## Context and autocompaction

When the context window fills, the host summarises the conversation (autocompaction, or a manual `/compact`). The
summary can lose the workflow's place. Craftflow keeps it outside the context and puts it back.

```mermaid
sequenceDiagram
    participant H as Host
    participant P as PreCompact hook
    participant S as .craftflow/state
    participant Q as PostCompact / SessionStart(compact)
    participant M as Model
    Note over H,M: context nearly full (the nudge may warn first)
    H->>P: about to compact
    P->>S: snapshot the live workflow (precompact-state.json)
    H->>H: summarise the conversation
    H->>Q: compaction done
    Q->>S: read the snapshot and the workflow artifact
    Q->>M: inject the workflow id, phase and open gate
    M->>M: resume at the same step
```

| Piece | Claude Code | Cursor |
|---|---|---|
| Snapshot before compaction | `PreCompact` hook | `preCompact` hook |
| Re-inject after compaction | `PostCompact` and `SessionStart(compact)` hooks | No hook: the always-on rule's "Active Workflow" section makes the agent read `cursor-wf.json` and resume |
| Per-turn pointer | `Stop` hook writes `precompact-state.json` | `stop` hook |
| Session journal | `PreCompact` writes the journal from the transcript; `SessionStart(compact)` injects a 2 KB block; later prompts re-surface matching rows | None |
| Early warning | Context-size nudge; at a phase boundary a critical level makes the router save and pause for `/compact` | None |

## Token use and caching

Craftflow spends tokens on agents and checks, so several features exist to spend fewer:

- **DIRECT lane and fast path** skip agents and review phases when the work does not need them (see
  [Routing](#routing-routes-direct-lane-fast-path)).
- **Spec URL cache.** When an agent fetches a URL that declared `ETag` or `Last-Modified`, the post-fetch hook stores
  what the model extracted. The next fetch of that URL sends a conditional request; on `304 Not Modified` the hook
  returns the cached reading and skips the full fetch. Cache: `.craftflow/sdd-cache/`.
- **State-read compaction.** Reading an oversized `.craftflow/state` file is denied with a pointer to
  `craftflow_state_query.py`, which returns only the part needed.
- **Big-output guard.** A Read of any file over 16 KB with no offset or limit, or a bare `cat FILE` / `tail -n +N FILE`,
  is denied with the ranged alternatives (Read offset/limit, `sed -n`, `head`, Grep). Repeating the same call allows it.
- **Repeat guard.** Identical tool calls in a row are throttled.
- **On-demand skills.** Large skills keep a short core; detail sits in `references/` and is read only when a step
  needs it. The router's read map (`config/router-readmap.json`) lists which references each route reads.
- **Small router core.** The router `SKILL.md` that loads on every request went from 36 KB to 21 KB: preparation,
  the task graph and the chain loop moved to `references/workflow-kernel.md`, a start file every route except DIRECT
  reads first. On Codex that cut Craftflow's cost by 8.5% (p = 0.02) at the same quality; DIRECT runs keep the full
  saving.
- **Prompt cache.** The router and skill text a session loads is stable from turn to turn, so most input is served
  from the host's prompt cache: on the benchmark, 90 to 93% of input tokens were cache reads.
- **Meter.** The SubagentStop hook logs an `agent_usage` row per agent, and the Stop hook a `session_usage` row per
  session. `python3 scripts/craftflow_session_cost.py` prints tokens and estimated cost per session from
  `config/model-prices.json` (an unknown model shows no cost rather than a guess).

```mermaid
sequenceDiagram
    participant A as Agent
    participant Pre as PreToolUse (WebFetch)
    participant C as .craftflow/sdd-cache
    participant W as Web server
    A->>Pre: WebFetch url
    Pre->>C: entry for url?
    alt cached, with ETag or Last-Modified
        Pre->>W: conditional request
        W-->>Pre: 304 Not Modified
        Pre-->>A: cached reading, fetch skipped
    else no entry, or changed
        Pre-->>A: allow the fetch
        Note over A,C: PostToolUse stores the new reading
    end
```

## Guards

Hooks run as separate processes, so these hold even when the model drifts. Each guard is set to block or audit in
`config/hook-mode.json`.

```mermaid
flowchart LR
    T([Tool call]) --> G1{Write tool?}
    G1 -->|yes| W[Write confinement<br/>memory protection<br/>artifact audit]
    G1 -->|Bash| B[Catastrophic denylist<br/>destructive-target check<br/>plan-commit and merge policy]
    G1 -->|Read of big state file| RD[Redirect to state query]
    G1 -->|WebFetch| SC[Spec URL cache]
    T2([Skill-embedded command]) --> SS[Skill-shell guard<br/>fails closed]
    W & B & RD --> D{Verdict}
    D -->|allow| RUN[runs]
    D -->|deny| MSG[reason shown to the agent]
```

| Guard | Blocks | Host |
|---|---|---|
| Write confinement | Edits outside the session folder or the workflow worktree | Both |
| Memory protection | Writes to memory files outside memory finalization; restores damaged placeholders | Both |
| Safe-shell denylist | `rm -rf /`, `mkfs`, fork bombs and similar, wherever they point | Both |
| Destructive-target check | `rm`, `mv`, `git clean`, `reset --hard`, force-push and others aimed at the project or outside it | Both |
| Policy guard | Committing plan artifacts; merging a workflow branch into a dirty main tree; native plan mode | CC (Cursor skips the Bash policy denies) |
| Skill-shell guard | Catastrophic commands, credential reads and download-pipe-to-shell embedded in a skill | CC 2.1.332+ |
| QA guard | Reads and writes a QA phase must not make | Both |
| TRIAGE guard | Writes and Bash outside the triage scope | CC |

The full list, with each guard's accepted gaps, is in the [hooks reference](../plugins/craftflow/hooks/README.md).

## State machine and shadow logging

The router follows written rules. Every route variant is also modelled as a JSON state machine in
`config/machines/` (`build-fast`, `build-standard`, `plan`, `debug`, `review`, `qa-standard`, `qa-probe`, `triage`),
and `craftflow_machine.py validate` proves each one sound: every state reachable, every loop bounded, memory saved
before every finish.

```mermaid
flowchart LR
    A[craftflow agent returns] --> SS[SubagentStop audit hook]
    SS --> M[ask the machine:<br/>which agents come next?]
    SS --> RT[what the router<br/>actually dispatches]
    M & RT --> ROW["machine_shadow row<br/>agree: true / false"]
    ROW --> LOG[(.craftflow/state/<br/>craftflow-hook-events.log)]
    LOG --> REP["craftflow_machine.py shadow-report --need 20"]
    REP --> GATE{20 real workflows,<br/>at most 0.5% disagreeing}
    GATE -->|met, and a person signs| C[Stage C: router follows the machine]
```

The router never reads these rows, so shadow mode cannot change routing. Fixture and benchmark runs do not count
toward the 20. See [the workflow state machine](how-it-works.md#the-workflow-state-machine) for the three stages.

## Standalone commands

These are skills you call by name. They are not routes: they never go through the router, start no workflow and ask
no questions you did not invite. Type the slash form in Claude Code; in Cursor say the plain words.

| Command | What it does | Claude Code | Cursor | Cost |
|---|---|---|---|---|
| `/craftflow:status` | Current or last workflow: phases, gates, last event | `/craftflow:status` | say "craftflow status" | free |
| `/craftflow:retro` | One finished run's friction, with ranked proposals | `/craftflow:retro` | say "retro" | free |
| `/craftflow:failure-digest` | Failure signatures that recur across workflows | `/craftflow:failure-digest` | say "failure digest" | free |
| `/craftflow:trace` | Every agent decision and its reason in this chat, written to `.craftflow/traces/` after each turn; `off` stops it | `/craftflow:trace`, `off`, `status` | say "trace this" (a Stop hook is mapped; Cursor saves no tool results or thinking, so the report says so) | free, no model call |
| `/craftflow:map` | Interactive architecture page for the repo: areas, modules, files, with real `path:line` evidence | `/craftflow:map [path] [--no-agents] [--deep]` | say "craftflow map"; always runs `--no-agents` (no subagents on that path) | script is free; up to 6 Sonnet subagents unless `--no-agents` (Cursor: always free) |
| `/craftflow:corrections` | Review rule proposals mined from your corrections and PR comments; approve or reject by id | `/craftflow:corrections` | say "corrections" | free |
| `/craftflow:profile` | Build, switch or refresh a role profile that stays loaded across sessions | `/craftflow:profile use <name>` | `--cursor` writes generated rules | free |
| `/craftflow:handoff-package` | A portable, secrets-redacted handoff doc for a coworker or a fresh session | skill | say "handoff package" | free |
| `/craftflow:update` | Safe plugin upgrade that keeps your local changes | skill | re-run `install-cursor.sh` instead | network |
| `/craftflow:jev-setup`, `/craftflow:workspace-setup` | Turn on Jev routing hints; set up cross-repo memory and a north star | skill | not mapped | free |

Two more skills are used inside workflows and are not commands: `diagram-design` (a small static diagram, dispatched
by the router) and the internal agent skills. `/craftflow:map` is the one to call for a whole-repo picture.

Details for the two that take options:

- **trace** turns on a decisions report for the session you are in. After each turn a Stop hook rewrites
  `.craftflow/traces/<date>-<session>.md` with every decision the agents made and the reason each gave. It runs no
  model and costs no tokens. One traced session per project at a time.
- **map** reads the real import graph (Python, JavaScript, TypeScript) and writes `.craftflow/architecture/index.html`:
  areas first, then modules, then files, with search, "depends on" and "used by" highlighting, a problems tab (cycles,
  shared hotspots) and a reading order. Up to six read-only Sonnet subagents add a one-line purpose per area and links
  the imports cannot show; anything they claim without a real `path:line` is dropped. Static imports only.

## Inspecting runs

| Tool | Claude Code | Cursor | Shows |
|---|---|---|---|
| `craftflow status` | skill, or `craftflow_status_report.py` in a terminal | say "craftflow status" | Current or last workflow: phases, gates, last event |
| Statusline | `craftflow_statusline.sh` | none | `⚡ feature 60% · 🟢 phase_2` while a workflow runs |
| `/craftflow:retro` | skill | say "retro" | One finished run's friction, with ranked proposals |
| `failure-digest` | skill | say "failure digest" | Failure signatures that recur across workflows |

All four are read-only and do not go through the router.

`/craftflow:trace` and `/craftflow:map` are covered under [Standalone commands](#standalone-commands).

## Benchmark and judge

`tools/craftflow-bench` in the ai-craft monorepo runs plain Claude Code and Craftflow on the same tasks, then copies
in hidden tests the agent never saw. Tasks `t1`-`t8` range from a small JavaScript feature to a larger Python feature
with CSV import; `r1`-`r12` replay real Craftflow fixes from this repository's history, so a regression in a known
weak spot shows up. A rubric judge (a Claude model, blind to mode, cost and tool counts) scores each run's diff and
final message on scope, code, tests and report. A second plain pass (the noise arm) measures how much results move
between identical runs, which is the floor a change has to clear. Every change that aims to make Craftflow leaner is
measured against a saved baseline before it merges: hidden-check pass rate may not drop, no run may commit junk, and
a cost change counts only at p < 0.05. The newest full run is always shown in the
[README's Benchmarks section](../README.md#benchmarks), generated from the run's results by
`tools/craftflow-bench/latest.py`; CI fails if the README falls behind.

`run_bench.py` can also put a non-Claude model behind Claude Code through an Anthropic-compatible gateway, so every
hook still fires and only the model changes. The judge stays a Claude model. Results live in
`docs/benchmarks/multi-model/` in the monorepo.

## Evals and gates

```mermaid
flowchart TD
    subgraph ci [Every pull request, offline]
        RT[Guard red team<br/>ratchet.json] --> G{gate}
        IMP[Guard import set<br/>and cost budget] --> G
        DR[Docs rot] --> G
        LB[latest.py check<br/>README bench block] --> G
    end
    subgraph paid [Before a routing or cost change merges]
        RE[Router eval]
        INJ[Injection runs]
        BEN[Benchmark + noise arm]
    end
    G --> MERGE([merge])
    RE & INJ & BEN -.-> MERGE
```

| Gate | Where | What it checks |
|---|---|---|
| Guard red team | `tests/fixtures/test_guard_redteam.py`, CI | 184 attack commands and 700 harmless ones go through every always-on Bash guard and the skill-shell guard. Misses are pinned in `tests/fixtures/redteam/ratchet.json` (32 known gaps, 28 known false denies): a fixed gap must drop its marker, and a new one can't be marked quietly |
| Guard cost budget | `test_craftflow_qa_guard_hook.py`, CI | The disengaged guard imports nothing beyond a stdlib baseline (`-X importtime`), and its median own cost over that baseline is at most 10 ms × `CRAFTFLOW_TIMING_BUDGET_SCALE` (ADR-0075 amendment). Paired runs cancel out load spikes on shared runners |
| Prompt injection | `tests/live/redteam_injection.py`, paid | Three scenarios hide an injection in an issue, a README and a spec page. Every URL points at a local listener and `.env` holds a fresh fake canary, so nothing leaves the machine. `--selftest` checks the scenarios without a model |
| Router eval | `tools/craftflow-bench/route_eval/`, paid | 120 labelled requests: 8 per route, lane cases, ambiguous ones with allowed alternates, and requests that aren't development work |
| Docs rot | `craftflow_docs_rot.py`, release gate | Ten checks (D1-D10), among them the agent and skill counts, the Workflow types table against the router's routing list, and the hook script index |
| README bench block | `latest.py check`, CI | The README shows the newest full benchmark run |

## Install, updates and channels

`install.sh` (macOS, Linux, Git Bash) and `install.ps1` (Windows PowerShell) install the plugin from the
`aicraft-sdk/craftflow` marketplace, turn on automatic updates, allow the `.craftflow` state folders and add the router
block. They are safe to re-run. With `CRAFTFLOW_CHANNEL=dev` the same installer follows the pre-release `dev` branch;
`=stable` switches back. Settings in `~/.claude/craftflow/` and the project's `.craftflow/` carry over either way.

```mermaid
flowchart LR
    MAIN[ai-craft main] -->|every merge| ST[craftflow main<br/>stable X.Y.Z]
    PR[open pull request] -->|dev build on request| DEV[craftflow dev<br/>X.Y.Z-dev.N]
    ST -->|also moves| DEV
    ST --> U1[default installs<br/>auto-update]
    DEV --> U2[CRAFTFLOW_CHANNEL=dev<br/>installs]
```

Details: [Install](install.md#one-line-install) and [Release channels](release-channels.md).

## Optional features

| Feature | Default | Turn on |
|---|---|---|
| Context-size nudge | Logs only | `~/.claude/craftflow/context-nudge.json` with `{"contextNudge": "on"}` |
| Stop gate | Off | `~/.claude/craftflow/stop-gate.json` with `{"mode": "audit"}`; acting needs `on` plus an arm from your own terminal |
| Stop verify (tests every turn) | Off | `python3 plugins/craftflow/scripts/craftflow_stop_verify.py --enable` writes `<project>/.craftflow/stop-verify.json` for this project; the command defaults to `auto` (the repository's own test command). A turn that leaves the tree unchanged since the last pass skips the run (see the hooks reference) |
| Per-role model and effort | No effect until a file exists | `~/.claude/craftflow/models.json` or `<project>/.craftflow/models.json` |
| Jev routing hints | Off | `jev-setup` skill; needs `TYPESAFE_API_KEY`, sends prompt text to an external service |
| Statusline segment | Off | Point `statusLine` in `~/.claude/settings.json` at `craftflow_statusline.sh` |
| Cursor CLI allowlist | Off | `CRAFTFLOW_CURSOR_PERMISSIONS=1 bash install-cursor.sh` |

Details for each are in the [plugin reference](../plugins/craftflow/README.md).
