# Release channels

Craftflow has two channels. Both come from the same marketplace, `aicraft-sdk/craftflow`, so the plugin id stays
`craftflow@craftflow` and your settings (`~/.claude/craftflow/`, project `.craftflow/`) carry over when you switch.

| Channel | Mirror branch | Versions | Who gets it |
|---|---|---|---|
| stable (default) | `main` | `1.59.0` | Everyone. Published when a change merges into ai-craft main |
| dev | `dev` | `1.59.0-dev.48` | Only machines that opted in. Published on request, to test a change live before it merges |

A stable release also moves `dev` to that release, so a tester is never behind stable. A dev build of a change that
never merges stays on `dev` until the next stable release replaces it.

## Opt in and back out

Claude Code (and Cursor, which runs the Claude Code plugin's hooks):

```bash
# macOS, Linux, Git Bash on Windows
curl -fsSL https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.sh | CRAFTFLOW_CHANNEL=dev bash
# back to stable
curl -fsSL https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.sh | CRAFTFLOW_CHANNEL=stable bash
```

```powershell
# Windows PowerShell
$env:CRAFTFLOW_CHANNEL = "dev"; irm https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.ps1 | iex
# back to stable
$env:CRAFTFLOW_CHANNEL = "stable"; irm https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.ps1 | iex
```

Switching re-adds the `craftflow` marketplace with the new branch (`aicraft-sdk/craftflow#dev`, stored as
`"ref": "dev"` in `extraKnownMarketplaces`) and reinstalls the plugin. Auto-update stays on, so a tester gets every
new dev build at the next background refresh; `claude plugin marketplace update craftflow` fetches it now. Restart
Claude Code (or run `/reload-plugins`) to load it. `claude plugin list` shows the version.

By hand, without the installer:

```bash
claude plugin marketplace remove craftflow          # also uninstalls craftflow@craftflow
claude plugin marketplace add aicraft-sdk/craftflow#dev
claude plugin install craftflow@craftflow --scope user
```

**Cursor Cloud Agent.** In the environment's setup step, clone the dev branch instead of main:
`git clone -b dev https://github.com/aicraft-sdk/craftflow "$HOME/craftflow"`, then run `install-cursor.sh` as before.

**Grok Build** stays on stable for now: whether its marketplace accepts a branch has not been checked yet.

## Publishing a dev build (maintainers)

Run the `publish-craftflow-dev` workflow in ai-craft (Actions, or
`gh api -X POST repos/aicraft-sdk/ai-craft/actions/workflows/publish-craftflow-dev.yml/dispatches -f ref=main -f "inputs[source_ref]=<branch>"`).

1. It checks out ai-craft main and merges `source_ref` (a PR branch) into it, locally. Empty `source_ref` builds main
   as it is. A branch that does not merge cleanly stops the run.
2. It runs the same release gate as a stable release.
3. It stamps version `X.Y.Z-dev.<run number>` (X.Y.Z is the next stable version the merged commits would produce, a
   patch bump when none is due) on a local commit that is never pushed to ai-craft, so the stable bump, changelog and
   `craftflow-v*` tags do not change.
4. It splits `tools/craftflow-plugin` and pushes it to the mirror's `dev` branch as a commit whose first parent is the
   old `dev` tip. The push is always a fast-forward; the mirror's `main` is never touched.

After every successful `publish-craftflow-plugin` run, the same workflow moves `dev` to the mirror's `main` the same
way. `dry_run: true` builds and composes but pushes nothing.
