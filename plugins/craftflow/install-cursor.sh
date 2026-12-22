#!/usr/bin/env bash
# install-cursor.sh — install Craftflow MDC rules into Cursor AI
#
# Safe to re-run (idempotent).
# From a local checkout it copies the rules from this plugin folder (no network). Curl-piped, it downloads them.
# Run via:  curl -fsSL https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/plugins/craftflow/install-cursor.sh | bash
#
# Options (environment variables):
#   CRAFTFLOW_REF=v1.48.0   download the rules from this tag or commit instead of main (curl-piped installs)
#   CRAFTFLOW_OFFLINE=1     never download: fail if there is no local plugin folder to copy from

set -euo pipefail

# The embedded python prints ✓/⚠; a Windows console (cp1252) cannot encode them and the step crashed under set -e.
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8

CRAFTFLOW_REF="${CRAFTFLOW_REF:-main}"
CRAFTFLOW_OFFLINE="${CRAFTFLOW_OFFLINE:-0}"
CRAFTFLOW_REPO="https://raw.githubusercontent.com/aicraft-sdk/craftflow/${CRAFTFLOW_REF}/plugins/craftflow"
# Override targets for testing only — production (no override set) is unaffected.
CURSOR_RULES_DIR="${CURSOR_RULES_DIR:-$HOME/.cursor/rules/core}"
CURSOR_SKILLS_DIR="${CURSOR_SKILLS_DIR:-$HOME/.cursor/skills}"

# A local checkout (the script run from a file next to rules/) is the source; nothing is downloaded.
LOCAL_RULES_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  _here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  if [ -f "$_here/rules/craftflow-router.mdc" ] && [ -f "$_here/rules/craftflow-state.mdc" ]; then
    LOCAL_RULES_DIR="$_here/rules"
  fi
fi
if [ -z "$LOCAL_RULES_DIR" ] && [ "$CRAFTFLOW_OFFLINE" = "1" ]; then
  echo "  ✗ CRAFTFLOW_OFFLINE=1 but no local plugin folder to copy rules from: run this script from a craftflow checkout" >&2
  exit 1
fi

install_rule() {
  local name="$1"
  if [ -n "$LOCAL_RULES_DIR" ]; then
    cp "$LOCAL_RULES_DIR/$name" "$CURSOR_RULES_DIR/$name"
    echo "  ✓ $name (copied from $LOCAL_RULES_DIR)"
  else
    curl -fsSL "$CRAFTFLOW_REPO/rules/$name" -o "$CURSOR_RULES_DIR/$name"
    echo "  ✓ $name (downloaded from $CRAFTFLOW_REF)"
  fi
}

echo "→ Craftflow MDC rules..."
mkdir -p "$CURSOR_RULES_DIR"
install_rule craftflow-router.mdc
install_rule craftflow-state.mdc

# Retire AIDLC if present
AIDLC_RULE="$HOME/.cursor/rules/core/aidlc-routing.mdc"
if [ -f "$AIDLC_RULE" ]; then
  rm "$AIDLC_RULE"
  echo "  ✓ aidlc-routing.mdc removed"
fi

# Retire legacy AIDLC Cursor bundle (superseded by Craftflow)
CURSOR_HOME="${CURSOR_HOME:-$HOME/.cursor}"
retire_aidlc_path() {
  local path="$1"
  if [ -e "$path" ] || [ -L "$path" ]; then
    rm -rf "$path"
    echo "  ✓ removed $path"
  fi
}
echo ""
echo "→ Retiring legacy AIDLC artifacts (if any)..."
retire_aidlc_path "$CURSOR_HOME/agents/aidlc-web-researcher.md"
retire_aidlc_path "$CURSOR_HOME/agents/aidlc-silent-failure-hunter.md"
retire_aidlc_path "$CURSOR_HOME/agents/aidlc-planner.md"
retire_aidlc_path "$CURSOR_HOME/agents/aidlc-plan-gap-reviewer.md"
retire_aidlc_path "$CURSOR_HOME/agents/aidlc-integration-verifier.md"
retire_aidlc_path "$CURSOR_HOME/agents/aidlc-github-researcher.md"
retire_aidlc_path "$CURSOR_HOME/agents/aidlc-component-builder.md"
retire_aidlc_path "$CURSOR_HOME/agents/aidlc-code-reviewer.md"
retire_aidlc_path "$CURSOR_HOME/agents/aidlc-bug-investigator.md"
retire_aidlc_path "$CURSOR_HOME/commands/aidlc"
retire_aidlc_path "$CURSOR_HOME/skills/aidlc.bak"
retire_aidlc_path "$CURSOR_HOME/skills/aidlc"
retire_aidlc_path "$CURSOR_HOME/hooks/aidlc"

