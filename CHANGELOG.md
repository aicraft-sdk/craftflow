# Changelog

All notable changes to the craftflow plugin are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Releases are produced automatically by `.github/workflows/publish-craftflow-plugin.yml`.
Do not hand-edit released sections.

## [1.75.0] - 2026-12-22

### Features

- Cursor side of opt-in model profiles (#209)

## [1.74.0] - 2026-12-22

### Features

- document standalone commands; map, corrections, handoff-package on Cursor (#207)

## [1.73.0] - 2026-12-21

### Features

- opt-in model profiles in models.json (#208)

## [1.72.0] - 2026-12-21

### Features

- /craftflow:map interactive architecture page (#206)

## [1.71.0] - 2026-12-21

### Features

- SECURITY_CONTEXT.md trust-boundary file, scaffolded by ai-first-setup and read by the reviewer (#205)

### Documentation

- feature index and site list the test guard, stop-verify per project and the Cursor small-change lane (#204)

## [1.70.0] - 2026-12-18

### Features

- testing guidance and per-project stop-verify (agent-testing article gaps 2-9) (#200)

## [1.69.0] - 2026-12-18

### Features

- test guard, existing tests are never changed without asking (#198)
- opt-in hard budgets (cost, turns, subagents, wall time) (#191)
- count finished DIRECT-lane turns toward Stage B (ADR-0093 amendment) (#192)
- corrections quality.md command (slice C) and detector tuning (#187)

### Fixes

- seed empty project memory so the router stops writing it (#195)
- don't cap the plugin's own skill prose in the big-output guard (#193)

### Performance

- load less Cursor router per task (#188)

### Documentation

- follow the GitHub rename volkz to david-delacruz
- author url follows the GitHub rename to david-delacruz
- move internal research out of the public mirror, add CONTRIBUTING and SECURITY, README badges, author url
- add root LICENSE and point marketplace homepage at the public repo

### Chores

- CODEOWNERS and manifest contact follow the GitHub rename

## [1.68.0] - 2026-12-17

### Features

- learn rules from corrections, slices A and B (#185)
- judge Stage B returns with no workflow artifact as session workflows (ADR-0093) (#186)
- long-run and resume eval harness (#183)
- log shadow rows for agent returns with no workflow artifact (#181)

### Fixes

- cut subagent tool errors and git-status noise in reports (#184)

### CI

- run most test jobs on the Mac runners (#180)

## [1.67.1] - 2026-12-16

### Fixes

- stop the mirror's code-health check going red on releases (#179)

## [1.67.0] - 2026-12-16

### Features

- /craftflow:trace works in Cursor (#178)

## [1.66.0] - 2026-12-16

### Features

- /craftflow:trace writes each session's decisions and reasons to a file (#177)

### Fixes

- PowerShell translator stops false-denying comments in blocks and Python in here-strings (#176)

## [1.65.0] - 2026-12-15

### Features

- let agents use the PowerShell tool next to Bash (#174)
- check PowerShell tool calls with the Bash guards (#169)

## [1.64.0] - 2026-12-14

### Features

- compaction journal (state block after compaction, prompt recall) (#160)

## [1.63.0] - 2026-12-14

### Features

- big-output guard, network-call pin, hook fail-open audit (#158)

### Documentation

- refresh README, docs and diagrams for v1.62.2 (#157)

## [1.62.2] - 2026-12-14

### Fixes

- flaky QA-guard timing check; restore the guard's lean disengaged path (#156)

### Documentation

- craftflow cost-cut bench results (Codex, Qwen, Sonnet routing) + non-Claude cost note (#155)

### Other

- cut per-call cost (router core 36 KB -> 21 KB, enforced kernel read, drift notice, bench connectors) (#154)

## [1.62.1] - 2026-12-12

### Fixes

- don't let the route line end the turn (#152)

## [1.62.0] - 2026-12-12

### Features

- specs by reference, diff risk check, resume test (ADR-0090)

### Refactoring

- keep only specs by reference in ADR-0090

### Documentation

- phase 3c baseline (Opus hard set, Sonnet easy set, noise arm) (#149)

### Chores

- David signs ADR-0090 and its five rows
- H15 budget raises for ADR-0090 inside the ADR-0074 envelope

## [1.61.0] - 2026-12-11

### Features

- route line required + hook (ADR-0089); bench replay tasks r1-r6 (plan 3a) (#148)

## [1.60.0] - 2026-12-11

### Features

- run evals on non-Claude models through a gateway (#147)

### Documentation

- eval results + perf fix for the shell-unwrap timing regression (#146)

### Tests

- live injection scenarios and router eval (plan PRs 1d + 2a) (#145)

## [1.59.1] - 2026-12-10

### Fixes

- guards check commands hidden in $(...), sh -c, eval and subshells (#144)

## [1.59.0] - 2026-12-10

### Features

- dev pre-release channel (#143)

### Tests

- guard red team with a ratchet, plus a fail-open counter (#142)

## [1.58.2] - 2026-12-10

### Fixes

- Cursor adapter fills the payload cwd for the Bash guards (#140)

## [1.58.1] - 2026-12-10

### Fixes

- one hook source on Cursor, the self-updating Claude Code plugin (#139)
- Cursor adapter maps StrReplace before the --tool filter (#138)

## [1.58.0] - 2026-12-10

### Features

- one-line install with auto-update for Claude Code and Grok Build (#137)

## [1.57.0] - 2026-12-10

### Features

- Cursor/Grok Build test harness and Grok guard support (#136)

## [1.56.0] - 2026-12-09

### Features

- per-role model and effort settings that survive updates
- lean step 5 slice 1, distill gates leave the BUILD start set

### Documentation

- copy-paste prompt that lets an agent install Craftflow
- README benchmark always shows the latest full run
- Cursor hook count 26, {CF} link and stop-resume hook, agent effort

### Tests

- run model-override tests without pytest, drop new suppressions
- point the A7b doubt test at distill-gates.md
- retarget the distill-gate hook unit pins to distill-gates.md

### CI

- run the slowest jobs on the VPS runners

### Other

- lean step 5 slice 1, distill gates to a stage file

## [1.55.1] - 2026-12-09

### Fixes

- keep the Conductor workspace-copy path; import the stop hook without a suppression
- Cursor host gaps from the second Cursor Cloud Agent report

### Tests

- hook unit test expects the {CF} skill-author path
- classify test_cursor_host_gaps::test_paths in the router test anchors

## [1.55.0] - 2026-12-09

### Features

- guard skill-injected shell commands; rubric judge for the bench
- set agent effort through the host setting, not prose

### Fixes

- safe-shell guard keeps text after the last data heredoc
- keep PreSkillShellCommand out of the typed HookEventName subset
- calibrate the judge against reference plus tests, relative bar
- plan_commit reads a heredoc's consumer from its own command
- stop false guard denials on quoted heredocs and the Windows scratchpad

### Documentation

- install guide per host, feature index with diagrams, refresh stale docs
- regenerate architecture graph for the PreSkillShellCommand hook

### Tests

- anchor the Cursor exempt-skills docs check on the rewritten docs/craftflow.md
- strict-shape case for the heredoc tail rule from #128

### CI

- add capped VPS runners and let jobs run on NAS or VPS (#129)

## [1.54.0] - 2026-12-09

### Features

- unattended runs retry a failed phase once, then stop

## [1.53.0] - 2026-12-09

### Features

- DIRECT lane runs small, clear tasks inline

### Fixes

- Cursor router points at route-direct.md

### Documentation

- sign the H12 read-map row for route-direct.md

### Chores

- raise cursor-router prose baseline for the DIRECT pointer
- H12 budget and baseline edits (DIRECT lane, ADR-0074 envelope)

## [1.52.1] - 2026-12-09

### Fixes

- Cursor rule names the router file once, so repo-conductor can rewrite it
- Cursor workflows close after a verifier retry, a denied memory write or a compact

### Tests

- classify the new Cursor workflow-close tests in the router test anchors

## [1.52.0] - 2026-12-08

### Features

- per-session cost meter and lean-harness regression benchmark

### Fixes

- shell guard stops denying file writes and commit messages

### Documentation

- add How Craftflow works and refresh READMEs for Claude Code and Cursor (#120)

## [1.51.1] - 2026-12-08

### Fixes

- staged check flags only newly added junk, not tracked files
- take test and build commands from the repo, never commit junk

### Tests

- stop git auto-maintenance in the live driver's seed repo

## [1.51.0] - 2026-12-07

### Features

- TRIAGE workflow machine, Stage A and Stage B shadow (T3)

## [1.50.0] - 2026-12-07

### Features

- TRIAGE route goes live (T2 of the TRIAGE revival)
- add the triage-agent core, dormant (TRIAGE T1)
- judge QA workflows in Stage B shadow mode, and rejudge unmodeled rows

### Fixes

- drop the suppression comments the triage port brought in

### Tests

- LV-TRIAGE is no longer pending in the LV-QA harness test
- LV-TRIAGE seeds CLAUDE.md and reads async hand-backs

### Chores

- T2 budget and baseline edits (H7, ADR-0074 envelope)
- T1 budget and baseline edits (H7, ADR-0074 envelope)

## [1.49.0] - 2026-12-06

### Features

- QA route asks nothing on a non-interactive host
- QA workflow machines (Stage A) and the two QA policy keys
- QA route goes live
- add the QA execute and bug-handoff law and the happy-path replay (dormant)
- add the qa-executor agent and its contract validator

### Fixes

- --record also persists qa.bug_candidates, and records the verdict and rationale only
- hold the qa-execute task open until the executor contract is recorded
- QA on a headless host does not stop to weigh the repo size or ask QA versus BUILD
- the executor's report Verdict line is the STATUS word alone
- QA executor record goes through the validator, topology is no human prerequisite on a headless host
- QA executor exit_code is the command under test's, negative-test PASS rows allowed
- executor template teaches the verdict pairings, QA law forbids the route question and fixes the approval event shape
- QA law replaces a phase's candidates, ends headless runs at every halting gate, names block-style YAML and the report fallback
- qa-executor validator ties the verdict fields to STATUS, compares scenario ids with the plan and reads placeholders only in prose
- pilot parser checks indented contracts and rejects flow mappings, bare block scalars and dropped list keys
- QA law tells the router to read its tool list before asking
- QA law persists validated candidates once, bounds retries and grants, and stops headless gates
- qa-executor validator proves the report, the plan coverage and the PASS conjunction

### Documentation

- accept ADR-0086 and approve the H11 baselines (delegated by David)

### Tests

- orphan-kill check counts a killed, unreaped grandchild as dead
- LV-QA judge reads the background executor's hand-back
- keep the hook unit test file within its line baseline
- count the QA Memory Update pointer site
- LV-QA process waits for background subagents
- LV-QA judge requires a scenario to have run, rejects BLOCKED and re-validates the executor contract from the transcript
- LV-QA no longer seeds a headless hint in the project CLAUDE.md
- move the parser hardening tests to their own file to keep the pilot test under the line cap
- LV-QA judge checks the executor result, the report content and the whole tree
- LV-QA seeds a headless project CLAUDE.md and ignores bytecode
- add the LV-QA and LV-QA-ROUTE live probes

### Chores

- point the unsigned H11 envelope rows at the rebased commit and fix the QA start total
- record the H11 router budget raises (unsigned)

## [1.48.1] - 2026-12-04

### Fixes

- short install paths, faster self-check, status --help, local Cursor install

### Documentation

- add draft ship policies for ai-craft and craftflow

### Tests

- classify the install-cursor rule-copy test as not router-reading

## [1.48.0] - 2026-12-04

### Features

- role profiles loaded every session and after compaction

### Fixes

- order and classify the profile hook for the wiring and anchor checks; shorten its skill description

### Tests

- keep the nudge wiring test within its file-size baseline

### Chores

- raise the skill-descriptions budget for the profile skill (H92, ADR-0074)

## [1.47.0] - 2026-12-04

### Features

- enforce the QA isolation guard on Claude Code and Cursor
- add the QA isolation guard core

### Fixes

- close the second round of QA guard bypasses
- close QA guard bypasses from the H10 hunt

### Tests

- scale the QA guard large-command timing check by the CI timing budget
- add the LV-GUARD live probe

### Chores

- regenerate the architecture graph for the QA guard hook registrations

## [1.46.0] - 2026-12-02

### Features

- add the QA harness dispatcher rows, scaffold lines and re-qa-build carve-out (dormant)
- add the QA harness build and review law with the two-axis review (dormant)
- add the QA grants, grant gate and preflight law (dormant)
- add the qa-harness-builder agent and its contract validator

### Fixes

- close the H9 re-hunt residuals
- pin the QA replay caps to the law, share the dispatcher row splitter and define the repeated grant request
- tighten the QA harness validator (PASS proof fields, floor-met PROOF_STATUS, REPO_CURRENCY rows, FAIL blocking)

### Tests

- split dispatcher cells outside backticks and resolve remfix rows by kind and origin

### Chores

- add the ADR-0074 H9 envelope rows

## [1.45.0] - 2026-12-01

### Features

- add QA research and plan law (dormant)
- add the QA plan section and sweep gates
- add the qa-researcher agent and its contract validator
- add the qa-strategy skill and QA plan templates
- add the QA topology record core and CLI

### Fixes

- never replace an unreadable topology record, report unhashed fingerprints, and state the new qa-researcher contract rules
- tighten the qa-researcher contract rules (blank entries, BLOCKING, partial coverage, incomplete surface)
- keep the QA plan gates inside exit 0/2, surface refused secret lines, and fail closed on unreadable topology files
- keep the QA replay registered in every plugin-copy test and add no lint suppressions
- keep the upstream name to the pinned marker line in the new QA files

### Documentation

- sign the H8 qa-plan read-map widening row (delegated by David)

### Tests

- load the agent model pins from JSON

### Chores

- add the ADR-0074 H8 envelope rows

## [1.44.0] - 2026-11-24

### Features

- flag prompts repeated across sessions as skill candidates
- list constraint comments a diff adds and the check each could become

## [1.43.0] - 2026-11-24

### Features

- agent-native-repo skill for repos shared by many agents (#5)

### Chores

- raise the skill-descriptions budget for agent-native-repo (#6)

## [1.42.1] - 2026-11-24

### Fixes

- read the agent's final text from its transcript when SubagentStop sends an empty message

### CI

- give every NAS job a current git, like GitHub-hosted runners
- keep craftflow checks on the distro git and scale release-gate caps on the NAS
- run the NAS runner as non-root and scale timing budgets on slow CPUs
- run all workflows on the NAS self-hosted runner

## [1.42.0] - 2026-11-23

### Features

- Stage B tolerates a 0.5% divergence rate and counts backfilled rows

## [1.41.0] - 2026-11-23

### Features

- mistake-to-rule proposals in the failure digest
- read-only provenance-and-prune report

### Tests

- behavior evals for TDD, debugging, review and verification

## [1.40.0] - 2026-11-23

### Features

- match proof to claim, walk an ordered edge-case pass, name test oracles
- report Stage B divergence measures and a backfill dry run

### Fixes

- keep the memory-store grant within the suppression ratchet
- let Edit/Write reach the cloud harness memory store (ADR-0084)

## [1.39.1] - 2026-11-22

### Fixes

- avoid negative Path.parents index on Python 3.9
- import the release gate cleanly from installed plugin copies

### Tests

- move release gate test imports to the top

## [1.39.0] - 2026-11-21

### Features

- review standard BUILD phases on two isolated axes (ADR-0081)
- P8 Stage B machine shadow mode; sign ADR-0080 and SPEC-0037
- model the workflows as JSON state machines (Stage A, no behavior change)
- ratchet always-loaded prose and audit it for repeats
- give plan rules check levels and run only the tests a phase cites
- judge review on separate Spec and Standards axes
- give the frontend critique a built-in UI tells detector
- make DEBUG build a red feedback loop before any hypothesis
- bite-check new and changed tests in the integration verifier
- add a test-value gate to TDD and the builder contract

### Fixes

- renumber the state machine and two-axis ADRs to 0082 and 0083
- name the bite-check script path the way agents do and give a manual fallback

### Tests

- keep test_router_context_impact.py at its file-size baseline

### Chores

- stop tracking two __pycache__ .pyc files

## [1.38.1] - 2026-11-19

### Fixes

- add no new lint suppressions for the fcntl compat imports
- make hook scripts and the SessionStart self-check work on Windows

### Tests

- keep the three grandfathered files at their file-size baselines
- keep the ratchets green after the Windows fcntl/self-check fix

## [1.38.0] - 2026-11-19

### Features

- check guardrail references and prove proposed arch-lint rules
- make code-health checks enforceable (#1)

### Documentation

- sign the ADR-0077 policy-map rows and accept ADR-0077
- date the draft policy-map rows' Evidence cell
- draft ADR-0077 and the policy-map rows for the code-health blocking mode

## [1.37.0] - 2026-11-06

### Features

- add untangle-codebase skill
- add tangle prevention rules and review checks

### Fixes

- carry untangle opt-in answers into the plan handoff
- classify untangle contract tests in router-test-anchors

### Refactoring

- drop the CODEBASE-HEALTH stub hook from the untangle contract

### Tests

- content contract for untangle-codebase and tangle rules (red)

### Chores

- record the ADR-0076 description budget draw for untangle-codebase

## [1.36.0] - 2026-11-06

### Features

- add the CODEBASE-HEALTH route

### Fixes

- make the CODEBASE-HEALTH replay treat every reply after the pick as a grill answer and name the no-question-asked case
- make the replay re-ask a neither-number-nor-None reply and decline a fresh unrelated request in the Cursor gate row
- align the scanner validator with the route law, add a replay parity check, and gate the report reply on JUST_GO
- continue past the report under JUST_GO, require the workflow uuid for scanner validation, and close the judge gaps
- constrain the scanner report path and harden the CODEBASE-HEALTH judge, replay and contract checks

### Tests

- accept an absolute in-project report path in the LV-CH open-call check

### Chores

- add the ADR-0074 H6 envelope rows

## [1.35.0] - 2026-11-05

### Features

- add the advisory and auto-handoff law
- mint linked child workflows for handoffs
- diff review agents against the recorded BASE
- add the BASE review package
- add the ORIENT route live driver and announce rule
- write the ORIENT route law and point the kernel, Cursor and README at it
- accept the new workflow types and refuse an unguardable QA mint
- route by primary deliverable, finalize the metadata tokens and stub the harvest route files
- add signed behavior change rows to the rule inventory
- model the primary-deliverable routing law and feed Jev from it
- add the docs-rot ratchet with a seeded baseline
- add the release gate runner

### Fixes

- take over stale handoff claims atomically and roll back on any interruption
- make the handoff mint race-safe, derive the host from the parent, and validate its inputs
- keep HEAD~1 out of the BASE fallback wording and fold the agent pins
- define the BASE placeholder, harden the review package and the fallback wording
- keep the TaskCreate( and Task( bans absolute in the route replay checker
- make the ORIENT live proof non-vacuous and tighten the route replay checker
- refuse a re-signature of ADR-0074 from the repo history alone, so a stale origin cannot launder decided_at_sha
- make the routing model end the lead clause only where R1 says (no newline), pin the multi-line DEBUG case and drop the newline flip
- make the routing model follow R4 (DEBUG beats QA) and end the lead clause at ! ? and newline
- read ADR status from the front matter block only and classify the sbc cases in the test anchors
- bind the ADR-0074 signature to the blob at decided_at_sha and tell a missing origin file from a git failure
- harden signed behavior change rows before signature
- stop the release cleanly when no bump is due

### Documentation

- David signs ADR-0074 and the 33 H2 signed-behavior cells
- draft the H2 policy rows and ADR-0074 for signature
- limit the release gate guarantee to post-gate refs
- document the release gate
- attribute cc10x (MIT) in NOTICE

### Tests

- count every tamper row before checking the BASE form
- pin the BASE command forms, not the placeholder, and harden the package diff calls
- pin every ORIENT route section and refuse plain-English hand-offs in the route replay checker
- replay the ORIENT route, pin PP-3 and list the checker in the release gate
- freeze a signed envelope against re-accept laundering and check envelope raises for ancestor at_sha and a consumed row
- read the origin budget through git_show_state so a git failure is a skip, not a first introduction
- derive the signature simulation's pending draft so it holds before and after the real signature
- simulate the ADR-0074 signature in a scratch repo and read the ADR from the git top level
- bind the ADR-0074 envelope signature to its content
- bound router growth by the ADR-0074 envelope
- check the release gate guard on the parsed workflow
- allowlist the release gate step shape and ban status-function bypasses
- guard the release gate step against continue-on-error and early exit

### CI

- install PyYAML before the fixture suite in CI
- run the release gate on PRs
- gate the plugin release on the release gate
- shard the fixture suite across two release gate steps

### Chores

- add the ADR-0074 H5 envelope rows
- add the ADR-0074 H4 envelope rows
- apply the H3 envelope rows
- apply the signed ADR-0074 envelope to the router budget

## [1.34.1] - 2026-10-24

### Fixes

- retry the selfcheck policy validation once and report a double timeout as unconfirmed, not invalid

## [1.34.0] - 2026-10-23

### Features

- let the impact report state how the human-verification cells were captured and the HV-3/4/5 outcomes
- mark impact report DRAFT until the HV cells are filled
- router context cut live lane LV-1..LV-5
- router context impact report script

### Fixes

- HV-4 gate matches the word PASS, notes reject control and format characters; reword SC-010 and disclose post-signature prose edits
- impact report needs an HV-4 PASS for the LV-3 limitation; LV-3 limitation needs a provably absent tool
- impact report status line no longer claims the cells were typed from /context
- live LV-3 treats a host-refused call to an unoffered EnterPlanMode as the not-offered limitation
- live driver LV-3 requires a real session, Class A needs a passing load probe
- impact report gates Status on the LV lane, rejects zero HV, fail-closed baseline and exit codes

### Refactoring

- delete the EnterPlanMode prose rules after the HV-4 live deny proof

### Documentation

- reword P13 acceptance to the disclosed evidence and put the signed P13 notes in past tense
- sign P13 rows and projection revision

### Tests

- pin the effective-versus-guaranteed gap to the two EnterPlanMode delete rows

### Chores

- re-stamp router-budget measured_at_sha to the P13 commit

## [1.33.5] - 2026-10-21

### Fixes

- pin enforce true, anchor shared-pointer needles on the tag, name skills/_shared in the kernel header

### Refactoring

- policy-mapped deletions, rationale relocation, enforce P2C router budget caps

### Documentation

- sign P12 rows and projection revision
- state the P2C confirmation depends on the narrower router description; note the header and needle changes

### Tests

- key the enforce ratchet on phase order and require projection revisions to name merged phases

### Chores

- re-stamp router-budget measured_at_sha to the P12 remediation commit
- re-stamp router-budget measured_at_sha to the P12 commit

## [1.33.4] - 2026-10-20

### Fixes

- P11 remediation 3, step 1a rows keep the branch-context check once signed, distill section pinned to the end of verify-dispatch.md, DEBUG named in the Skill-Distill closing sentence
- P11 remediation 2, pinned distill gate shapes block by block, DEBUG joins the Skill-Distill Gate wording, narrower documentation-only classifier exemption
- P11 remediation, qualified bake-off references, distill gate shapes for fast_path BUILD and DEBUG, Cursor Read() pointers, Future Third Router rebaseline

### Refactoring

- split shared router protocol and per-workflow references; update cursor-router pointers

### Documentation

- sign P11 rows and projection revision

### Tests

- re-pin the hand-derived reach and signing-burden figures after the P11 rows

### Chores

- re-stamp router-budget measured_at_sha to the P11 remediation 3 commit
- re-stamp router-budget measured_at_sha to the P11 remediation 2 commit
- re-stamp router-budget measured_at_sha to the P11 remediation commit
- re-stamp router-budget measured_at_sha to the P11 commit

## [1.33.3] - 2026-10-20

### Fixes

- P10 remediation, doubt cycle 2: content pins for the moved fragments, structured agent results pointer, five re-opened signed rows
- P10 remediation, pointer rows for the two split fences, stale-pointer xref rows, regenerated cut plan, projection, budget and ADR notes
- P10 remediation, section 5 resume pointer and the shared NO_REPO_FOUND unit back to verbatim
- P10 remediation, kernel trigger sentences, scope-marker grep, research step 5a for DEBUG, stale moved-section pointers and hardened wiring tests

### Refactoring

- router kernel with stage-gated resume, post-agent, verify-dispatch and workflow-start references

### Documentation

- sign P10 rows and projection revision
- point the step 5a workspace-walk references at memory-load-workspace.md

### Chores

- re-stamp router-budget measured_at_sha to the P10 doubt cycle 2 remediation commit
- re-stamp router-budget measured_at_sha to the P10 remediation commit
- re-stamp router-budget measured_at_sha to the P10 commit

## [1.33.2] - 2026-10-17

### Fixes

- P9 remediation, retarget remaining section 13 references in anchors and hooks README
- P9 remediation, retarget section 13 references and add task-tool fallback call-site pointers

### Refactoring

- single-copy Memory Update instructions and Task*-tool fallback reference

### Documentation

- sign P9 rows, manual-review entries and projection revision

### Chores

- re-stamp router-budget measured_at_sha to the P9 remediation commit

## [1.33.1] - 2026-10-17

### Fixes

- P8 post-signature fixes
- pin worktree.md resume trigger and hedge absent-worktree message
- P8 remediation: finalize gates an absent worktree with nothing merged, worktree.md covers every non-success result, Safety paragraph keeps its own signed rows
- worktree_finalize completes a prunable-but-missing worktree

### Refactoring

- router delegates worktree merge/cleanup to craftflow_worktree_finalize.py

### Chores

- re-stamp router-budget measured_at_sha to the P8 doubt-advisory commit
- re-stamp router-budget measured_at_sha to the P8 remediation commit

## [1.33.0] - 2026-10-16

### Features

- craftflow_worktree_finalize.py composes lock-staleness and copy-fallback (unwired)

### Fixes

- worktree_finalize gates untracked work under showUntrackedFiles=no, recovers an already-merged resume and gates an invalid worktree_path
- worktree_finalize releases the lock once, persists before release, never discards uncommitted worktree edits

## [1.32.0] - 2026-10-16

### Features

- policy-backed loop-cap gate_check at existing decision points

### Fixes

- plan-review gate_check guard covers cap-reached, proceed and advance after the increment
- gate_check REM-FIX r1 - plan-review call carries --wf/--project-root, doubt advance is unconditional, event records reason and policy_status, bounded --cycle/--pass

### Documentation

- sign P6 Rewrites rows and projection revision

### Tests

- B4 sentinel counts signed rewrites as reworded occurrences

## [1.31.0] - 2026-10-15

### Features

- policy-enforced EnterPlanMode, plan-artifact commit and worktree-merge clean-tree guards

### Fixes

- linear heredoc pre-pass, raw-text fail-closed, live heredoc bodies, fake heredocs in arithmetic, memoised redirect set
- bound per-run policy work, key fail-closed on command words, comment and heredoc aware lexing
- bound the policy pass and fail closed on exhaustion (linear parsing, quoted operators, group heads, exported git vars)
- policy guards cycle 2 (parsed dry-run, git-dir ownership, subshell scoping, wrapper coverage, probe budget reserve)
- harden policy guards (glob-collapse crash, wrappers, retargeted repos, merge ref forms, pathspec magic, probe budget)

### Documentation

- sign policy-map row f41d16afa416 (plan_commit) with live probe evidence

### Tests

- regenerate router projection and record revision for signed plan_commit row; scratch copies carry scripts and tests

## [1.30.0] - 2026-10-14

### Features

- fail-closed policy.json loader, selfcheck policy/version lines, policy_loaded telemetry

### Fixes

- policy loader avoids getattr so the conductor import-closure extractor accepts it
- policy loader reads only regular files, sha sentinel for unreadable, real log-failure test
- policy loader is total (RecursionError, unreadable dir), hooklib stub catches Exception, mint stamps error state

## [1.29.1] - 2026-10-14

### Fixes

- P3 review findings

### Performance

- one-line skill descriptions

### Tests

- p2c_in_merged_phases checks the prefix so later phases can append

### Chores

- record P2C in router-budget merged_phases

## [1.29.0] - 2026-10-13

### Features

- record P2C decision — D17-A, REACH-B, enforced caps at the guaranteed tier
- reference read map table, router read-set measurer, cut-plan projection and ratcheting budget test

### Fixes

- Linux parity for hook suite and fixtures, drop the CI failure allowlist
- disjoint reach buckets and honest signing burden, D17-B waiver, covered-first tie-break, reach_amendment decision record, amendment line rule, residue disclosure (P2 REM-FIX 4)
- per-pair happy-path coverage and signing burden, effective excludes infeasible rows, full-plan computed fits, amendment sha lineage, REACH-A penalty disclosure (P2 REM-FIX 3)
- computed fits_enforced_caps, validated amendments, cut-plan revision gate, bake-off split, D17 feasibility tag, reach-feasibility and happy-path disclosure (P2 REM-FIX 2)
- strict projector inputs, canonical condition names, append-only test vs origin, CODEOWNERS for budget fixtures, bias disclosure, table trigger fix and P6 Cycle rows (P2 REM-FIX 1)
- branch context for every unit kind, block-scalar whitespace strictness, CODEOWNERS for corpus/util (P0 REM-FIX 7)
- branch-context occurrence identity, strict frontmatter validation, applicability quote rule, guarded-token and bigram checks; document the semantic limit (P0 REM-FIX 6)
- group retention, pointer section content and two-way negation guard in the rule-inventory relation checks (P0 REM-FIX 5)
- reach on all rewrite kinds, body-only overlap, group/section-move rows, human signing policy and lock commit check (P0 REM-FIX 4)
- close doubt-verify gaps -- reachability, read-map pinning, baseline lock, structural units, frontmatter and reviewer signing (P0 REM-FIX 3)
- close re-hunt gaps in narrowing, xref ambiguity, read-map validation and CI count pinning (P0 REM-FIX 2)
- harden rule-inventory and xref tooling against silent false-zero results (P0 REM-FIX 1)

### Tests

- owner cells for P8/P11 moves, section-helper reads for the last find()-sliced tests, P8/P11 drills, harness-audit row; document P1 test-net limits (P1 REM-FIX 5)
- heading-uniqueness invariant, four more relocation drills, drill-runner load robustness, skill-distill pointer owner (P1 REM-FIX 4)
- section-travelling corpus reads, K reclassification with correct owners, rule-inventory rows, guard import markers, relocation drill harness (P1 REM-FIX 3)
- anchors guard enumerates AnnAssign and class methods, requires qualified reasoned exclusions, detects stale rows (P1 REM-FIX 2)
- section-bounded corpus slices, policy-file read, anchors coverage guard and benchmark retarget (P1 REM-FIX 1)
- router doc tests read through the corpus loader; fix stale §6 artifact assertions
- complete the normative allowlist from the doubt-verifier review and regenerate the rule-inventory baseline
- router corpus loader, cross-reference resolver and occurrence-aware rule-inventory baseline

### Chores

- record p2_sha
- record p2_sha
- record p2_sha
- record the P2 REM-FIX 1 commit sha in router-budget.json (projection_p2_equals_measured_head reads it)
- record the P2 commit sha in router-budget.json (projection_p2_equals_measured_head reads it)

## [1.28.0] - 2026-10-08

### Features

- Cursor inspection skills fall back to the Conductor workspace copy (SPEC-0033 FR-002)

### Fixes

- LV-CU5 proves the workspace copy was used; smoke read-only snapshot covers the whole workspace; quote WS_ROOT safely
- anchor Cursor inspection fallback to the workspace root; make LV-CU5 evidence non-vacuous

## [1.27.0] - 2026-10-07

### Features

- retro skill shows recurrence and skill-ledger context; LV-R7 live proof (SPEC-0032 FR-005)
- retro --recurrence shows cross-workflow recurrence and skill-ledger links read-only (SPEC-0032 FR-001..FR-004)

### Tests

- LV-R4 proves all four Cursor skill links (SPEC-0032 FR-006)

## [1.26.0] - 2026-10-07

### Features

- wire status and failure-digest into Cursor (skill links + router-exempt table)

### Fixes

- resolve status/failure-digest scripts skill-relative first (SPEC-0031 FR-003)

### Documentation

- document Cursor support for status and failure-digest

## [1.25.0] - 2026-10-07

### Features

- wire craftflow:retro into Cursor (skill link + router-exempt branch)
- add craftflow:retro skill (read-only, router-exempt)
- add deterministic retro workflow selection (--latest/--list)
- extract all retro friction signals with cited evidence
- add read-only craftflow_retro signal extractor (remfix tracer)

### Fixes

- make LV-R5 script restore survive lost shell state, bash and zsh safe
- forbid speculative causation in retro pruning proposals

### Tests

- add LV-R5 cursor end-to-end human-verify script
- add retro live harness manifest
- assert install-cursor loop links retro

## [1.24.4] - 2026-10-07

### Fixes

- professional README with banner and workflow diagrams

### Documentation

- refresh plugin README with banner, overview diagram and corrected counts

## [1.24.3] - 2026-10-07

### Fixes

- build the stop-gate fixture's fake AWS key at runtime

## [1.24.2] - 2026-10-07

### Performance

- split preloaded agent skills into core + on-demand references (PR 2)
- cut router prompt and memory-load token cost (PR 1)

## [1.24.1] - 2026-10-01

### Fixes

- renumber stop-gate spec/ADR to 0020/0057 and tighten jev seam tests
- harden jev endpoint file read, redirects and URL validation
- remove CRAFTFLOW_JEV_ENDPOINT env override; use user-level loopback-only endpoint file

### Documentation

- document jev endpoint file seam and close env override residual

### Tests

- migrate jev tests and live harnesses off CRAFTFLOW_JEV_ENDPOINT to isolated-home endpoint file

## [1.24.0] - 2026-10-01

### Features

- stop-gate continue ACT wiring
- stop-gate report jev scope and arm CLI
- stop-gate ACT decision core
- router stamps session_id into workflow artifacts

### Fixes

- harden stop-gate ACT hook
- harden stop-gate arm CLI status and writes
- harden stop-gate ACT core
- harden session_id stamping and resume rebind
- stop-gate fast path fails open on unreadable stdin

### Performance

- stop-gate off mode exits before heavy imports

### Documentation

- stop-gate continue ACT docs and disclosures

### Tests

- stop-gate continue ACT live proof

## [1.23.0] - 2026-10-01

### Features

- stop-gate calibration report and offline replay
- stop-gate desktop notification and consent-gated push relay
- stop-gate optional Jev text classification (separate consent, fail-open)
- stop-gate hook in shadow mode (off by default)
- stop-gate taxonomy heuristic, verdict combiner, notify/relay/session math
- stop-gate pure core: settings, artifact facts, hard rules

### Fixes

- stop-gate review remediation (error rows, report join, relay cap, git fail-closed)

### Documentation

- stop-gate shadow mode docs and event contract

### Tests

- live proof and timing for stop-gate shadow mode

## [1.22.0] - 2026-09-30

### Features

- wire /compact line and user override into nudge hook, reset and boundary
- code-generated /compact line bound to the session's active workflow
- context-nudge user override loader and precedence (pure core)

### Fixes

- nudge compact binding liveness, fifo/symlink safety, escape parity, document best-effort session binding
- scope compact binding to the owning session and harden lookup/timing driver

### Documentation

- renumber context-nudge ADR to 0054 (0052/0053 taken on main)
- document /compact line and durable user override for the context nudge

### Tests

- live proof for /compact line + user override; ADR-0052 stays proposed

## [1.21.0] - 2026-09-30

### Features

- allow Edit/Write to the exact session scratchpad directory
- add memory_merge --apply (archive-first, atomic, permit-checked) and memory-file validator

### Fixes

- make --apply archive slug/month validation strict
- restrict heredoc body stripping to a strict whole-command python shape
- close $'..' quote-desync and consumer-shadowing bypasses in heredoc stripping
- treat quoted python heredoc bodies as data in the safe-shell guard
- treat read-only python open() of protected files as a read, soften heuristic-only escalation wording
- anchor guard identity to project root when cwd drifts into .craftflow/state

### Documentation

- prefer memory_merge --apply in memory-finalize instructions and fix contradictory stdout guidance

### Tests

- add doc-contract tests for the memory-finalize --apply instructions

## [1.20.1] - 2026-09-30

### Fixes

- correct registry skill search example and promote exit-code docs

## [1.20.0] - 2026-09-29

### Features

- add component-registry hint to cursor-router

## [1.19.0] - 2026-09-29

### Features

- router phase-boundary context check + context_nudge event contract and docs
- context-nudge --boundary phase checkpoint + relay contract
- context-size nudge UserPromptSubmit hook + compact reset (audit by default)
- context-nudge pure core (classify/decide/config/state)
- last_turn_context_tokens transcript helper for context-size nudge

### Tests

- live proof + timing for context-size nudge; ADR-0051 accepted

## [1.18.0] - 2026-09-29

### Features

- add registry-promote skill

### Documentation

- fix registry-promote layout wording and --kind requirement

## [1.17.0] - 2026-09-29

### Features

- component-registry skill, router hint, finishing Promote option

### Fixes

- let component-builder call ai-craft-registry MCP tools

### Chores

- regenerate architecture graph for component-builder tools
- regenerate architecture graph (adds component-registry; absorbs pre-existing drift)

## [1.16.0] - 2026-09-29

### Features

- pin default agent models (opus x5, sonnet x9)
- model report CLI with transcript backfill and phase-2 rubric
- add model usage report core and estimate price table
- log per-dispatch agent_usage telemetry from SubagentStop
- add pure transcript usage summarizer and contract classifier for subagent telemetry

### Documentation

- document agent_usage log event and verify emitter sync

## [1.15.1] - 2026-09-29

### Reverts

- return github-researcher and web-researcher to model inherit (ADR-0047)

## [1.15.0] - 2026-09-29

### Features

- add trust-boundary, test-integrity, and irreversibility guardrails; add failure-digest skill
- pilot haiku model routing on github-researcher and web-researcher (ADR-0043)

### Documentation

- document risk_gate threshold and hook in READMEs (ADR-0044)

## [1.14.0] - 2026-09-28

### Features

- aggregate risk_gate telemetry in craftflow_jev_report.py
- register PreToolUse risk-gate hook in hooks/hooks.json
- wire craftflow_jev_risk_gate.py main() fail-open hook I/O
- add risk_gate pure builders (state/questions/decide/telemetry)
- add craftflow_jev_risk_gate.py allowlist matcher
- add classify_risk_gate() deterministic baseline
- surface features.riskGate in jev setup --status
- ship riskGate:off in committed jev.json default
- add riskGate feature key to jev config normalizer

### Fixes

- log failed risk-gate telemetry append via log_event (REM-FIX HIGH)
- restore sequential redaction chain, move safe-cut to raw-input pre-pass (REM-FIX cycle 9)
- position-tracked redaction closes multi-match cumulative-shrink leak (REM-FIX cycle 8)
- couple risk_gate's backstop and max_chars cuts, correct timing comment (REM-FIX cycle 7)
- bound _SECRET_FLAG separator and derive margin from full match span
- widen redact_action input window to close 100k-boundary credential leak
- bound redact_action's input size in build_state (REM-FIX cycle 3)
- move risk_gate length cap to post-redaction, close straddling-boundary leak

### Refactoring

- eliminate fixed-cut-point-before-matching architecture in risk_gate redaction

### Tests

- add live risk_gate audit round-trip driver + canary scenario (Phase 6, driver-only)

## [1.13.0] - 2026-09-26

### Features

- add before/after impact benchmark for 3 harness capabilities
- wire feature-backlog register/activate/complete/VCR into PLAN and BUILD
- add feature-backlog register/activate/complete lifecycle script
- wire clean-state-check into BUILD pre-merge and DEBUG memory-finalize
- add clean-state-check script (console.log/debugger + diff plumbing)
- wire arch-lint into BUILD/REVIEW code-reviewer dispatch
- add advisory arch-rules linter (craftflow_arch_lint.py)
- nest planner Router Contract into verdict/rationale
- nest component-builder Router Contract into verdict/rationale
- add schema-validated verdict/rationale contract validator (pilot)
- add per-agent verdict/rationale schema tables for component-builder, planner

### Fixes

- raise specific error for backlog entry missing status field
- reject empty/null id on --register, correct exit-code docstring
- normalize persisted feature-backlog file to 0644 permissions
- reject multiple subcommand flags instead of silently collapsing
- dispatch on is-not-None instead of truthiness, reject empty ids
- guard _compute_vcr and text-report loop against malformed list entries
- fail-closed on corrupted feature-backlog instead of silent data loss
- surface special/broken-symlink untracked files, wrap missing git binary as clean GitError
- flush block-comment and line-comment scanners at every file boundary, anchor TODO-ticket regex
- surface nested git repos as skipped, not silently dropped
- tolerate colon-separated TODO ticket style
- flush unterminated block comment at end of scan
- reset block-comment scan state at file boundaries
- harden clean-state-check detection (untracked dirs, debugger ASI, block comments, TODO ticket anchor, py suppression, root-proof test)

### Documentation

- document clean-state-check skipped field, fold into deferred notes
- add harness-self-checks reference file, Arch Lint section
- add before/after impact report for contract schema-validation pilot
- refresh worldclass benchmark snapshot post schema-validation-pilot
- wire pilot contract validator into router post-agent validation

### Tests

- cover feature-backlog VCR N/A case, malformed-JSON recovery, unknown-id exits
- cover clean-state-check TODO/commented-block/eslint-disable cases

## [1.12.0] - 2026-09-26

### Features

- add dual-gate (agreement OR accuracy) promotion to craftflow_jev_report.py

### Fixes

- guard jev replay driver against append-mode data contamination

### Refactoring

- extract _manifest_by_call_id into shared craftflow_jev_report_lib.py

## [1.11.0] - 2026-09-25

### Features

- add jev-on-vs-jev-off A/B comparison report
- add isolated jev replay driver for A/B benchmark corpus
- add jev corpus builder for real-request A/B benchmark

### Fixes

- make default --events path self-documenting when missing in A/B report
- error loudly on missing manifest, disambiguate 0/0 accuracy and invalid-latency from real zeros in A/B report
- resync replay cursor on hook failure, reject partial-parse telemetry rows
- error loudly on missing workflows-dir/invalid limit, add corpus-build summary output

### Tests

- live smoke proof for jev A/B benchmark replay path

## [1.10.0] - 2026-09-25

### Features

- show remediationScope feature+threshold in jev-setup --status
- wire jev-assisted scope call into the 1a-SCOPE router gate (JUST_GO + circuit-breaker guarded)
- report agreement/PROMOTE-HOLD verdict for the remfix_scope jev feature
- add main() CLI shell for jev remfix-scope gate script, fail-closed on persist failure
- add telemetry_row + events.jsonl append (bool-returning) for jev remfix-scope gate
- add pure builders (build_state/build_questions/decide) for jev remfix-scope gate
- add doc-sourced remfix_scope heuristic baseline for jev agreement telemetry
- ship remediationScope:off by default, extend disabled-by-default guard
- add remediationScope feature+threshold to jev config schema

### Fixes

- isolate jev_remfix_scope_roundtrip.py diagnostic log writes to tempdir
- check for an existing matching REM-FIX before creating one in the interrupted jev-auto-decide resume branch
- correlate interrupted jev-auto-decide marker by consumed:true tag, not workflow-wide remfix existence
- avoid duplicate REM-FIX on jev auto-decide, harden structural test, add interrupted-auto-decide resume rule
- escalated-path 1a-SCOPE delegates to Scope resolution instead of duplicating the ask
- catch SystemExit from argparse in jev remfix-scope main(), close audit-mode coverage gap
- pass encoding=utf-8 to remfix_scope drift-guard read_text (matches sibling reads in same file)

### Documentation

- document remediationScope as a shipped Jev feature in README
- document remfix_scope PROMOTE threshold in jev README (Phase 4)

### Tests

- live proof scenario for jev remfix-scope audit round-trip
- structural guard -- jev remfix-scope call site stays isolated to 1a-SCOPE, single file

## [1.9.0] - 2026-09-24

### Features

- jev prompt hint consults the session-scoped auto-detect cache
- add jev auto-detect SessionStart hook (consent ask + session canary)
- add jev-setup --record-consent, --enable/--disable now stamp consent
- add jev session-scoped + cross-session status cache module
- add consent sub-object to jev config schema
- additive budget/failure-reason kwargs on jev client.call()

### Fixes

- gate jev session-cache OR-gate on consent==granted, not declined
- re-check consent live in jev session_is_active OR-gate
- catch and log jev canary notify-delivery failures distinctly
- detect and log jev consent-rollback write that silently no-ops
- roll back jev consent-ask flag when session_context() delivery fails
- close jev consent-ask silent-suppression + timeout margin + cache-merge gaps
- replace assert with checked ValueError for jev consent-status guard
- make jev config writes atomic + validate consent_status at write site
- bound jev session-cache _file_lock() acquisition with a deadline
- serialize jev session-cache read-decide-write per file
- harden jev session cache per silent-failure-hunter findings

### Documentation

- document jev auto-detect consent flow across router/README/skills
- correct comment on canary notify no-rollback rationale

### Tests

- live proof scenario for jev auto-detect consent + session canary
- fix 2 more jev prompt-hint fixtures short-circuited by consent gate

## [1.8.0] - 2026-09-23

### Features

- add jev-setup CLI and guided setup skill
- wire jev prompt hint audit telemetry and advise injection (fail-open)
- add pure roster/state/question/gating/telemetry builders for jev hint
- add stdlib jev client with 4s deadline and file cache
- add deterministic keyword-table port for jev agreement telemetry
- register inert UserPromptSubmit jev hint hook + event contract row
- add jev.json config loader (off by default, fail-open normalize)

### Fixes

- actionable diagnostics, top-level try/except, subprocess timeout in jev live-canary driver
- guard jev report mean/p95 latency against sum-overflow inf
- guard aggregate() raw_line.strip() against MemoryError
- catch MemoryError in _sanitize_json_value's utf-8 encode probe
- catch MemoryError in jev report _read_lines()
- structurally close jev report crash-bug class (OverflowError + UnicodeEncodeError)
- guard jev report sanitizer against nested NaN/Infinity in disagreement fields
- guard jev report aggregate against unhashable feature and non-finite disagreement fields
- close prompt-injection breakout in jev routing-hint block
- whitelist workflow.choice against WORKFLOWS before injection
- consolidate jev client call() into single fail-open handler; stop stale status leak
- guard jev client pre-loop setup against uncaught TypeError
- catch MemoryError/RecursionError in jev client call()
- widen jev client exception handling for mid-response body-read failures

### Documentation

- README + hook inventory docs for optional Jev routing hint
- document jev hint precedence (ERROR keywords always win) in router protocol

### Tests

- jev live canary manifest + bootstrap proof scenarios
- add regression tests for jev routing-hint injection breakout
- add regression test for workflow.choice whitelist
- add run_active wiring tests for jev prompt hint (audit/advise/fail-open)
- add pure roster/state/question/gating/telemetry builder tests for jev hint
- add jev client regression tests for clock failure, hostile log, and stale-status leak
- add regression tests for jev client pre-loop TypeError gap
- add resp.read()/json.loads() exception-gap regression tests
- add mocked-urllib jev client tests (retry budget, secret hygiene, cache)
- add jev heuristic port with markdown parity tests

## [1.7.0] - 2026-09-17

### Features

- append precompact narrative digest on SessionStart(source=compact)
- add hooklib.read_precompact_snapshot() read-side helper
- wire narrative digest into PreCompact snapshot main()
- add bounded narrative-digest extraction to precompact snapshot
- add dual-shape section-entry extraction for precompact digest

### Tests

- import craftflow_sessionstart_context module for direct testing
- add drift-guard for combined PreCompact subprocess timeout budget
- add end-to-end PreCompact hook test for narrative digest

## [1.6.1] - 2026-09-17

### Fixes

- widen _is_protected_skill_promotion_path's except clause for consistency
- guard unguarded memory_finalize_permit_path().resolve() in bash_guard's redirect loop (ADR 0036 site 18)
- close final 3 detector-completeness gaps in all-or-nothing-loop test
- harden all-or-nothing-loop prevention test against 4 blind spots
- close 7 all-or-nothing violation-detection loops + add structural prevention test
- stop one unresolvable workflow JSON from unprotecting its siblings
- stop one unresolvable redirect path from unprotecting its siblings
- stop one unresolvable memory path from unprotecting its siblings
- fail closed on an unresolvable cwd in the Bash destructive guard
- REM-FIX cycle 9 -- close whitespace-tolerance bypass in python alias-detection
- stop over-restricting aliased-but-unused python imports
- REM-FIX cycle 7 — close os.system/subprocess/shutil write-mechanism bypass in unresolvable-cwd detector
- deny Bash writes when the payload cwd cannot be resolved
- resolve import bindings in stdin-read prevention test
- REM-FIX cycle 6 (final) - close remaining unguarded stdin decode crash sites
- REM-FIX cycle 5 - guard load_input() stdin decode crash
- REM-FIX cycle 4 - close _load_blocks() JSON type validation gap
- comprehensive close-out of memory-protect-restore error handling (REM-FIX cycle 3)
- guard restore_file() read_text() against non-UTF-8 crash
- degrade memory-protect-restore instead of crashing on unresolvable PostToolUse target
- deny Edit/Write targets whose path cannot be resolved

### Refactoring

- localize the confinement cwd-resolve guard and fix its log label

### Documentation

- record ADR 0036 guard resolve-crash hardening

## [1.6.0] - 2026-09-16

### Features

- add side-effect-free project_root to the live-workflow lookup chain
- collect workspace members in ai-first-setup provisioning interview
- wire membership-gated workspace-tier memory grant into Edit/Write guard
- add resolve_workspace_memory_paths with symlink-escape hardening
- add continue-past-non-member discover_workspace_root() and workspace_memory_writable()
- add is_workspace_member() multi-segment-capable ownership predicate
- add workspace-config reader and multi-segment-capable member-path validator to hooklib

### Fixes

- decouple project_tier fallback from root_state in protected-path helpers
- anchor memory-write permit check to trusted cwd, not CLAUDE_PROJECT_DIR
- anchor memory-file and workflow-JSON protection to trusted payload cwd
- skip foreign-workflow wf_uuid/phase log lookup when cwd unresolvable
- anchor worktree_path resolution to trusted payload cwd
- close skill-ledger literal drift risk, correct docstring inversion
- anchor skill-ledger and skill-promotion protection to trusted payload cwd
- anchor reliability-gates predicate to trusted payload cwd
- anchor reliability-gates protection to trusted payload cwd
- sweep remaining python3 -c string-interpolation bug in ai-first-setup Step 5
- pass workspace_root/CRAFTFLOW_INSTALL as argv, not interpolated python -c strings
- anchor memory-finalize permit check to cwd, not CLAUDE_PROJECT_DIR
- is_workspace_member() must not log for the ordinary members-key-absent case (M-6)

### Documentation

- record ADR 0035 cwd-identity confinement fix
- record ADR 0033 workspace membership allowlist
- cross-reference workspace membership provisioning and lock router read-side divergence
- document workspace membership boundary and read-side exemption
- land agent-teams-ai borrowable-ideas research

### Tests

- cover B24 symlinked-requesting-path case; document no-outer-catch design choice
- lock NUL-byte and duplicate/self-entry handling for is_workspace_member

### Chores

- land pending workspace changes (metrics dashboard, event-log host tagging, demo guide)

### Other

- docs+test(craftflow): close 2 re-review/re-hunt MEDIUM nits on is_workspace_member() logging discipline

## [1.5.0] - 2026-09-15

### Features

- sync code-generation ladder with upstream ponytail

### Documentation

- add next-steps tracker and craftflow-plugin guardrails summary
- fix stale agent count and script-name references

## [1.4.0] - 2026-08-28

### Features

- add workspace-tier discovery to router memory load (both hosts)
- add workspace-setup skill for workspace-tier memory provisioning
- add craftflow_workspace_init.py for workspace-tier memory provisioning

### Fixes

- close command-injection risk and stale-doc gaps in workspace-setup skill

### Refactoring

- hoist argparse import to top-level in craftflow_workspace_init.py

## [1.3.2] - 2026-08-27

### Fixes

- dispatch housekeeping agents on haiku
- drop duplicate prose report from write-agent output

## [1.3.1] - 2026-08-26

### Fixes

- cap+archive project-tier ## Last Updated / ## Completed

## [1.3.0] - 2026-08-25

### Features

- wire plan-bakeoff-judge into SKILL.md contract/dispatch tables
- PLAN bake-off fan-out, judge dispatch, degraded-candidate tolerance
- PLAN scout-then-qualify branch, stem derivation, N parsing, artifact defaults
- planner supports router-supplied Target Plan File override
- add plan-bakeoff-judge agent and contract overlay

### Fixes

- correct plan-bakeoff-judge field list and step 5b cross-reference

### Documentation

- regenerate architecture graph for plan-bakeoff-judge agent

## [1.2.1] - 2026-08-23

### Fixes

- wire ai-craft repo-root marketplace.json into the version-consistency surface

## [1.2.0] - 2026-08-23

### Features

- version-first staleness check in craftflow:update + release ADR

## [1.1.0] - 2026-08-23

### Features

- heads-up permission-prompt note in cursor-router dispatch template
- dispatch-only CI publish workflow and release live-harness manifest
- version bump writers, CHANGELOG generation, and CLI
- conventional-commit bump classifier (pure core)
- standalone version-consistency gate extracted from harness audit

### Chores

- add version-surface baseline (README line + CHANGELOG)

## [1.0.0] - 2026-06-14

### Added

- Initial tracked release. This section is a baseline marker for the automated
  release pipeline; it does not enumerate the plugin's pre-automation history.
  See `git log -- tools/craftflow-plugin/` for the full record.
