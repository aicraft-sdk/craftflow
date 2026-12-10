#!/usr/bin/env python3
"""Tests for the one-line installer (install.py, install.sh) at the craftflow repository root.

The `claude` and `grok` CLIs are replaced by fakes on PATH that log their arguments and keep a small state file, so
no network or real host is needed. HOME, CLAUDE_CONFIG_DIR, GROK_HOME and CURSOR_HOME point into a temp folder.

Run: python3 tests/fixtures/test_craftflow_installer.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = PLUGIN_ROOT.parents[1]
INSTALL_PY = REPO_ROOT / "install.py"
INSTALL_SH = REPO_ROOT / "install.sh"

FAKE_HOST = r'''#!/usr/bin/env python3
import json, os, sys
host = os.path.basename(sys.argv[0])
state_path = os.environ["FAKE_STATE"]
state = json.load(open(state_path)) if os.path.exists(state_path) else {}
mine = state.setdefault(host, {"marketplaces": [], "plugins": []})
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(host + " " + " ".join(args) + "\n")
def save():
    json.dump(state, open(state_path, "w"))
if args[:3] == ["plugin", "marketplace", "list"]:
    print(json.dumps([{"name": n} for n in mine["marketplaces"]]))
elif args[:3] == ["plugin", "marketplace", "add"]:
    if host == "claude":
        # Like the real CLI: rewriting the settings entry drops autoUpdate.
        os.makedirs(os.environ["CLAUDE_CONFIG_DIR"], exist_ok=True)
        p = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "settings.json")
        d = json.load(open(p)) if os.path.exists(p) else {}
        repo, _, ref = args[3].partition("#")
        src = {"source": "github", "repo": repo}
        if ref:
            src["ref"] = ref
        d.setdefault("extraKnownMarketplaces", {})["craftflow"] = {"source": src}
        json.dump(d, open(p, "w"))
    mine["marketplaces"].append("craftflow"); save()
elif args[:3] == ["plugin", "marketplace", "remove"]:
    # Like the real CLI: drops the settings entry and uninstalls the marketplace's plugins.
    p = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "settings.json")
    d = json.load(open(p)) if os.path.exists(p) else {}
    d.get("extraKnownMarketplaces", {}).pop(args[3], None)
    json.dump(d, open(p, "w"))
    mine["marketplaces"] = [m for m in mine["marketplaces"] if m != args[3]]
    mine["plugins"] = [n for n in mine["plugins"] if not n.endswith("@" + args[3])]; save()
elif args[:2] == ["plugin", "list"]:
    key = "id" if host == "claude" else "name"
    print(json.dumps([{key: n} for n in mine["plugins"]]))
elif args[:2] == ["plugin", "install"]:
    name = args[2]
    if host == "grok" and "--trust" not in args:
        sys.exit(3)
    if name in mine["plugins"]:
        print("already installed", file=sys.stderr); sys.exit(1 if host == "grok" else 0)
    mine["plugins"].append(name); save()
elif args[:2] == ["plugin", "update"] or args[:3] == ["plugin", "marketplace", "update"]:
    pass
else:
    sys.exit(9)
'''

_passes = 0
_errors: list[str] = []


def ok(name: str) -> None:
    global _passes
    _passes += 1
    print(f"  PASS: {name}")


def fail(name: str, reason: str) -> None:
    _errors.append(f"FAIL [{name}]: {reason}")


class Sandbox:
    def __init__(self, hosts: tuple[str, ...]) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="cf-installer-"))
        self.home = self.root / "home"
        self.bin = self.root / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for h in hosts:
            exe = self.bin / h
            exe.write_text(FAKE_HOST, encoding="utf-8")
            exe.chmod(0o755)
        self.claude = self.home / ".claude"
        self.grok = self.home / ".grok"
        self.cursor = self.home / ".cursor"
        self.log = self.root / "calls.log"
        self.state = self.root / "state.json"

    def env(self) -> dict:
        py_dir = str(Path(sys.executable).parent)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTFLOW_", "CLAUDE_", "GROK_", "CURSOR_"))}
        env.update(HOME=str(self.home), CLAUDE_CONFIG_DIR=str(self.claude), GROK_HOME=str(self.grok),
                   CURSOR_HOME=str(self.cursor), FAKE_LOG=str(self.log), FAKE_STATE=str(self.state),
                   PATH=os.pathsep.join([str(self.bin), py_dir, "/usr/bin", "/bin"]))
        return env

    def run(self, *args: str, sh: bool = False) -> subprocess.CompletedProcess:
        cmd = ["bash", str(INSTALL_SH), *args] if sh else [sys.executable, str(INSTALL_PY), *args]
        return subprocess.run(cmd, env=self.env(), capture_output=True, text=True, timeout=60)

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def settings(self) -> dict:
        return json.loads((self.claude / "settings.json").read_text())

    def close(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def test_both_hosts_fresh_install() -> None:
    name = "installer/both-hosts-fresh"
    sb = Sandbox(("claude", "grok"))
    try:
        res = sb.run()
        calls = sb.calls()
        expect = ["claude plugin marketplace add aicraft-sdk/craftflow",
                  "claude plugin install craftflow@craftflow --scope user",
                  "grok plugin marketplace add aicraft-sdk/craftflow",
                  "grok plugin install craftflow --trust"]
        missing = [c for c in expect if c not in calls]
        if res.returncode != 0 or missing:
            fail(name, f"rc={res.returncode} missing={missing} stderr={res.stderr[-300:]}")
            return
        s = sb.settings()
        if s["extraKnownMarketplaces"]["craftflow"].get("autoUpdate") is not True:
            fail(name, "autoUpdate was not set after marketplace add (add drops it, so it must be set afterwards)")
            return
        if "Write(.craftflow/*)" not in s["permissions"]["allow"]:
            fail(name, "state-folder permissions missing")
            return
        if "[Craftflow]|entry: craftflow:craftflow-router" not in (sb.claude / "CLAUDE.md").read_text():
            fail(name, "router block not written to CLAUDE.md")
            return
        if (sb.grok / "rules" / "craftflow.md").exists():
            fail(name, "grok rules file written although Claude Code's CLAUDE.md already carries the block")
            return
        ok(name)
    finally:
        sb.close()


def test_rerun_is_idempotent() -> None:
    name = "installer/rerun-idempotent"
    sb = Sandbox(("claude", "grok"))
    try:
        sb.run()
        settings_before = (sb.claude / "settings.json").read_text()
        claude_md_before = (sb.claude / "CLAUDE.md").read_text()
        sb.log.unlink()
        res = sb.run()
        calls = sb.calls()
        if res.returncode != 0:
            fail(name, f"second run rc={res.returncode}: {res.stderr[-300:]}")
            return
        if any(" marketplace add " in c for c in calls):
            fail(name, f"marketplace added twice: {calls}")
            return
        if "claude plugin update craftflow@craftflow" not in calls or "grok plugin update craftflow" not in calls:
            fail(name, f"installed plugins were not updated: {calls}")
            return
        if (sb.claude / "settings.json").read_text() != settings_before:
            fail(name, "settings.json changed on a re-run")
            return
        if (sb.claude / "CLAUDE.md").read_text() != claude_md_before:
            fail(name, "CLAUDE.md changed on a re-run")
            return
        ok(name)
    finally:
        sb.close()


def test_existing_settings_kept_and_invalid_json_untouched() -> None:
    name = "installer/settings-merge-and-invalid-json"
    sb = Sandbox(("claude",))
    try:
        sb.claude.mkdir(parents=True)
        (sb.claude / "settings.json").write_text(json.dumps({"model": "opus", "permissions": {"allow": ["Bash(ls)"]}}))
        (sb.claude / "CLAUDE.md").write_text("# Mine\n\nKeep me.\n")
        res = sb.run()
        s = sb.settings()
        text = (sb.claude / "CLAUDE.md").read_text()
        if res.returncode != 0 or s.get("model") != "opus" or "Bash(ls)" not in s["permissions"]["allow"]:
            fail(name, f"existing settings lost: rc={res.returncode} {s}")
            return
        if not text.startswith("# Mine\n\nKeep me.\n") or text.count("craftflow:begin") != 1:
            fail(name, f"CLAUDE.md content not preserved: {text[:200]!r}")
            return
        broken = '{"permissions": {"allow": [Bash(ls)]}}'
        (sb.claude / "settings.json").write_text(broken)
        res = sb.run()
        if res.returncode != 1 or (sb.claude / "settings.json").read_text() != broken:
            fail(name, f"invalid settings.json was rewritten or not reported (rc={res.returncode})")
            return
        ok(name)
    finally:
        sb.close()


def test_hand_written_block_left_alone() -> None:
    name = "installer/hand-written-router-block"
    sb = Sandbox(("claude",))
    try:
        sb.claude.mkdir(parents=True)
        own = "# Craftflow\n[Craftflow]|entry: craftflow:craftflow-router\n"
        (sb.claude / "CLAUDE.md").write_text(own)
        sb.run()
        if (sb.claude / "CLAUDE.md").read_text() != own:
            fail(name, "a router block added by hand was duplicated or changed")
            return
        ok(name)
    finally:
        sb.close()


def test_grok_only_writes_grok_rule() -> None:
    name = "installer/grok-only-rule"
    sb = Sandbox(("grok",))
    try:
        res = sb.run()
        rule = sb.grok / "rules" / "craftflow.md"
        if res.returncode != 0 or not rule.exists() or "craftflow:craftflow-router" not in rule.read_text():
            fail(name, f"rc={res.returncode} rule exists={rule.exists()} {res.stderr[-300:]}")
            return
        if (sb.claude / "settings.json").exists():
            fail(name, "Claude settings written with no Claude Code on the machine")
            return
        ok(name)
    finally:
        sb.close()


def _seed_cursor_copies(sb: Sandbox) -> None:
    core = sb.cursor / "rules" / "core"
    core.mkdir(parents=True)
    (core / "craftflow-router.mdc").write_text("---\nalwaysApply: true\n---\n# Craftflow\n")
    (core / "my-rule.mdc").write_text("mine")
    skills = sb.cursor / "skills"
    for n in ("cursor-router", "retro"):
        (skills / n).mkdir(parents=True)
        (skills / n / ".craftflow-copy").write_text("/old/clone")
    (skills / "cursor-router.stale-backup-20261210-0101-1").mkdir()
    (skills / "cursor-router.stale-backup-20261210-0101-1" / "SKILL.md").write_text("old")
    (skills / "status").mkdir()  # someone else's skill with the same name: no marker, must stay
    (skills / "status" / "SKILL.md").write_text("not ours")


def test_cursor_copies_retired_not_deleted() -> None:
    name = "installer/retire-cursor-copies"
    sb = Sandbox(("grok",))
    try:
        _seed_cursor_copies(sb)
        res = sb.run()
        skills = sb.cursor / "skills"
        left = [p.name for p in skills.iterdir()]
        retired = list((sb.cursor / "craftflow-retired").rglob("*"))
        if res.returncode != 0 or sorted(left) != ["status"]:
            fail(name, f"rc={res.returncode} skills left={left}")
            return
        if (sb.cursor / "rules" / "core" / "craftflow-router.mdc").exists() or \
                not (sb.cursor / "rules" / "core" / "my-rule.mdc").exists():
            fail(name, "wrong rules moved")
            return
        if not any(p.name == "craftflow-router.mdc" for p in retired) or not any(p.name == "retro" for p in retired):
            fail(name, "retired copies not kept under ~/.cursor/craftflow-retired")
            return
        ok(name)
    finally:
        sb.close()


def test_keep_cursor_and_dry_run() -> None:
    name = "installer/keep-cursor-and-dry-run"
    sb = Sandbox(("claude", "grok"))
    try:
        _seed_cursor_copies(sb)
        res = sb.run("--keep-cursor")
        if res.returncode != 0 or not (sb.cursor / "skills" / "retro").exists():
            fail(name, "--keep-cursor still moved the copies")
            return
        shutil.rmtree(sb.claude)
        sb.state.unlink()
        sb.log.unlink()
        res = sb.run("--dry-run")
        if res.returncode != 0 or sb.calls() or sb.claude.exists() or not (sb.cursor / "skills" / "retro").exists():
            fail(name, f"--dry-run changed something: rc={res.returncode} calls={sb.calls()}")
            return
        ok(name)
    finally:
        sb.close()


ADAPTER = 'python3 "/x/.local/share/craftflow/plugins/craftflow/scripts/craftflow_cursor_adapter.py" "/x/g.py"'


def _seed_cursor_hooks(sb: Sandbox) -> dict:
    data = {"version": 1, "hooks": {
        "sessionStart": [{"command": ADAPTER + " --event SessionStart"}, {"command": "/usr/local/bin/my-hook"}],
        "preToolUse": [{"command": ADAPTER + " --event PreToolUse", "matcher": "Shell"}],
    }}
    sb.cursor.mkdir(parents=True, exist_ok=True)
    (sb.cursor / "hooks.json").write_text(json.dumps(data))
    return data


def test_cursor_hooks_left_to_the_claude_plugin() -> None:
    name = "installer/cursor-hooks-deduped"
    sb = Sandbox(("claude",))
    try:
        _seed_cursor_hooks(sb)
        res = sb.run()
        data = json.loads((sb.cursor / "hooks.json").read_text())
        if res.returncode != 0 or data["hooks"] != {"sessionStart": [{"command": "/usr/local/bin/my-hook"}]}:
            fail(name, f"rc={res.returncode} hooks={data['hooks']}")
            return
        if not (sb.cursor / "hooks.json.craftflow-backup").is_file():
            fail(name, "no backup of ~/.cursor/hooks.json")
            return
        ok(name)
    finally:
        sb.close()


def test_cursor_hooks_kept_without_claude_or_with_keep() -> None:
    name = "installer/cursor-hooks-kept"
    for hosts, args in ((("grok",), ()), (("claude",), ("--keep-cursor",))):
        sb = Sandbox(hosts)
        try:
            seeded = _seed_cursor_hooks(sb)
            sb.run(*args)
            if json.loads((sb.cursor / "hooks.json").read_text()) != seeded:
                fail(name, f"hosts={hosts} args={args}: ~/.cursor/hooks.json changed")
                return
        finally:
            sb.close()
    ok(name)


def test_no_host_and_bad_host() -> None:
    name = "installer/no-host-exit-2"
    sb = Sandbox(())
    try:
        res = sb.run()
        res2 = Sandbox.run(sb, "--hosts", "cursor")
        if res.returncode != 2 or res2.returncode != 2:
            fail(name, f"rc={res.returncode}/{res2.returncode}")
            return
        ok(name)
    finally:
        sb.close()


def test_install_sh_runs_local_install_py() -> None:
    name = "installer/install-sh-bootstrap"
    if not shutil.which("bash"):
        print("  SKIP: no bash")
        return
    sb = Sandbox(("claude",))
    try:
        res = sb.run("--hosts", "claude", sh=True)
        if res.returncode != 0 or "claude plugin install craftflow@craftflow --scope user" not in sb.calls():
            fail(name, f"rc={res.returncode} {res.stderr[-300:]}")
            return
        ok(name)
    finally:
        sb.close()


def test_dev_channel_switch_and_back() -> None:
    name = "installer/dev-channel-switch"
    sb = Sandbox(("claude",))
    try:
        # Step 1: opt in to the dev channel
        res = sb.run("--channel", "dev")
        calls = sb.calls()
        for want in ("claude plugin marketplace add aicraft-sdk/craftflow#dev",
                     "claude plugin install craftflow@craftflow --scope user"):
            if res.returncode != 0 or want not in calls:
                fail(name, f"step 1 rc={res.returncode} missing {want!r} in {calls}")
                return
        entry = sb.settings().get("extraKnownMarketplaces", {}).get("craftflow", {})
        if entry.get("source", {}).get("ref") != "dev" or entry.get("autoUpdate") is not True:
            fail(name, f"step 1 settings entry wrong: {entry}")
            return

        # Step 2: re-running on dev changes no marketplace
        sb.log.unlink()
        res = sb.run("--channel", "dev")
        calls = sb.calls()
        if res.returncode != 0 or any(" marketplace remove " in c or " marketplace add " in c for c in calls):
            fail(name, f"step 2 rc={res.returncode} unexpected marketplace call in {calls}")
            return

        # Step 3: back to stable re-adds the marketplace without the ref and reinstalls the plugin
        sb.log.unlink()
        res = sb.run()
        calls = sb.calls()
        order = ["claude plugin marketplace remove craftflow", "claude plugin marketplace add aicraft-sdk/craftflow",
                 "claude plugin install craftflow@craftflow --scope user"]
        try:
            idx = [calls.index(c) for c in order]
        except ValueError as exc:
            fail(name, f"step 3 rc={res.returncode} missing call ({exc}) in {calls}")
            return
        if res.returncode != 0 or idx != sorted(idx):
            fail(name, f"step 3 rc={res.returncode} wrong order {idx} in {calls}")
            return
        entry = sb.settings().get("extraKnownMarketplaces", {}).get("craftflow", {})
        if "ref" in entry.get("source", {}) or entry.get("autoUpdate") is not True:
            fail(name, f"step 3 settings entry wrong: {entry}")
            return

        # Step 4: unknown channel is refused
        res = sb.run("--channel", "beta")
        if res.returncode != 2:
            fail(name, f"step 4 rc expected 2, got {res.returncode}")
            return
        ok(name)
    finally:
        sb.close()


def test_install_sh_dev_channel_fetch_ref() -> None:
    """Piped install.sh fetches install.py from the dev branch on the dev channel, from main otherwise."""
    name = "installer/install-sh-channel-ref"
    if not shutil.which("bash"):
        print("  SKIP: no bash")
        return
    sb = Sandbox(())
    try:
        curl = sb.bin / "curl"
        curl.write_text('#!/usr/bin/env bash\nurl="${@: -3:1}"; out="${@: -1}"\necho "$url" >> "$FAKE_LOG"\n'
                        'printf "import sys\\nprint(sys.argv[1:])\\n" > "$out"\n', encoding="utf-8")
        curl.chmod(0o755)
        script = INSTALL_SH.read_text(encoding="utf-8")
        seen = {}
        for channel in ("dev", "stable"):
            env = sb.env()
            env["CRAFTFLOW_CHANNEL"] = channel
            res = subprocess.run(["bash", "-s"], input=script, env=env, capture_output=True, text=True, timeout=60)
            seen[channel] = (res.returncode, sb.calls()[-1] if sb.calls() else "")
        if seen["dev"] != (0, "https://raw.githubusercontent.com/aicraft-sdk/craftflow/dev/install.py") or \
                seen["stable"] != (0, "https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.py"):
            fail(name, f"fetched {seen}")
            return
        ok(name)
    finally:
        sb.close()


def main() -> int:
    for t in (test_both_hosts_fresh_install, test_rerun_is_idempotent,
              test_existing_settings_kept_and_invalid_json_untouched, test_hand_written_block_left_alone,
              test_grok_only_writes_grok_rule, test_cursor_copies_retired_not_deleted, test_keep_cursor_and_dry_run,
              test_no_host_and_bad_host, test_install_sh_runs_local_install_py,
              test_cursor_hooks_left_to_the_claude_plugin, test_cursor_hooks_kept_without_claude_or_with_keep,
              test_dev_channel_switch_and_back, test_install_sh_dev_channel_fetch_ref):
        try:
            t()
        except Exception as exc:
            fail(t.__name__, f"{type(exc).__name__}: {exc}")
    for e in _errors:
        print(e)
    print(f"\nResults: {_passes} passed, {len(_errors)} failed")
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