echo ""
echo "Craftflow MDC rules installed."
echo "  ~/.cursor/rules/core/craftflow-router.mdc"
echo "  ~/.cursor/rules/core/craftflow-state.mdc"
echo ""
echo "Craftflow will activate automatically on every dev request (alwaysApply: true)."

echo ""
echo "→ Craftflow skills (cursor-router, retro, status, failure-digest, trace, map, corrections, handoff-package)..."

# Only wire up the skills symlink when running from a real local file — a
# curl-piped invocation (curl ... | bash) has no accessible plugin checkout to
# link to.
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  PLUGIN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# >>> link_cursor_skill
  link_cursor_skill() {
    local name="$1"
    local target="$PLUGIN_ROOT/skills/$name"
    local link="$CURSOR_SKILLS_DIR/$name"

    if [ ! -d "$target" ]; then
      echo "  ✗ error: expected skill directory not found at $target" >&2
      echo "    (shallow or partial checkout? cannot link $name skill)" >&2
      exit 1
    fi

    mkdir -p "$CURSOR_SKILLS_DIR" || {
      echo "  ✗ failed to create $CURSOR_SKILLS_DIR (unwritable HOME?)" >&2
      exit 1
    }

    # Canonicalize the link target to its physical path (portable — no GNU
    # readlink -f). Needed because the checkout may sit under a symlinked
    # ancestor (e.g. /tmp -> /private/tmp on macOS, or an iCloud-synced
    # ~/Desktop), which would otherwise make two logical spellings of the same
    # real directory compare unequal below.
    local target_real existing_real="" existing existing_dir backup
    target_real="$(cd "$target" && pwd -P)"

    if [ -L "$link" ]; then
      existing="$(readlink "$link")"
      existing_dir="$(dirname "$existing")"
      if [ -d "$existing_dir" ]; then
        existing_real="$(cd "$existing_dir" && pwd -P)/$(basename "$existing")"
      fi
    fi

    if [ -n "$existing_real" ] && [ "$existing_real" = "$target_real" ]; then
      echo "  ✓ $link already correctly linked to $target"
    elif [ ! -L "$link" ] && [ -f "$link/.craftflow-copy" ]; then
      # Our own copy from an earlier run (Git Bash on Windows copies instead of linking): refresh it, no backup.
      rm -rf "$link"
      ln -s "$target" "$link"
      [ -L "$link" ] || printf '%s\n' "$target" > "$link/.craftflow-copy"
      echo "  ✓ refreshed $link from $target"
    else
      if [ -e "$link" ] || [ -L "$link" ]; then
        backup="$link.stale-backup-$(date -u +%Y%m%d-%H%M%S)-$$"
        mv "$link" "$backup" || {
          echo "  ✗ failed to back up existing $link to $backup" >&2
          exit 1
        }
        echo "  ⚠ found existing $link (not correctly linked) — backed up to $backup"
      fi
      ln -s "$target" "$link"
      # Git Bash on Windows makes a copy, not a link: mark it so a re-run refreshes it instead of backing it up.
      [ -L "$link" ] || printf '%s\n' "$target" > "$link/.craftflow-copy"
      echo "  ✓ linked $link -> $target"
    fi
  }
