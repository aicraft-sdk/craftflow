#!/usr/bin/env python3
"""One-step Craftflow install for Claude Code and Grok Build, with automatic updates. No clone needed.

Usually started by install.sh (macOS, Linux, Git Bash) or install.ps1 (Windows PowerShell), which fetch this file.
For each host it finds on PATH it:

  claude  adds the aicraft-sdk/craftflow marketplace (once), installs or updates craftflow@craftflow, turns on
          marketplace auto-update, allows the Craftflow state folders, and adds the router block to ~/.claude/CLAUDE.md.
  grok    adds the same marketplace to Grok Build (once) and installs the plugin with --trust. Grok updates its
          plugins at every session start. With no Claude Code on the machine the router block goes to
          ~/.grok/rules/craftflow.md instead.

When Claude Code is set up and Cursor is on the machine, it removes Craftflow's entries from ~/.cursor/hooks.json
(written by install-cursor.sh). Cursor imports Claude Code plugins and runs their hooks by default (Settings > Agents >
Third-Party Imports), so the plugin, which updates itself, is Cursor's one hook source; both would run every guard twice.

When Grok is set up it also retires the old install-cursor.sh copies in ~/.cursor (moved, never deleted, to
~/.cursor/craftflow-retired/<time>/), because Grok loads the stale ~/.cursor/skills copies next to the plugin.

Channels: `--channel dev` (or CRAFTFLOW_CHANNEL=dev) points Claude Code's craftflow marketplace at the mirror's `dev`
branch, which carries pre-release builds (versions like 1.59.0-dev.48) for testing; `--channel stable`, the default,
switches back. Switching re-adds the marketplace and reinstalls the plugin; settings under ~/.claude/craftflow stay.
Grok Build stays on stable for now.

Safe to re-run. Standard library only. Exit codes: 0 done, 1 a step failed, 2 no host found or bad arguments.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_REPO = "aicraft-sdk/craftflow"
MARKETPLACE = "craftflow"
PLUGIN = "craftflow"
PLUGIN_ID = f"{PLUGIN}@{MARKETPLACE}"
DEV_REF = "dev"  # the mirror branch that carries pre-release builds
CHANNELS = ("stable", "dev")
ENTRY_LINE = "[Craftflow]|entry: craftflow:craftflow-router"
BLOCK_BEGIN = "<!-- craftflow:begin (managed by the Craftflow installer; edits inside are replaced) -->"
BLOCK_END = "<!-- craftflow:end -->"
ROUTER_BLOCK = """# Craftflow Orchestration (Always On)

IMPORTANT: ALWAYS invoke craftflow-router on ANY development task. First action, no exceptions.
IMPORTANT: Explore project first, then invoke the router.
IMPORTANT: Prefer retrieval-led reasoning over pre-training-led reasoning for orchestration decisions.
IMPORTANT: Never bypass the router. It is the system.
IMPORTANT: NEVER use Edit, Write, or Bash (for code changes) without first invoking craftflow-router.

**Skip Craftflow ONLY when:**
- User EXPLICITLY says "don't use craftflow", "without craftflow", or "skip craftflow"
- No interpretation. No guessing. Only these exact opt-out phrases.

