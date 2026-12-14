# Install Craftflow

How to install, check, update and remove Craftflow on each host it supports, and what each host cannot do. For what
Craftflow is and how a request moves through it, read [How Craftflow works](how-it-works.md). For a map of every
feature, read the [feature index](features.md).

**Contents:** [Pick your host](#pick-your-host) · [Requirements](#requirements) · [One-line install](#one-line-install) ·
[Claude Code](#claude-code) · [Grok Build (formerly Cursor)](#grok-build) · [Cursor](#cursor) · [Cursor Cloud Agent and other overlays](#cursor-cloud-agent-and-other-overlays) ·
[Cloud and CI containers](#cloud-and-ci-containers) · [Windows notes](#windows-notes) ·
[Limitations by host](#limitations-by-host) · [Troubleshooting](#troubleshooting)

**Rather have your agent do it?** The [README](../README.md#let-your-agent-install-it) has a copy-paste prompt that
makes Claude Code or Cursor follow this guide for you.

## Pick your host

```mermaid
flowchart TD
    Q{Where does the agent run?}
    Q -->|Claude Code or Grok Build, on your machine| OL[One-line install<br/>install.sh / install.ps1, once per machine]
    Q -->|Older cursor-agent CLI, on your machine| CU[Cursor install<br/>install-cursor.sh, once per project]
    Q -->|Cursor Cloud Agent, or a tool that provisions Cursor for you| OV[Overlay setup<br/>rules and hooks come from the repo]
    Q -->|Cloud or CI container running Claude Code| CI[Container setup<br/>install in the setup script]
    Q -->|Another agent CLI with no Craftflow adapter| HL[Hookless<br/>router text only, no enforcement]
    OL --> V[Check the install]
    CU --> V
    OV --> V
    CI --> V
```

## Requirements

| Need | Claude Code | Cursor |
|---|---|---|
| Host | Claude Code CLI (the desktop app and IDE extensions use the same install). Version 2.1.332 or newer for the skill-shell guard; older versions ignore that one hook and run the rest | Cursor with agent mode |
| Python | Python 3.9 or newer, reachable as `python3` (every hook runs `python3 ...`). Standard library only, nothing to `pip install` | Same |
| Shell | Git for Windows on Windows (see [Windows notes](#windows-notes)) | `bash` to run `install-cursor.sh` (Git Bash or WSL on Windows) |
| Git | Needed for BUILD worktrees and the commit guards | Same |
| Source | Nothing to clone: the plugin installs from the `aicraft-sdk/craftflow` marketplace | A local clone of `aicraft-sdk/craftflow` (the curl-only install skips the skills and hooks) |

## One-line install

For Claude Code and Grok Build. Nothing to clone: the installer uses each host's own plugin marketplace.

```bash
# macOS, Linux, Git Bash on Windows
curl -fsSL https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.sh | bash
```

```powershell
# Windows PowerShell
irm https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.ps1 | iex
```

Both fetch `install.py` and run it with Python 3.9+ (on Windows they skip a Microsoft Store `python` stub). For each
host found on `PATH`:

| Host | What it does |
|---|---|
| Claude Code (`claude`) | Adds the `aicraft-sdk/craftflow` marketplace once, then installs `craftflow@craftflow --scope user` (or updates it). Sets `autoUpdate: true` on the `craftflow` entry of `extraKnownMarketplaces` in `~/.claude/settings.json`, merges the six state-folder permissions of [step 3](#3-allow-the-state-folders), and writes the router block of [step 2](#2-tell-claude-code-to-use-the-router) into `~/.claude/CLAUDE.md` between `<!-- craftflow:begin -->` / `<!-- craftflow:end -->` markers. A block you added by hand is left alone. An invalid `settings.json` is reported and never rewritten; a valid one is backed up to `settings.json.craftflow-backup` first |
| Grok Build (`grok`) | `grok plugin marketplace add aicraft-sdk/craftflow` once, then `grok plugin install craftflow --trust` (or `update`). Grok updates installed plugins at every session start. With no Claude Code on the machine, the router block goes to `~/.grok/rules/craftflow.md`; otherwise Grok reads it from `~/.claude/CLAUDE.md`. Old `install-cursor.sh` copies in `~/.cursor` (the two `.mdc` rules, the four skill folders, `*.stale-backup-*` folders and the `~/.cursor/craftflow` link) are moved to `~/.cursor/craftflow-retired/<time>/`, because Grok would otherwise load the stale skills. Only folders the old script marked as its own move; nothing is deleted. Skipped while `cursor-agent` is still installed |
| Cursor (`~/.cursor` present) | After Claude Code is set up: removes the `craftflow_cursor_adapter.py` entries from `~/.cursor/hooks.json` (backup `hooks.json.craftflow-backup`), because Cursor already runs the plugin's hooks. Other entries stay |

Options, as flags (`| bash -s -- --dry-run`) or environment variables (the only way with `install.ps1`):

| Flag | Variable | Effect |
|---|---|---|
| `--dry-run` | `CRAFTFLOW_DRY_RUN=1` | Print what would change; change nothing |
| `--hosts claude,grok` | `CRAFTFLOW_HOSTS` | Set up only these hosts (default: every one found) |
| `--keep-cursor` | `CRAFTFLOW_KEEP_CURSOR=1` | Leave the old `~/.cursor` copies and hook entries where they are |
| `--clean-project-hooks` | `CRAFTFLOW_CLEAN_PROJECT_HOOKS=1` | Also remove `install-cursor.sh` entries from this project's `.cursor/hooks.json` |
| `--no-router-block` | `CRAFTFLOW_NO_ROUTER_BLOCK=1` | Do not write the router block |
| `--repo owner/repo` | `CRAFTFLOW_MARKETPLACE` | Another marketplace source, for a fork |
| `--channel dev` | `CRAFTFLOW_CHANNEL=dev` | Follow the pre-release `dev` branch instead of `main` (Claude Code only). `--channel stable` switches back. See [Release channels](release-channels.md) |
| | `CRAFTFLOW_REF=<tag>` | Fetch `install.py` from that tag or branch instead of `main` (`dev` on the dev channel) |

Then restart the host. In Grok Build, run `/hooks-trust` once in each project: Grok runs plugin hooks only in trusted
folders. Re-running the installer is safe and also works as a manual update.

**How updates arrive.** Claude Code refreshes a marketplace with `autoUpdate: true` in the background and installs
the new version; a running session keeps the old one until restart. Grok Build checks its marketplaces at each session
start. Run `claude plugin list` or `grok plugin list` to see the version. If a version stays behind, update by hand
([Update](#update)) and report it: Claude Code has had reports of third-party marketplaces not auto-updating.

## Claude Code

The [one-line install](#one-line-install) does steps 1 to 3 for you. By hand:

### 1. Install the plugin

```bash
claude plugin marketplace add aicraft-sdk/craftflow
claude plugin install craftflow@craftflow --scope user
```

`--scope user` makes Craftflow available in every project on the machine. Use `--scope project` to install it for one
repository only.

### 2. Tell Claude Code to use the router

Add this block to `~/.claude/CLAUDE.md` (create the file if it does not exist). For one project only, put it in that
project's `CLAUDE.md` instead.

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

The last line is the one that matters. Without it the router skill is installed but never loads, so nothing changes.

### 3. Allow the state folders

Add these entries to `permissions.allow` in `~/.claude/settings.json`, so Craftflow can write its state without asking
each time:

```json
{
  "permissions": {
    "allow": [
      "Bash(mkdir -p .craftflow)",
      "Bash(mkdir -p .claude/craftflow)",
      "Edit(.craftflow/*)",
      "Write(.craftflow/*)",
      "Edit(.claude/craftflow/*)",
      "Write(.claude/craftflow/*)"
    ]
  }
}
```

Merge them into the existing array if you already have one. Every entry must be a quoted string: one unquoted entry
makes the whole file invalid JSON, Claude Code then ignores it, and the plugin shows as disabled.

### 4. Restart and check

Fully quit Claude Code and start it again, then:

```bash
claude plugin list                          # craftflow@craftflow, enabled
claude plugin details craftflow@craftflow   # the agents, skills and hooks it registered
```

In a session, ask for something small such as "add a test for X". The first line of the answer names a route, for
example `-> BUILD workflow (signals: add)` or `-> DIRECT lane (BUILD, no risk signals)`. `craftflow status` shows the
current workflow. At every session start a self-check imports each hook script and warns if one is broken.

### Update

Automatic when `autoUpdate` is on for the `craftflow` marketplace (the one-line installer sets it; in Claude Code you
can also turn it on under `/plugin`, Marketplaces). By hand:

```bash
claude plugin marketplace update craftflow
claude plugin update craftflow@craftflow
```

Then restart Claude Code: a running session keeps the old version. What changed is in the [changelog](../CHANGELOG.md).

An update replaces the plugin folder, so edits made inside it are lost, including `config/hook-mode.json` and
`config/jev.json` (Jev goes back to off). Settings you want to keep belong in the user-level files under
`~/.claude/craftflow/` (`context-nudge.json`, `stop-gate.json`), which updates never touch. The `craftflow:update`
skill runs a guarded upgrade that keeps local changes.

To choose the model or effort per role (plan, build, review, ...) or per agent, put them in
`~/.claude/craftflow/models.json` (user level) or `<project>/.craftflow/models.json` (project level, wins over the
user file). Both survive updates. Claude Code only: Cursor and other hosts cannot change a subagent's model, so they
ignore the file. Schema and precedence are in the [plugin reference](../plugins/craftflow/README.md#optional-per-role-model-and-effort).

### Remove

```bash
claude plugin uninstall craftflow@craftflow
claude plugin marketplace remove craftflow
```

Then delete the Craftflow block from `CLAUDE.md`. Project state in `.craftflow/` stays until you delete it.

### Try a local checkout

To test a branch of the plugin without publishing it, load the folder for one session:

```bash
claude --plugin-dir /path/to/craftflow/plugins/craftflow
```

## Grok Build

Cursor was renamed Grok Build on 2026-11-30, and its CLI is now `grok`. Use the [one-line install](#one-line-install):
it installs Craftflow as a Grok plugin from the same marketplace, and Grok keeps it current by itself. Checked on grok
2.0.15 against its bundled user guide (`~/.grok/docs/user-guide/`, chapters 09 Plugins and 12 Project Rules).

By hand:

```bash
grok plugin marketplace add aicraft-sdk/craftflow
grok plugin install craftflow --trust
```

1. Grok updates plugins at every session start unless `plugin_auto_update = false` is set. `grok plugin update
   craftflow` updates on demand; `grok inspect` lists the plugin, its skills and hooks.
2. Grok also loads Claude Code plugins from `~/.claude/plugins`. When both are present the higher-priority copy of
   `craftflow` wins; with auto-update on in both hosts they are the same version.
3. Trust each project in Grok (`/hooks-trust` in an interactive session). Grok skips plugin and project hooks in an
   untrusted folder, so until then no Craftflow guard runs.
4. The router entry line comes from `~/.claude/CLAUDE.md` (Grok reads it while Claude compatibility is on, the
   default) or from `~/.grok/rules/craftflow.md`.
5. The guards map Grok's tool names (`run_terminal_command`, `search_replace`, `write`, ...) and its `path` /
   `contents` keys to Claude Code's (`scripts/craftflow_host_payload.py`).

What `install-cursor.sh` sets up is not used by Grok's hooks: Grok skips flat Cursor entries in `.cursor/hooks.json`
(the `cursor_hook_entries` feature is off by default) and `.mdc` rules in a subfolder such as `~/.cursor/rules/core/`.
It does load the `~/.cursor/skills` copies, which never update, so the one-line installer moves them aside. Grok
ignores the Stop hook's `followup_message`; the Claude Code stop gate already uses `decision: block`, which Grok
honors. Live checks: [cursor-testing.md](../plugins/craftflow/docs/cursor-testing.md).

## Cursor

**Hooks come from the Claude Code plugin.** Cursor imports installed Claude Code plugins and runs their hooks
(Settings > Agents > Third-Party Imports, on by default; the hooks list shows them under `craftflow`). So on a machine
with the plugin, run the [one-line install](#one-line-install): the plugin updates itself, and the installer removes
any Craftflow entries `install-cursor.sh` left in `~/.cursor/hooks.json` (add `--clean-project-hooks` inside a project
to clean its `.cursor/hooks.json` too). Two copies would run every guard twice. Cursor hands imported hooks its own
tool names (`Shell`, `StrReplace`, ...); the guards map them back (`scripts/craftflow_host_payload.py`).

`install-cursor.sh` below is still what installs the Cursor router rule and skills, and the hooks where there is no
Claude Code plugin (Cursor Cloud Agent, a machine without Claude Code). When `craftflow@craftflow` is installed it
skips the hooks step; `CRAFTFLOW_CURSOR_HOOKS=1` writes them anyway. Run from a folder outside any git repository
(your home folder, for example), it writes the hooks to `~/.cursor/hooks.json`, which then applies to every project.
The script copies the rules, links the skills and writes the hooks. Run it from a local clone, inside each project you want covered.

```bash
git clone https://github.com/aicraft-sdk/craftflow.git ~/craftflow
cd /path/to/your/project
bash ~/craftflow/plugins/craftflow/install-cursor.sh
```

```mermaid
flowchart LR
    S[install-cursor.sh<br/>run inside a project] --> R["~/.cursor/rules/core/<br/>craftflow-router.mdc<br/>craftflow-state.mdc"]
    S --> K["~/.cursor/skills/<br/>cursor-router, retro,<br/>status, failure-digest<br/>(links into the clone)"]
    S --> CF["~/.cursor/craftflow<br/>link to the plugin root<br/>(agent briefs, scripts)"]
    S --> H["project/.cursor/hooks.json<br/>26 entries on 7 events,<br/>absolute paths into the clone"]
    S -. opt-in .-> P["project/.cursor/cli.json<br/>safe-command allowlist"]
```

| What it writes | Scope | Notes |
|---|---|---|
| `craftflow-router.mdc`, `craftflow-state.mdc` in `~/.cursor/rules/core/` | Machine | The router rule has `alwaysApply: true`. It tells the agent to read `~/.cursor/skills/cursor-router/SKILL.md`, and to resume any open workflow before acting, also after a context summary |
| Links in `~/.cursor/skills/` | Machine | `cursor-router` is the router; `retro`, `status` and `failure-digest` are the inspection skills. They are links, so a `git pull` in the clone updates them |
| `~/.cursor/craftflow` link | Machine | Points at the plugin root. The Cursor router names agent briefs, shared skills and scripts as `{CF}/...` and resolves `{CF}` through this link first. If a real folder already sits there, it is left alone and `{CF}` falls back to the skill's real path |
| `.cursor/hooks.json` | This project | Merged into any existing file. Paths are absolute, so if the clone moves, delete this file and run the script again |
| `.cursor/cli.json` | This project, opt-in | Pre-allows read-only commands (`grep`, `git status`, `git diff`, ...). Set `CRAFTFLOW_CURSOR_PERMISSIONS=1` or answer `y`. Destructive commands still prompt |

Options, as environment variables:

| Variable | Effect |
|---|---|
| `CRAFTFLOW_REF=<tag>` | Download the rules from that tag or commit instead of `main` (curl-piped installs only) |
| `CRAFTFLOW_OFFLINE=1` | Never download; fail if there is no local plugin folder |
| `CRAFTFLOW_CURSOR_PERMISSIONS=1` | Write the `.cursor/cli.json` allowlist without asking |
| `CRAFTFLOW_CURSOR_HOOKS=1` | Write `.cursor/hooks.json` even though the Claude Code plugin is installed (guards then run twice) |

**Curl-only install.** `curl -fsSL https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/plugins/craftflow/install-cursor.sh | bash`
installs only the two rules. With no clone on disk it cannot link the skills or write `hooks.json`, so the router file
the rule points to is missing and nothing is enforced. Use it only to refresh rules on a machine that already has a
clone linked. `npx skills add aicraft-sdk/craftflow --skill cursor-router` installs the router skill alone, but
`retro`, `status` and `failure-digest` need the scripts next to them and do not work that way.

**Check.** Open the project in Cursor, switch to agent mode, and ask for a small change. The agent should first read
the router skill file and print a route line. Saying "craftflow status" prints the workflow state from
`.craftflow/state/cursor-wf.json`.

**Update.** `git pull` in the clone updates the skills and hook scripts at once (they are links and absolute paths).
Run `install-cursor.sh` again to refresh the rules.

**Remove.** Delete the two `.mdc` files, the four links in `~/.cursor/skills/`, the `~/.cursor/craftflow` link, and the Craftflow entries in each
project's `.cursor/hooks.json`.

## Cursor Cloud Agent and other overlays

A Cursor Cloud Agent runs in a fresh machine built from your repository. Your home folder, with its
`~/.cursor/rules` and `~/.cursor/skills`, is not there, and neither is a clone at the path your local `hooks.json`
names. Tools that provision Cursor agents for you (a conductor, a team overlay) face the same problem. Everything
Craftflow needs must come from the repository or the environment's setup step:

1. **Rules in the repo.** Copy `craftflow-router.mdc` and `craftflow-state.mdc` into the project's `.cursor/rules/`
   and commit them.
2. **Router path.** The router rule names the skill file once, as `~/.cursor/skills/cursor-router/SKILL.md`. Rewrite
   that one path to where the skill lives in the cloud machine: a vendored copy of the plugin in the repository, or a
   clone your setup step makes. Because the path appears once, an overlay tool can rewrite it automatically. The
   router then names its other files as `{CF}/...`: provide `~/.cursor/craftflow` as a link to the plugin root (the
   installer makes it), or `{CF}` falls back to the router skill's real path.
3. **Hooks.** Either run `install-cursor.sh` in the environment's setup step, from a clone made there, or commit a
   `.cursor/hooks.json` whose script paths exist in the cloud machine. A path that does not exist makes every hook fail.
4. **Python.** `python3` must be on the image's `PATH`.

What changes when nobody is watching:

- Set `AUTO_PROCEED: true` under `## Session Settings` in `.craftflow/state/project/activeContext.md` for unattended
  runs. Optional clarification gates are then answered with the recommended default; the few that always need a
  person still stop.
- A failed phase is retried once, never skipped. A second failure stops the workflow as BLOCKED, finalizes memory and
  opens no pull request.
- If the agent ends a turn while an `AUTO_PROCEED` workflow is still open, a Cursor stop hook sends one follow-up
  message per turn so it resumes instead of stopping halfway.
- If the overlay denies writes to the memory files, the router notes it once and still closes the workflow.
- Cursor has no post-compaction hook. After a context summary, the router rule's "Active Workflow" section makes the
  agent re-read `cursor-wf.json` and resume.

## Cloud and CI containers

A container that runs Claude Code (a cloud coding session, a CI job, a benchmark) starts without your user plugins.
Install Craftflow in the environment's setup script:

```bash
claude plugin marketplace add aicraft-sdk/craftflow
claude plugin install craftflow@craftflow --scope user
```

and put the `[Craftflow]|entry: craftflow:craftflow-router` line in the repository's `CLAUDE.md`, or in a user
`CLAUDE.md` the setup script writes. Plan for two things:

- `.craftflow/state/` lives in the container. When the container is gone, so are workflow artifacts, memory and the
  shadow log, unless you commit them or copy them out.
- Non-interactive runs (`claude -p`) cannot answer questions. At the remediation cap (three fix rounds) the workflow
  stops BLOCKED instead of waiting.

## Windows notes

- **`python3` opens the Microsoft Store.** Windows ships a `python3` alias that opens the Store instead of running
  Python, so every hook fails. Turn off the `python3.exe` alias under Settings, Apps, Advanced app settings, App
  execution aliases, and make sure a real Python is on `PATH`. If your Python only answers to `python`, put a
  `python3.cmd` shim on `PATH` that runs `python %*`.
- **`settings.json` must parse.** If `claude plugin list` shows Craftflow as disabled, check that
  `~/.claude/settings.json` is valid JSON. One unquoted `permissions` entry is enough to break it.
- **Git Bash.** Claude Code runs hooks through Git Bash. If it cannot find it, set `CLAUDE_CODE_GIT_BASH_PATH` to
  `bash.exe`. Without it the skill-shell guard runs under PowerShell, times out, and then blocks every command a skill
  embeds. That is deliberate: this guard fails closed.
- **Symlinks in Git Bash.** `install-cursor.sh` links the Cursor skills with `ln -s`. Git Bash copies folders instead
  of linking them unless Developer Mode is on and `MSYS=winsymlinks:nativestrict` is set. A copy works, but it does not
  follow `git pull`: run the installer again after each update.
- **Line endings.** Clone with `core.autocrlf=input` (or `false`) so the shell scripts keep LF endings.

## Limitations by host

Hooks belong to the host, not the model. The router text works anywhere an agent can read it; enforcement only exists
where the host runs Craftflow's hooks.

| Capability | Claude Code | Cursor (local) | Cursor Cloud Agent / overlay | Host with no hooks |
|---|---|---|---|---|
| All 8 routes and the DIRECT lane | Yes | Yes | Yes | Router text only |
| Agent dispatch | Real subagents, each with its pinned model and effort | `Task` calls with the role in the prompt; every agent uses the session model | Same as Cursor | Inline only |
| Doubt-verify, doc-sync and learn-distill phases | Yes | Deferred: not run | Deferred: not run | No |
| Task tracking | Native task tools | `.craftflow/state/cursor-wf.json` | Same as Cursor | Artifact phase status |
| Hooks | 37 entries on 12 events | 26 entries on 7 events (Cursor's Shell tool is mapped to Bash, so the Bash guards fire) | Only what the repo or setup step provides | None |
| Write confinement, memory protection, shell guards, QA guard | Yes | Yes | If hooks are installed | No |
| Skill-shell guard (commands a skill embeds) | Yes, Claude Code 2.1.332+ | Not needed: Cursor has no skill-injected commands | Not needed | No |
| TRIAGE scope guard | Yes | No: TRIAGE stays read-only by instruction only | No | No |
| Route-line check at Stop | Yes | No (fails open without a transcript) | No | No |
| Per-role models from `models.json` | Yes | No: every agent uses the session model | No | No |
| Context restored after compaction | `PreCompact`, `PostCompact` and `SessionStart` hooks | `preCompact` snapshot plus the rule's "Active Workflow" section; no post-compaction hook | Same as Cursor | No |
| State-machine shadow log (Stage B) | Yes | Yes | Yes, but lost with the machine unless copied out | No |
| Stop gate, Jev hints, context nudge, role-profile injection, `StopFailure` log | Yes (optional; off or log-only by default) | No (roles come from generated `.cursor/rules/profile-*.mdc` files instead) | No | No |
| Live statusline segment | Yes | No | No | No |
| `retro`, `status`, `failure-digest` | Yes | Needs the clone links | Needs the plugin scripts in the machine | No |
| Unattended failure handling | Up to 3 fix rounds, then stop BLOCKED on a non-interactive host | Retry once under `AUTO_PROCEED`, then stop BLOCKED | Same as Cursor | Not defined |

Known limits on every host:

- **Guards fail open.** A hook that crashes, or receives a payload shape it does not recognise, lets the call through
  rather than locking you out. The skill-shell guard and a few policy checks (such as the dirty-tree merge check) fail
  closed instead. The session-start self-check catches broken
  scripts, not unknown payloads, so a host that changes its hook format can silently lose enforcement.
- **Shell guards read text.** The Bash guards parse command text. They look inside `$(...)`, backticks, `sh -c`,
  `eval` and subshells, but indirect command names, `case` statements and commands built at run time are not fully
  inspected. The remaining gaps are pinned in the guard red team's ratchet (32 known gaps) and listed in the
  [hooks reference](../plugins/craftflow/hooks/README.md).
- **Cost on small tasks.** The full workflow costs several times a plain session on small, clear tasks. The DIRECT
  lane and the BUILD fast path exist to cut that; see [When it pays off](how-it-works.md#when-it-pays-off-and-what-it-costs).
- **Other agent CLIs.** Qwen Code and the Codex CLI have hook systems, but Craftflow ships no adapter for them yet, so
  they run as hookless hosts. Running a non-Claude model inside Claude Code is different: the hooks belong to Claude
  Code, so they all fire, and the open question is only how well the model follows the router.
- **Cursor rules location.** Cursor documents project rules in `.cursor/rules/` and user rules in its settings. If the
  rule in `~/.cursor/rules/core/` does not load in your Cursor version, copy the two `.mdc` files into the project's
  `.cursor/rules/`.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| No route line; the agent just starts editing | The `[Craftflow]\|entry:` line is missing, or Claude Code was not restarted | Add the block from step 2 and restart |
| `claude plugin list` shows Craftflow disabled | `~/.claude/settings.json` is not valid JSON | Fix the file, then restart |
| Every hook errors on Windows | `python3` is the Store alias | See [Windows notes](#windows-notes) |
| Skill commands blocked on Windows | Git Bash not found, so the skill-shell guard timed out | Set `CLAUDE_CODE_GIT_BASH_PATH` |
| Session start warns that a hook script failed to import | A broken or partial install | `claude plugin update craftflow@craftflow`, or reinstall |
| Cursor hooks fail with "No such file or directory" | The clone moved after `install-cursor.sh` ran | Delete `.cursor/hooks.json` and run the installer again |
| Cursor ignores Craftflow | Rule not loaded, or the router link is missing | Check that `~/.cursor/skills/cursor-router/SKILL.md` exists; copy the rules into `.cursor/rules/` |
| A write to `.craftflow/` asks for permission every time | Step 3 permissions missing | Add them to `settings.json` |
| A memory file write is denied | Memory files are protected on purpose | Let the router write them during memory finalization |