# <<< link_cursor_skill

  for SKILL_NAME in cursor-router retro status failure-digest trace map corrections handoff-package; do
    link_cursor_skill "$SKILL_NAME"
  done

  # The plugin root at a fixed Cursor path: cursor-router names agent briefs, shared skills and
  # scripts as {CF}/..., and resolves {CF} to this link first. Other skills stay unlinked on
  # purpose (they are internal to the router), so they are reached through it.
  CRAFTFLOW_ROOT_LINK="${CURSOR_CRAFTFLOW_LINK:-$CURSOR_HOME/craftflow}"
  if [ -L "$CRAFTFLOW_ROOT_LINK" ] || [ ! -e "$CRAFTFLOW_ROOT_LINK" ] || [ -f "$CRAFTFLOW_ROOT_LINK/.craftflow-copy" ]; then
    mkdir -p "$(dirname "$CRAFTFLOW_ROOT_LINK")"
    if [ -L "$CRAFTFLOW_ROOT_LINK" ]; then rm -f "$CRAFTFLOW_ROOT_LINK"; else rm -rf "$CRAFTFLOW_ROOT_LINK"; fi
    ln -s "$PLUGIN_ROOT" "$CRAFTFLOW_ROOT_LINK"
    [ -L "$CRAFTFLOW_ROOT_LINK" ] || printf '%s\n' "$PLUGIN_ROOT" > "$CRAFTFLOW_ROOT_LINK/.craftflow-copy"
    echo "  ✓ linked $CRAFTFLOW_ROOT_LINK -> $PLUGIN_ROOT"
  else
    echo "  ⚠ $CRAFTFLOW_ROOT_LINK exists and is not a link; left as is ({CF} falls back to the skill's real path)" >&2
  fi

  echo ""
  echo "→ Craftflow write-guard hooks (hooks.json) for the current project..."

  # Cursor's PreToolUse/PostToolUse/etc. enforcement is per-project, not global: it reads
  # a `.cursor/hooks.json` inside EACH workspace folder you open (in addition to whatever
  # is in the machine's global ~/.cursor/hooks.json), and additively merges every source's
  # entries per event — it never lets one source override another. There is no global
  # "install once, guarded everywhere" hook mechanism the way ~/.cursor/skills/ works for
  # routing. This step must therefore be re-run (or its output copied) into every project
  # you want craftflow's write-guard actually enforced in.
  #
  # This also fixes a real bug in the shipped template: PLUGIN_ROOT/hooks.json's commands
  # reference a `${CURSOR_PLUGIN_ROOT}` shell variable. Cursor DOES resolve this itself, but
  # only for hooks it loads via its own native "claude-plugin" hook source (auto-imported
  # Claude Code plugin manifests, gated behind the `thirdPartyExtensibilityEnabled` setting)
  # -- NOT for a project-local .cursor/hooks.json like the one this step writes (source
  # "project"), which gets no placeholder substitution at all. Copying the template in as-is
  # to a project hooks.json would make every hook fail with "No such file or directory" on
  # an empty-string-expanded path. This step resolves it to a real absolute path first.
  HOOKS_TEMPLATE="$PLUGIN_ROOT/hooks.json"
  if [ ! -f "$HOOKS_TEMPLATE" ]; then
    echo "  ✗ error: expected hooks template not found at $HOOKS_TEMPLATE" >&2
    echo "    (shallow or partial checkout? cannot install Cursor write-guard hooks)" >&2
    exit 1
  fi
  # Cursor imports installed Claude Code plugins and runs their hooks (Settings > Agents > Third-Party Imports, on by
  # default). With the craftflow Claude Code plugin installed, writing the same guards here would run each one twice,
  # and these copies point at this checkout, which never updates itself. The plugin is the one hook source then.
  CLAUDE_PLUGINS_JSON="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/installed_plugins.json"
  if [ "${CRAFTFLOW_CURSOR_HOOKS:-}" != "1" ] && [ -f "$CLAUDE_PLUGINS_JSON" ] &&
     grep -q '"craftflow@craftflow"' "$CLAUDE_PLUGINS_JSON"; then
    echo "  ✓ skipped: the Claude Code plugin craftflow@craftflow is installed and Cursor runs its hooks itself."
    echo "    Writing them here too would run every guard twice. Set CRAFTFLOW_CURSOR_HOOKS=1 to write them anyway."
  elif ! command -v python3 >/dev/null 2>&1; then
    echo "  ⚠ python3 not found — skipping hooks.json install (write-guard enforcement will" >&2
    echo "    NOT be active in Cursor for this project). Install python3 and re-run this script." >&2
  else
    HOOKS_TARGET_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
    HOOKS_TARGET_DIR="$HOOKS_TARGET_ROOT/.cursor"
    HOOKS_TARGET="$HOOKS_TARGET_DIR/hooks.json"
    mkdir -p "$HOOKS_TARGET_DIR" || {
      echo "  ✗ failed to create $HOOKS_TARGET_DIR (unwritable project root?)" >&2
      exit 1
    }
    python3 - "$HOOKS_TEMPLATE" "$PLUGIN_ROOT" "$HOOKS_TARGET" <<'PYEOF'
import json
import sys

template_path, plugin_root, target_path = sys.argv[1:4]

with open(template_path, encoding="utf-8") as f:
    template = json.load(f)

# Cursor does not resolve ${CURSOR_PLUGIN_ROOT} for a project-local .cursor/hooks.json
# (only for its own natively-imported "claude-plugin" hook source) -- resolve it to a real
# absolute path now, since the template ships it as a placeholder for exactly this step.
def resolve(entry):
    entry = dict(entry)
    entry["command"] = entry["command"].replace("${CURSOR_PLUGIN_ROOT}", plugin_root)
    return entry