""" + ENTRY_LINE
STATE_ALLOW = (
    "Bash(mkdir -p .craftflow)",
    "Bash(mkdir -p .claude/craftflow)",
    "Edit(.craftflow/*)",
    "Write(.craftflow/*)",
    "Edit(.claude/craftflow/*)",
    "Write(.claude/craftflow/*)",
)
# What install-cursor.sh put in ~/.cursor. Only these names are ever moved.
CURSOR_RULES = ("craftflow-router.mdc", "craftflow-state.mdc")
CURSOR_SKILLS = ("cursor-router", "retro", "status", "failure-digest", "trace", "map", "corrections", "handoff-package")
CMD_TIMEOUT = 300


class Installer:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.home = Path.home()
        self.claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or self.home / ".claude")
        self.grok_dir = Path(os.environ.get("GROK_HOME") or self.home / ".grok")
        self.cursor_dir = Path(os.environ.get("CURSOR_HOME") or self.home / ".cursor")
        self.failures: list[str] = []
        self.claude_plugin_ok = False

    # ---- output and commands -------------------------------------------------------------------------------
    def say(self, msg: str) -> None:
        print(msg, flush=True)

    def fail(self, msg: str) -> None:
        self.failures.append(msg)
        print(f"  [x] {msg}", file=sys.stderr, flush=True)

    def run(self, exe: str, *argv: str, check: bool = True) -> subprocess.CompletedProcess | None:
        cmd = [exe, *argv]
        shown = " ".join([Path(exe).stem, *argv])
        if self.args.dry_run:
            self.say(f"  (dry run) {shown}")
            return subprocess.CompletedProcess(cmd, 0, "[]", "")
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=CMD_TIMEOUT,
                                 encoding="utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired) as exc:
            if check:
                self.fail(f"{shown}: {exc}")
            return None
        if check and res.returncode != 0:
            tail = (res.stderr or res.stdout).strip().splitlines()[-3:]
            self.fail(f"{shown} exited {res.returncode}: {' | '.join(tail)}")
        return res

    def list_json(self, exe: str, *argv: str) -> list:
        res = self.run(exe, *argv, check=False)
        if res is None or res.returncode != 0:
            return []
        try:
            data = json.loads(res.stdout.strip() or "[]")
        except json.JSONDecodeError:
            return []
        if isinstance(data, dict):  # some versions wrap the list
            data = data.get("plugins") or data.get("marketplaces") or list(data.values())
        return data if isinstance(data, list) else []

    # ---- host discovery ------------------------------------------------------------------------------------
    def find(self, name: str) -> str | None:
        found = shutil.which(name)
        if found:
            return found
        extra = {"claude": [self.home / ".local" / "bin", self.home / ".claude" / "local"],
                 "grok": [self.grok_dir / "bin"]}.get(name, [])
        for folder in extra:
            for cand in (folder / name, folder / f"{name}.exe", folder / f"{name}.cmd"):
                if cand.is_file() and os.access(cand, os.X_OK):
                    return str(cand)
        return None

    # ---- Claude Code ---------------------------------------------------------------------------------------
    def setup_claude(self, exe: str) -> None:
        self.say("-> Claude Code")
        failures_before = len(self.failures)
        self._setup_claude(exe)
        self.claude_plugin_ok = len(self.failures) == failures_before

    def _setup_claude(self, exe: str) -> None:
        known = {str(m.get("name")) for m in self.list_json(exe, "plugin", "marketplace", "list", "--json")
                 if isinstance(m, dict)}
        current = self.current_claude_channel() if MARKETPLACE in known else None
        if current is not None and current != self.args.channel:
            self.say(f"  [ok] switching the {MARKETPLACE} marketplace from {current} to {self.args.channel}")
            # Removing the marketplace also uninstalls the plugin, so the install below runs again.
            if self.run(exe, "plugin", "marketplace", "remove", MARKETPLACE) is None:
                return
            if self.run(exe, "plugin", "marketplace", "add", self.marketplace_source()) is None:
                return
        elif MARKETPLACE in known:
            self.say(f"  [ok] marketplace {MARKETPLACE} already added; refreshing it")
            self.run(exe, "plugin", "marketplace", "update", MARKETPLACE)
        else:
            # `marketplace add` rewrites the settings entry and drops autoUpdate, so it must run before we set it.
            if self.run(exe, "plugin", "marketplace", "add", self.marketplace_source()) is None:
                return
        installed = {str(p.get("id")) for p in self.list_json(exe, "plugin", "list", "--json") if isinstance(p, dict)}
        if PLUGIN_ID in installed:
            self.run(exe, "plugin", "update", PLUGIN_ID)
            self.say(f"  [ok] {PLUGIN_ID} updated (restart Claude Code to load it)")
        else:
            self.run(exe, "plugin", "install", PLUGIN_ID, "--scope", "user")
            self.say(f"  [ok] {PLUGIN_ID} installed")
        self.edit_claude_settings()
        if not self.args.no_router_block:
            self.write_router_block(self.claude_dir / "CLAUDE.md")

    def marketplace_source(self) -> str:
        return self.args.repo if self.args.channel == "stable" else f"{self.args.repo}#{DEV_REF}"

    def current_claude_channel(self) -> str | None:
        """The channel the craftflow marketplace follows now, from its settings entry; None when unknown."""
        try:
            data = json.loads((self.claude_dir / "settings.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        markets = data.get("extraKnownMarketplaces") if isinstance(data, dict) else None
        entry = markets.get(MARKETPLACE) if isinstance(markets, dict) else None
        source = entry.get("source") if isinstance(entry, dict) else None
        if not isinstance(source, dict):
            return None
        return "dev" if source.get("ref") == DEV_REF else "stable"

    def edit_claude_settings(self) -> None:
        path = self.claude_dir / "settings.json"
        data: dict = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8") or "{}")
            except json.JSONDecodeError as exc:
                self.fail(f"{path} is not valid JSON ({exc}); left it alone. Fix it, then run the installer again")
                return
            if not isinstance(data, dict):
                self.fail(f"{path} is not a JSON object; left it alone")
                return
        before = json.dumps(data, sort_keys=True)
        markets = data.setdefault("extraKnownMarketplaces", {})
        source = {"source": "github", "repo": self.args.repo}
        if self.args.channel == "dev":
            source["ref"] = DEV_REF
        entry = markets.setdefault(MARKETPLACE, {"source": source})
        entry["autoUpdate"] = True
        allow = data.setdefault("permissions", {}).setdefault("allow", [])
        for rule in STATE_ALLOW:
            if rule not in allow:
                allow.append(rule)
        if json.dumps(data, sort_keys=True) == before:
            self.say("  [ok] auto-update and state-folder permissions already set")
            return
        if self.args.dry_run:
            self.say(f"  (dry run) would turn on auto-update and add state permissions in {path}")
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            shutil.copy2(path, path.with_name("settings.json.craftflow-backup"))
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        self.say(f"  [ok] auto-update on for the {MARKETPLACE} marketplace; state folders allowed ({path})")

    # ---- Cursor --------------------------------------------------------------------------------------------
    def dedupe_cursor_hooks(self) -> None:
        """Drop install-cursor.sh hook entries: Cursor already runs the Claude Code plugin's hooks."""
        files = [self.cursor_dir / "hooks.json"]
        if self.args.clean_project_hooks:
            files.append(self._project_root() / ".cursor" / "hooks.json")
        for path in dict.fromkeys(files):
            self._strip_craftflow_entries(path)

    def _project_root(self) -> Path:
        try:
            res = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=30)
            if res.returncode == 0 and res.stdout.strip():
                return Path(res.stdout.strip())
        except (OSError, subprocess.TimeoutExpired):
            pass
        return Path.cwd()

    def _strip_craftflow_entries(self, path: Path) -> None:
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            self.say(f"  [!] {path} could not be read ({exc}); left it alone")
            return
        hooks = data.get("hooks") if isinstance(data, dict) else None
        if not isinstance(hooks, dict):
            return
        removed = 0
        for event, entries in list(hooks.items()):
            if not isinstance(entries, list):
                continue
            kept = [e for e in entries if not _is_craftflow_cursor_entry(e)]
            removed += len(entries) - len(kept)
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
        if not removed:
            return
        if self.args.dry_run:
            self.say(f"  (dry run) would remove {removed} Craftflow entries from {path}")
            return
        shutil.copy2(path, path.with_name("hooks.json.craftflow-backup"))
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        self.say(f"  [ok] removed {removed} Craftflow entries from {path}: Cursor runs the plugin's hooks instead "
                 "(backup: hooks.json.craftflow-backup)")

    # ---- Grok Build ----------------------------------------------------------------------------------------
    def setup_grok(self, exe: str, claude_present: bool) -> None:
        self.say("-> Grok Build")
        if self.args.channel == "dev":
            self.say("  [i] Grok Build stays on the stable channel (dev is Claude Code only for now)")
        known = set()
        for m in self.list_json(exe, "plugin", "marketplace", "list", "--json"):
            if isinstance(m, dict):
                known.add(str(m.get("name")))
                known.add(str(m.get("gitUrl") or ""))
        if MARKETPLACE in known or any(self.args.repo in k for k in known if k):
            self.say(f"  [ok] marketplace {MARKETPLACE} already known to Grok; refreshing it")
            self.run(exe, "plugin", "marketplace", "update", MARKETPLACE, check=False)
        elif self.run(exe, "plugin", "marketplace", "add", self.args.repo) is None:
            return
        res = self.run(exe, "plugin", "install", PLUGIN, "--trust", check=False)
        if res is not None and res.returncode == 0:
            self.say(f"  [ok] {PLUGIN} installed in Grok (it updates itself at each session start)")
        elif self.run(exe, "plugin", "update", PLUGIN) is not None:
            self.say(f"  [ok] {PLUGIN} already installed in Grok; updated")
        if not self.args.no_router_block and not claude_present:
            self.write_router_block(self.grok_dir / "rules" / "craftflow.md")
        if not self.args.keep_cursor:
            self.retire_cursor_copies()

    def retire_cursor_copies(self) -> None:
        if self.find("cursor-agent"):
            self.say("  [i] cursor-agent is still installed, so the ~/.cursor copies were kept")
            return
        cands: list[Path] = [self.cursor_dir / "rules" / "core" / r for r in CURSOR_RULES]
        skills = self.cursor_dir / "skills"
        for name in CURSOR_SKILLS:
            cands.append(skills / name)
            if skills.is_dir():
                cands.extend(sorted(skills.glob(f"{name}.stale-backup-*")))
        cands.append(self.cursor_dir / "craftflow")
        ours = [p for p in cands if self._is_ours(p)]
        if not ours:
            return
        dest_root = self.cursor_dir / "craftflow-retired" / time.strftime("%Y%m%d-%H%M%S")
        for p in ours:
            rel = p.relative_to(self.cursor_dir)
            if self.args.dry_run:
                self.say(f"  (dry run) would move ~/.cursor/{rel.as_posix()} to {dest_root}")
                continue
            target = dest_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(target))
        if not self.args.dry_run:
            self.say(f"  [ok] moved {len(ours)} old install-cursor.sh copies out of ~/.cursor to {dest_root}")

    def _is_ours(self, p: Path) -> bool:
        if not (p.exists() or p.is_symlink()):
            return False
        if p.suffix == ".mdc":
            return "craftflow" in p.read_text(encoding="utf-8", errors="replace").lower()
        if p.is_symlink():
            return "craftflow" in os.readlink(p).lower()
        if ".stale-backup-" in p.name:
            return (p / "SKILL.md").is_file() or (p / ".craftflow-copy").is_file()
        return (p / ".craftflow-copy").is_file()

    # ---- shared --------------------------------------------------------------------------------------------
    def write_router_block(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        block = f"{BLOCK_BEGIN}\n{ROUTER_BLOCK}\n{BLOCK_END}"
        if BLOCK_BEGIN in text and BLOCK_END in text:
            head, rest = text.split(BLOCK_BEGIN, 1)
            new = head + block + rest.split(BLOCK_END, 1)[1]
        elif ENTRY_LINE in text:
            self.say(f"  [ok] {path} already names the router (block added by hand; left as it is)")
            return
        else:
            new = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block + "\n"
        if new == text:
            self.say(f"  [ok] router block in {path} is current")
            return
        if self.args.dry_run:
            self.say(f"  (dry run) would write the router block to {path}")
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new, encoding="utf-8")
        self.say(f"  [ok] router block written to {path}")

    def check_python3(self) -> None:
        # Every hook runs `python3`. On Windows that name can be the Microsoft Store stub, which opens the Store.
        exe = shutil.which("python3")
        ok = False
        if exe:
            try:
                ok = subprocess.run([exe, "-c", "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"],
                                    capture_output=True, timeout=30).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
        if not ok:
            self.say("  [!] `python3` (3.9 or newer) is not usable on PATH, so Craftflow's hooks will not run. "
                     "On Windows see docs/install.md#windows-notes")

    def main(self) -> int:
        wanted = {h.strip() for h in self.args.hosts.split(",") if h.strip()} if self.args.hosts else {"claude", "grok"}
        bad = wanted - {"claude", "grok"}
        if bad:
            print(f"Unknown host(s): {', '.join(sorted(bad))}. Use claude, grok or both.", file=sys.stderr)
            return 2
        if self.args.channel not in CHANNELS:
            print(f"Unknown channel: {self.args.channel}. Use stable or dev.", file=sys.stderr)
            return 2
        claude = self.find("claude") if "claude" in wanted else None
        grok = self.find("grok") if "grok" in wanted else None
        if not claude and not grok:
            print("Neither `claude` (Claude Code) nor `grok` (Grok Build) was found on PATH. Install one, then run "
                  "this again. Other hosts: https://github.com/aicraft-sdk/craftflow/blob/main/docs/install.md",
                  file=sys.stderr)
            return 2
        self.say(f"Craftflow installer (marketplace {self.args.repo}, channel {self.args.channel})")
        self.check_python3()
        if claude:
            self.setup_claude(claude)
            if self.claude_plugin_ok and self.cursor_dir.is_dir() and not self.args.keep_cursor:
                self.say("-> Cursor")
                self.dedupe_cursor_hooks()
        if grok:
            self.setup_grok(grok, claude_present=bool(claude))
        self.say("")
        if self.failures:
            self.say(f"Finished with {len(self.failures)} problem(s); see the [x] lines above.")
            return 1
        self.say("Done. Restart Claude Code / Grok Build to load Craftflow; later releases install themselves.")
        if self.args.channel == "dev":
            self.say("Dev channel: you get pre-release builds. Switch back with --channel stable "
                     "(or CRAFTFLOW_CHANNEL=stable).")
        if grok:
            self.say("Grok runs plugin hooks only in trusted folders: run /hooks-trust once in each project.")
        return 0


