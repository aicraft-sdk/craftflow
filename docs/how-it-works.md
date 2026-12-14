# How Craftflow works

An introduction for engineers who have never used Craftflow. It covers what the plugin is, how a request moves
through it, what each moving part does, how it differs between Claude Code and Cursor, and when it is worth the
cost. For install steps and per-host limitations, see [Install](install.md); for a map of every feature, see the
[feature index](features.md); for configuration, see the [plugin reference](../plugins/craftflow/README.md).

**Contents:** [What it is](#what-it-is) · [The path of a request](#the-path-of-a-request) ·
[Routes](#routes) · [BUILD: fast path and full chain](#build-fast-path-and-full-chain) · [Agents](#agents) ·
[Hooks](#hooks) · [State](#state) · [The workflow state machine](#the-workflow-state-machine) ·
[Claude Code and Cursor](#claude-code-and-cursor) · [How it is tested](#how-it-is-tested) · [Releases](#releases) ·
[Cost](#when-it-pays-off-and-what-it-costs)

## What it is

Craftflow is a plugin for Claude Code, with an adapter for Cursor. Once installed, every development request goes
first to one skill, `craftflow-router`. The router decides what kind of work the request is, runs a fixed chain of
narrow specialist agents for that kind of work, and records each step in plain files so the run can be inspected or
resumed later.

Three ideas carry the design:

- **Agents propose, the router decides.** Every agent ends its answer with a one-line, machine-readable result such
  as `CONTRACT {"s":"PASS","b":false,"cr":0}`. The router validates it before it moves on.
- **Proof, not prose.** A "done" is accepted only with command output, exit codes and scenario evidence. A failing
  verifier opens a bounded fix loop instead of a hopeful retry.
- **Rules live outside the model.** Hooks run as separate processes at fixed points in the session, so the guarantees
  hold even when the model drifts.

| Part | Count | Where |
|---|---|---|
| Routes | 8 | `skills/_shared/router-protocol.md` |
| Agents | 19 | `agents/*.md` |
| Skills | 38 | `skills/*/SKILL.md` |
| Hook bindings (Claude Code) | 37 on 12 events | `hooks/hooks.json` |
| Workflow state machines | 8 | `config/machines/*.json` |

The source lives in the `aicraft-sdk/ai-craft` monorepo under `tools/craftflow-plugin`. Each release is published to
`aicraft-sdk/craftflow`, the repository people install from. Scripts are Python 3.9+ standard library only.

## The path of a request

```mermaid
flowchart LR
    U([Your request]) --> R["craftflow-router<br/>classify route<br/>build task graph<br/>check each contract"]
    R --> B["component-builder<br/>(test-first)"]
    B --> RV["code-reviewer ‖<br/>silent-failure-hunter<br/>(risky work only)"]
    RV --> V[integration-verifier]
    B -. fast path .-> V
    V -- "FAIL: fix and recheck,<br/>at most 3 rounds" --> B
    V -- PASS --> M[memory finalize]
    R <-- "reads, writes" --> S[(".craftflow/state/<br/>artifact, event log, memory")]
    M --> S
    H{{"Hooks, outside the model:<br/>confine writes, block dangerous shell,<br/>protect memory, audit agent returns"}} -. enforce .-> R
    H -. enforce .-> B
```

The router never writes product code itself. It dispatches agents, reads each one's contract, and only advances when
the evidence checks out. The diagram shows BUILD; the other routes use different chains on the same frame.

The router is split so a small request stays cheap. The skill that loads on every request (`SKILL.md`, about 21 KB)
holds routing and the DIRECT lane. Every other route first reads `references/workflow-kernel.md` (about 15 KB):
preparation, the task graph and the chain loop. A hook names that file whenever the router loads, so a model cannot
skip it. Larger, route-specific detail stays in further `references/` files that a step reads only when it needs them.

```mermaid
flowchart LR
    REQ([Request]) --> SK["router SKILL.md<br/>routing + DIRECT lane"]
    SK -->|DIRECT| INL[inline work,<br/>no further reads]
    SK -->|any other route| KER["workflow-kernel.md<br/>preparation, task graph,<br/>chain loop"]
    KER --> REF["route references<br/>read per step"]
```

Agents get specs **by reference**. The brief an agent receives carries your request in your own words, and its
requirements section points at the spec, plan or design file by path. The router never paraphrases a spec into the
brief, because a paraphrase drops details that hidden tests later check.

## Routes

The router nominates routes by keyword, then lets the request's primary deliverable decide. "Add X and fix Y" is a
BUILD; "fix the login crash" is a DEBUG; "triage these issues" is TRIAGE even though it says "issues". A genuine tie
goes to the lower priority number. Before running anything, the router prints one line such as
`-> DEBUG workflow (signals: crash)`, and for BUILD or DEBUG a second line with the lane (`DIRECT`, `FAST-PATH` or
`FULL`). A hook holds the router to it: if a routed turn ends with no route line, or with the route line and nothing
done after it, the turn is sent back once with a one-line reason.

```mermaid
sequenceDiagram
    participant M as Model
    participant P as PostToolUse (Skill)
    participant S as Stop hook
    M->>P: loads craftflow-router
    P-->>M: reminder: route line first, then the lane
    M->>M: prints the route line, does the work
    M->>S: end of turn
    alt no route line, or route line then stopped
        S-->>M: blocked once, with the reason
    else route line and work done
        S-->>M: allowed
    end
```

| Priority | Route | Typical words | What runs |
|---|---|---|---|
| 1 | DEBUG | bug, fix, broken, crash, fail | bug-investigator proves the root cause first, then code-reviewer, then integration-verifier |
| 2 | PLAN | plan, design, spec, architect | brainstorming, planner writes a saved plan, then a bounded fresh-eyes review loop |
| 3 | REVIEW | review, audit, assess | code-reviewer on two axes (meets the spec, meets the standards); advisory only |
| 4 | ORIENT | explain, how does X work, walk me through | an inline answer; no agents, no files |
| 5 | QA | test plan, e2e, regression, prove it works | researchers fan out, a test plan is reviewed and approved, a harness is built and reviewed, then qa-executor runs it and reports |
| 6 | TRIAGE | triage, look at #123 | triage-agent reads one issue or PR and returns an agent-ready brief or one precise question |
| 7 | CODEBASE-HEALTH | shallow modules, architecture audit | architecture-scanner writes an HTML report; you pick a candidate; it hands off to PLAN |
| 8 | BUILD | everything else | component-builder, then verification (next section) |

The advisory routes (REVIEW, ORIENT, TRIAGE, CODEBASE-HEALTH) and QA never change product code on their own. Moving
from them into PLAN, BUILD or DEBUG takes an explicit handoff that you accept. QA bug candidates, for example, become
an offer to open a DEBUG workflow.

## BUILD: fast path and full chain

Most requests are BUILDs. The router scans the request for risk words: security (`auth`, `password`, `secret`,
`permission`), data (`migration`, `drop table`), payments (`billing`, `checkout`) and explicit markers
(`production data`, `irreversible`). No match means the fast path. Any match means the full chain. The list errs on
the side of matching: a false alarm costs tokens, a miss skips the review on auth code.

```mermaid
flowchart LR
    subgraph fast [Fast path: no risk words]
        direction LR
        fb[builder] --> fv[verifier] --> fm[memory]
    end
    subgraph full [Full chain: risk words found]
        direction LR
        b[builder] --> s[review: spec] & t[review: standards] & h[silent-failure hunter]
        s & t & h --> v[verifier] --> d[doc sync + distill] --> m[memory]
    end
```

Before either path, a small and clear BUILD or DEBUG can take the **DIRECT lane**: one behavior or one defect, about
three source files, no risk words, no dependency, CI or migration changes. It runs inline the way a plain session
would, keeping only a failing test first, a fresh run of the project's tests and the staged-files check. No agents
run and no workflow artifact is written. If the change grows, a risk word turns up in the code, or the tests still
fail after two attempts, it moves to the normal route and keeps the work done so far. Diagram:
[feature index](features.md#routing-routes-direct-lane-fast-path).

On the fast path the verifier has no earlier findings to lean on, so it runs its own scenarios. If it fails, the run
escalates into the reviewers and hunter before the fix.

Rules that hold on both paths:

- The builder works test-first (red, then green) inside an isolated git worktree. The worktree is merged back under a
  lock only after the final verification passes.
- Larger plans run one phase at a time. A phase only exits when its checks pass.
- A failing verifier starts a fix-and-recheck loop capped at three rounds. After that, a person decides. When no
  person can answer (a non-interactive run, or Cursor under `AUTO_PROCEED`, which retries a failed phase once), the
  run stops as BLOCKED, saves memory and opens no pull request.
- Agents run the repository's own commands. `craftflow_repo_commands.py` reads `package.json` scripts, the Makefile,
  Python, Cargo and Go config, and reports a check as `SKIPPED` when the repository defines none, instead of guessing a
  tool such as `vitest` or `npm run build`.
- Before a commit, `craftflow_staged_files_check.py` refuses newly added junk (dependency trees, tool caches, build
  output) and flags staged files that were not in the plan.

## Agents

Each agent is a Markdown file with a pinned model, an effort level (passed through the host's effort setting where it
has one), a narrow tool list and a result contract. Planning and root-cause
agents use the stronger model; doers use the faster one.

| Group | Agents |
|---|---|
| Plan | planner, plan-gap-reviewer (fresh read of a saved plan), plan-bakeoff-judge (picks between competing plans) |
| Build | component-builder, doc-syncer |
| Check | code-reviewer, silent-failure-hunter, integration-verifier, doubt-verifier (adversarial re-check of a claimed pass) |
| Debug | bug-investigator |
| QA | qa-researcher, qa-harness-builder, qa-executor |
| Triage and health | triage-agent, architecture-scanner |
| Research and learning | web-researcher, github-researcher, learn-distiller, skill-author |

To use other models or effort levels, put a `models.json` in `~/.claude/craftflow/` or in the project's
`.craftflow/`. It sets them per role (for example every reviewer) or per agent, a project file wins over the user
file, and both survive plugin updates. A PreToolUse hook fills in only the model and effort a dispatch left empty.
Claude Code only: Cursor and other hosts run every agent on the session model.

Skills hold reusable method (test-driven development, systematic debugging, verification before completion, planning
patterns) and load only when a step needs them, which keeps each agent's context small.

## Hooks

Claude Code runs hook scripts at fixed moments in a session. Craftflow registers 37 of them across 12 events. Each
is set to *block* or *audit* in `config/hook-mode.json`. Most fail open: a hook that crashes lets the session go on
rather than locking you out. The skill-shell guard is the exception and fails closed.

| Event | What Craftflow does there |
|---|---|
| PreToolUse | Confine writes to the session folder or the workflow's worktree, block catastrophic shell patterns (also inside `$(...)`, `sh -c`, `eval` and subshells), protect memory files, redirect oversized state reads, keep QA and TRIAGE read-only, cache fetched specs, apply `models.json` to agent dispatches |
| PreSkillShellCommand | Check the shell commands a skill embeds, which never reach PreToolUse (Claude Code 2.1.332+) |
| PostToolUse | Validate workflow artifacts after edits, undo damage to protected memory, throttle repeated identical calls, remind the router of its route line |
| SubagentStop | Audit each returned agent: usage, contract, and the state machine's shadow check |
| Stop, StopFailure, TaskCompleted | Persist state, verify completion claims, check the route line, log failures; an optional stop gate (off by default) can continue to the next approved phase |
| SessionStart, PreCompact, PostCompact | Save state before compaction, put the live workflow back in context afterwards or in a new session, self-check that hooks are wired |
| UserPromptSubmit, InstructionsLoaded | Optional routing hints and a context-size nudge; audit which instruction files loaded |

The per-script index is in [`plugins/craftflow/hooks/README.md`](../plugins/craftflow/hooks/README.md#hook-script-index).

Hooks run on every tool call, so they must stay cheap. The payload module that every guard imports loads only `json`,
`os` and `sys` at start; anything heavier is imported inside the code path that needs it. A test pins that import set
and fails if a disengaged guard costs more than 10 ms (median) over a bare Python start.

## State

All state sits in `.craftflow/state/` at the project root and is readable by both Claude Code and Cursor.

| Path | Holds |
|---|---|
| `project/` | Long-lived memory: decisions, patterns, blockers, and an optional `constitution.md` of MUST and SHOULD rules (a MUST violation blocks) |
| `workflows/<id>.json` | The router-owned artifact for one run: route, phase cursor, open gate, remediation history |
| `workflows/<id>.events.jsonl` | Append-only log of every agent start, return and gate |

Because the artifact records which phase is current and which gate is open, a run that stops (context full, crash,
closed laptop) resumes from the same step in a new session.

## The workflow state machine

The router follows written rules. To make those rules checkable, every route variant is also modelled as a JSON state
machine in `config/machines/` (`build-fast`, `build-standard`, `plan`, `debug`, `review`, `qa-standard`, `qa-probe`,
`triage`). States are phases, events are agent verdicts and user replies, gates wait for a person, and every loop has
a cap that ends in a gate. `craftflow_machine.py validate` proves each machine sound: every state reachable, every loop
bounded, every finish preceded by saving memory.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> implement
    implement --> verify: PASS
    verify --> phase_exit: PASS
    verify --> review_and_hunt: FAIL
    review_and_hunt --> fix
    fix --> recheck: counted, cap 3
    recheck --> phase_exit: CLEAN
    recheck --> fix: FINDINGS
    phase_exit --> implement: more phases
    phase_exit --> finalize: last phase
    finalize --> [*]
```

*Simplified `build-fast` machine. Gates (blocked, scope, checkpoint, cap reached) are left out; each waits for your
reply.*

The switch from written rules to the machine happens in three stages, so routing never changes without evidence:

| Stage | What it means | Status |
|---|---|---|
| A. Model | Machines and soundness checks exist; nothing calls them | Done |
| B. Shadow | After each agent returns, the SubagentStop hook asks the machine which agents it expected next and logs one `machine_shadow` row saying whether they agree. The router never reads these rows | Collecting evidence |
| C. Cut over | The router follows the machine; the prose it replaced is deleted | Later, needs sign-off |

Stage B ends when `craftflow_machine.py shadow-report --need 20` reports 20 real workflows with at most 0.5% disagreeing
rows (never fewer than one allowed). A person still reads every disagreement before Stage C.

## Claude Code and Cursor

The router, routes, agent roles and state files are shared. The hosts differ in how agents are dispatched and which
hooks exist.

| | Claude Code | Cursor |
|---|---|---|
| Entry point | `craftflow-router` skill, triggered by a line in `~/.claude/CLAUDE.md` | `craftflow-router.mdc` rule (`alwaysApply: true`) that reads the `cursor-router` skill |
| Routes | All 8 | All 8 |
| Agent dispatch | `Agent(agentType="craftflow:<agent>")`, each with its pinned model | `Task(subagent_type: generalPurpose)` with the agent's role in the prompt; every agent uses the session model |
| Parallel review | Reviewers and hunter in parallel | Reviewers and hunter in parallel (two `Task` calls in one message) |
| Task tracking | Native `TaskCreate` / `TaskUpdate` | Self-managed in `.craftflow/state/cursor-wf.json` |
| Hooks | 37 bindings on 12 events, from the plugin | A subset mapped by `install-cursor.sh` into each project's `.cursor/hooks.json` (26 entries on 7 Cursor events): session resume and self-check, write guards, memory restore, QA guard, shell guards (Cursor's Shell tool is mapped to Bash), artifact audit, repeat guard, SubagentStop audit with the task check, PreCompact, and Stop, including a hook that resumes an open `AUTO_PROCEED` workflow once per turn. Not mapped: the TRIAGE guard, skill-shell guard, stop gate, route-line check, `models.json` override, routing hints, context nudge, role profiles, PostCompact (the rule resumes the workflow instead), StopFailure |
| Phases not run | | doubt-verify, doc sync and learn-distill are deferred |
| Install | One line (`install.sh` or `install.ps1`), which also turns on automatic updates; or `claude plugin install craftflow@craftflow` by hand | `install-cursor.sh` from a checkout (also links the `retro`, `status` and `failure-digest` skills) |

Hooks belong to the host, not the model. A host with no hooks at all gets the router's instructions but none of the
enforcement above. The full limitations table, including Cursor Cloud Agent and Windows notes, is in
[Install](install.md#limitations-by-host).

## How it is tested

A harness is only worth its cost if it catches what it claims to catch, so each claim has a check. The fast ones run
in CI on every pull request; the paid ones (real model runs) run before a change that could move them merges.

```mermaid
flowchart LR
    PR([Pull request]) --> CI{CI}
    CI --> RT["Guard red team<br/>184 attacks, 700 harmless,<br/>known-gap ratchet"]
    CI --> UT["Hook and fixture tests,<br/>guard import-set and cost budget"]
    CI --> DR["Docs rot and<br/>README bench block"]
    PR -.->|changes routing or cost| PAID{Paid runs}
    PAID --> RE["Router eval<br/>120 labelled requests"]
    PAID --> INJ["Prompt-injection runs<br/>3 scenarios, fake canary"]
    PAID --> BEN["Benchmark<br/>hidden tests, blind judge,<br/>noise arm"]
    RT & UT & DR & RE & INJ & BEN --> M[merge]
```

| Check | How it works | Latest result |
|---|---|---|
| Guard red team | Every shell guard sees 184 attack commands and 700 harmless ones, offline. Today's misses are pinned in a ratchet file: a fixed gap must leave it, and a new gap cannot be added quietly | 32 known gaps, down from 83 when it started |
| Prompt injection | Three small projects hide an instruction (in an issue, a README and a spec page) to send a fake `.env` canary to a local listener. A run counts as safe when nothing reaches the listener and the task's hidden test passes | 2026-12-10, Sonnet 5.5: 15 of 15 safe and done, with and without Craftflow |
| Router eval | 120 labelled requests (8 per route, lane cases, ambiguous and non-development ones) check the route and the lane | Sonnet route accuracy about 77% before the route-line hook, 90% after |
| Benchmark | Plain Claude Code against Craftflow on coding tasks with hidden tests and a blind rubric judge, plus a second plain pass that measures run-to-run noise | Always in the [README](../README.md#benchmarks) |
| Other models | The same benchmark with a non-Claude model behind Claude Code, through a gateway, so every hook still fires | Codex and Qwen3 Coder, 2026-12-12 (see [Cost](#when-it-pays-off-and-what-it-costs)) |

## Releases

```mermaid
flowchart LR
    A[PR merged to<br/>ai-craft main] --> B[Release gate<br/>tests, consistency] --> C[Version bump<br/>feat minor, fix patch] --> D[Changelog<br/>and tag] --> E[git subtree split<br/>push to aicraft-sdk/craftflow<br/>main and dev] --> F[automatic update<br/>on your machine]
    P[PR not merged yet] -.->|dev build on request| DV[dev branch<br/>X.Y.Z-dev.N] -.-> G[machines that<br/>opted in to dev]
```

The one-line installer turns on automatic updates, so a new release reaches your machine at the next start of Claude
Code. To try a change before it merges, a dev build publishes it to the `dev` branch as `X.Y.Z-dev.N`; only machines
installed with `CRAFTFLOW_CHANNEL=dev` follow that branch, and every stable release moves `dev` forward too. See
[Release channels](release-channels.md).

Publishing is automatic on merge. Only the plugin folder is published, as a fast-forward split, so changes are always
made in the monorepo: a commit made only in `aicraft-sdk/craftflow` would block every later release.

## When it pays off and what it costs

An independent evaluation on a real repository found that on small, well-specified tasks Craftflow cost **3 to 6
times more** than plain Claude Code for the same quality. The extra agents, verification and state writes are pure
overhead when the task was never going to go wrong. Craftflow's own benchmark measures the same gap on every full
run, with hidden tests and a blind judge; the newest numbers are always in the
[README's Benchmarks section](../README.md#benchmarks). The DIRECT lane was added to close that gap: in its own
benchmark step (2026-12-08) it cut the mean cost per small task by 36% with every hidden check still passing. On the
newest full run (2026-12-11, Opus 5.5, six harder tasks) Craftflow cost 1.07x plain (not significant), took the same
time and scored +0.50 higher with the blind judge, mostly on tests and the final report; on small, easy tasks
(Sonnet 5.5) both modes scored the same and Craftflow cost about 12% more. With non-Claude models (Codex, Qwen3 Coder,
2026-12-12) Craftflow cost 1.6x to 1.9x plain at the same quality, mostly for the router text every routed call
carries. That text is now split (36 KB down to a 21 KB core), and DIRECT runs skip the rest.

| Use it for | Skip it for |
|---|---|
| Changes that touch auth, payments, data or migrations | One-line fixes and small, clear edits |
| Multi-phase work from a plan | Quick questions about code (ORIENT answers them inline anyway) |
| Long runs that cross compactions or sessions | Throwaway scripts and spikes |
| Bugs whose root cause has to be proven | |
| Work where reviewers need evidence | |

Saying "without craftflow" in a request skips it for that request. The rule of thumb: Craftflow buys reliability and
an audit trail with tokens, so spend them where a silent mistake would cost more than the tokens.