# NOTE: dedup below is by exact `command` string, which embeds this absolute plugin_root
# path. If this project is later re-provisioned from a DIFFERENT checkout location (repo
# moved, or plugin reinstalled under a different cache dir), the newly-resolved commands
# won't match the old ones and will be appended as duplicates rather than replacing them.
# Delete .cursor/hooks.json and re-run this script if the checkout location ever changes.

resolved_hooks = {
    step: [resolve(e) for e in entries]
    for step, entries in template["hooks"].items()
}

try:
    with open(target_path, encoding="utf-8") as f:
        existing = json.load(f)
    if not isinstance(existing, dict) or not isinstance(existing.get("hooks"), dict):
        existing = {"version": template["version"], "hooks": {}}
except (FileNotFoundError, json.JSONDecodeError):
    existing = {"version": template["version"], "hooks": {}}

existing.setdefault("version", template["version"])
existing.setdefault("hooks", {})

added = 0
for step, entries in resolved_hooks.items():
    bucket = existing["hooks"].setdefault(step, [])
    existing_commands = {e.get("command") for e in bucket if isinstance(e, dict)}
    for entry in entries:
        if entry["command"] not in existing_commands:
            bucket.append(entry)
            existing_commands.add(entry["command"])
            added += 1

with open(target_path, "w", encoding="utf-8") as f:
    json.dump(existing, f, indent=2)
    f.write("\n")

print(f"  ✓ {target_path} ({added} new hook entries added, existing entries preserved)")
PYEOF
    echo "    Re-run this script (or copy the merge above) inside any other project you want"
    echo "    craftflow's write-guard enforced in — this step is per-project, not global."
  fi

  echo ""
  echo "→ Cursor CLI permission allowlist (optional, opt-in)..."

  # Cursor's cursor-agent CLI prompts for approval on every shell command unless it is
  # pre-allowed via permissions. This step pre-populates a project-local .cursor/cli.json
  # (NOT the global ~/.cursor/cli-config.json) with a curated set of common read-only and
  # safe-write commands, so they stop triggering an approval prompt on every craftflow
  # session in Cursor. It is entirely opt-in — default (no flag, no TTY, or declined) is
  # skip, matching how the rest of this script degrades gracefully.
  INSTALL_PERMISSIONS=0
  if [ "${CRAFTFLOW_CURSOR_PERMISSIONS:-}" = "1" ]; then
    INSTALL_PERMISSIONS=1
  elif [ -t 0 ]; then
    printf '  Pre-populate this project'"'"'s Cursor CLI permission allowlist (.cursor/cli.json)\n'
    printf '  with common read-only/safe commands (grep, git status/diff/log, etc.) so they stop\n'
    printf '  prompting for approval every session? [y/N] '
    read -r PERMISSIONS_REPLY || PERMISSIONS_REPLY=""
    case "$PERMISSIONS_REPLY" in
      [Yy]*) INSTALL_PERMISSIONS=1 ;;
      *) INSTALL_PERMISSIONS=0 ;;
    esac
  fi

  if [ "$INSTALL_PERMISSIONS" != "1" ]; then
    echo "  ⚠ skipped (opt-in only — set CRAFTFLOW_CURSOR_PERMISSIONS=1, or answer 'y' at the"
    echo "    prompt when running this script interactively, to enable). This step never touches"
    echo "    the global ~/.cursor/cli-config.json — only this project's .cursor/cli.json."
  else
    PERMISSIONS_TEMPLATE="$PLUGIN_ROOT/cli-permissions.json"
    if [ ! -f "$PERMISSIONS_TEMPLATE" ]; then
      echo "  ✗ error: expected permissions template not found at $PERMISSIONS_TEMPLATE" >&2
      echo "    (shallow or partial checkout? cannot install Cursor CLI permission allowlist)" >&2
      exit 1
    fi
    if ! command -v python3 >/dev/null 2>&1; then
      echo "  ⚠ python3 not found — skipping Cursor CLI permission allowlist install." >&2
      echo "    Install python3 and re-run this script with CRAFTFLOW_CURSOR_PERMISSIONS=1." >&2
    else
      HOOKS_TARGET_ROOT="${HOOKS_TARGET_ROOT:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
      PERMISSIONS_TARGET_DIR="$HOOKS_TARGET_ROOT/.cursor"
      PERMISSIONS_TARGET="$PERMISSIONS_TARGET_DIR/cli.json"
      mkdir -p "$PERMISSIONS_TARGET_DIR" || {
        echo "  ✗ failed to create $PERMISSIONS_TARGET_DIR (unwritable project root?)" >&2
        exit 1
      }
      python3 - "$PERMISSIONS_TEMPLATE" "$PERMISSIONS_TARGET" <<'PYEOF'
import json
import sys