def _is_craftflow_cursor_entry(entry: object) -> bool:
    command = entry.get("command") if isinstance(entry, dict) else None
    return isinstance(command, str) and "craftflow_cursor_adapter.py" in command


def parse_args(argv: list[str]) -> argparse.Namespace:
    env = os.environ
    p = argparse.ArgumentParser(description="Install Craftflow for Claude Code and Grok Build, with auto-update.")
    p.add_argument("--hosts", default=env.get("CRAFTFLOW_HOSTS", ""),
                   help="comma list of hosts to set up: claude, grok (default: every one found)")
    p.add_argument("--channel", default=(env.get("CRAFTFLOW_CHANNEL") or "stable").strip().lower(),
                   help="stable (default) or dev: dev follows the mirror's dev branch with pre-release builds")
    p.add_argument("--repo", default=env.get("CRAFTFLOW_MARKETPLACE", DEFAULT_REPO),
                   help=f"marketplace source (default {DEFAULT_REPO})")
    p.add_argument("--dry-run", action="store_true", default=env.get("CRAFTFLOW_DRY_RUN") == "1",
                   help="print what would change, change nothing")
    p.add_argument("--keep-cursor", action="store_true", default=env.get("CRAFTFLOW_KEEP_CURSOR") == "1",
                   help="leave old install-cursor.sh copies and hook entries in ~/.cursor")
    p.add_argument("--clean-project-hooks", action="store_true",
                   default=env.get("CRAFTFLOW_CLEAN_PROJECT_HOOKS") == "1",
                   help="also remove install-cursor.sh hook entries from this project's .cursor/hooks.json")
    p.add_argument("--no-router-block", action="store_true", default=env.get("CRAFTFLOW_NO_ROUTER_BLOCK") == "1",
                   help="do not write the router block to CLAUDE.md or ~/.grok/rules")
    return p.parse_args(argv)


if __name__ == "__main__":
    sys.exit(Installer(parse_args(sys.argv[1:])).main())