template_path, target_path = sys.argv[1:3]

with open(template_path, encoding="utf-8") as f:
    template = json.load(f)

# .cursor/cli.json may hold ONLY a `permissions` object per Cursor's own docs -- read
# exactly that from the template and ignore any other top-level template key (e.g. the
# template's own documentation-only "_comment" field) so the live target file's shape
# never drifts from that contract.
template_perms = template.get("permissions", {})
template_allow = template_perms.get("allow", [])
template_deny = template_perms.get("deny", [])

try:
    with open(target_path, encoding="utf-8") as f:
        existing = json.load(f)
    if not isinstance(existing, dict) or not isinstance(existing.get("permissions"), dict):
        existing = {"permissions": {"allow": [], "deny": []}}
except (FileNotFoundError, json.JSONDecodeError):
    existing = {"permissions": {"allow": [], "deny": []}}

existing.setdefault("permissions", {})
if not isinstance(existing["permissions"].get("allow"), list):
    existing["permissions"]["allow"] = []
if not isinstance(existing["permissions"].get("deny"), list):
    existing["permissions"]["deny"] = []

added = 0
for key, template_entries in (("allow", template_allow), ("deny", template_deny)):
    # Drop non-string entries (e.g. dicts from a hand-edited or tool-generated file)
    # before building the dedup set -- set(bucket) would otherwise crash with
    # "TypeError: unhashable type" on any non-hashable element. Reassign the filtered
    # list back so non-string junk is also dropped from the written output, not just
    # from dedup consideration.
    bucket = [e for e in existing["permissions"][key] if isinstance(e, str)]
    existing["permissions"][key] = bucket
    existing_set = set(bucket)
    for entry in template_entries:
        if entry not in existing_set:
            bucket.append(entry)
            existing_set.add(entry)
            added += 1

with open(target_path, "w", encoding="utf-8") as f:
    json.dump(existing, f, indent=2)
    f.write("\n")

print(f"  ✓ {target_path} ({added} new permission entries added, existing entries preserved)")
PYEOF
      echo "    This targets .cursor/cli.json (project-local), not the global"
      echo "    ~/.cursor/cli-config.json. Destructive commands (git push, git reset --hard,"
      echo "    force-push, rm, mv, npm/pnpm install) are intentionally NOT included and will"
      echo "    still prompt for approval. Re-run with CRAFTFLOW_CURSOR_PERMISSIONS=1 inside any"
      echo "    other project you want this allowlist in — this step is per-project, not global."
    fi
  fi
else
  echo "  ⚠ Not running from a local file (likely curl-piped) — skipping the skills symlink."
  echo "    Cursor's router entry point still needs ~/.cursor/skills/cursor-router pointed"
  echo "    at a real local craftflow plugin checkout to pick up craftflow content. Run:"
  echo "      ln -s /path/to/your/craftflow-plugin/skills/cursor-router ~/.cursor/skills/cursor-router"
  echo "      ln -s /path/to/your/craftflow-plugin/skills/retro ~/.cursor/skills/retro"
  echo "      ln -s /path/to/your/craftflow-plugin/skills/status ~/.cursor/skills/status"
  echo "      ln -s /path/to/your/craftflow-plugin/skills/failure-digest ~/.cursor/skills/failure-digest"
  echo "      ln -s /path/to/your/craftflow-plugin/skills/trace ~/.cursor/skills/trace"
  echo "      (and map, corrections and handoff-package the same way)"
  echo ""
  echo "  ⚠ Also skipping Cursor write-guard hooks.json install for the same reason — it"
  echo "    needs a real local checkout of this plugin to resolve script paths from. Re-run"
  echo "    this script from a local clone (not curl-piped) inside each project you want"
  echo "    craftflow's write-guard actually enforced in."
fi

# Cursor became Grok Build on 2026-11-30. Grok skips the flat .cursor/hooks.json entries written above and the
# .mdc rules in ~/.cursor/rules/core/; it runs Craftflow through the Claude Code plugin instead (docs/install.md#grok-build).
if command -v grok >/dev/null 2>&1 || [ -d "$HOME/.grok" ]; then
  echo ""
  echo "→ Grok Build (formerly Cursor) found on this machine."
  echo "  ⚠ Grok does not run the .cursor/hooks.json entries or the ~/.cursor/rules/core rules installed above."
  echo "    Craftflow's guards reach Grok through the Claude Code plugin: install or update it"
  echo "    (claude plugin install craftflow@craftflow, or claude plugin update craftflow@craftflow),"
  echo "    then trust each project in Grok with /hooks-trust. See docs/install.md#grok-build."
fi
