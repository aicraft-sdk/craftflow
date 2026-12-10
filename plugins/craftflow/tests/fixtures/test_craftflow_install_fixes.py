#!/usr/bin/env python3
"""Tests for the install fixes: short install paths, a faster self-check, status_report --help and install-cursor.sh.

Kept out of scripts/craftflow_hook_unit_tests.py because the file-size ratchet forbids that file from growing.

Run: python3 tests/fixtures/test_craftflow_install_fixes.py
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
SCRIPTS = PLUGIN_ROOT / "scripts"
# Scripts that once raised IndexError at import when the plugin sat only a few folders below the filesystem root.
SHORT_PATH_SCRIPTS = (
    "craftflow_contract_validate_impact.py",
    "craftflow_docs_rot.py",
    "craftflow_harness_capabilities_impact.py",
    "craftflow_runtime_benchmark.py",
)

_passes = 0
_errors: list[str] = []


def ok(name: str) -> None:
    global _passes
    _passes += 1
    print(f"  PASS: {name}")


def fail(name: str, reason: str) -> None:
    _errors.append(f"FAIL [{name}]: {reason}")


def _short_install(tmp: Path) -> Path:
    """A copy of scripts/ at <system tmp>/<dir>/scripts, which on Linux has about as few ancestors as /opt/craftflow/scripts."""
    target = Path(tempfile.mkdtemp(prefix="cf")) / "scripts"
    shutil.copytree(SCRIPTS, target, ignore=shutil.ignore_patterns("__pycache__"))
    return target


def test_scripts_import_at_short_install_path(tmp: Path) -> None:
    name = "short-install-path/dev-scripts-import"
    scripts = _short_install(tmp)
    try:
        _check_short_path_imports(name, scripts)
    finally:
        shutil.rmtree(scripts.parent, ignore_errors=True)


def _check_short_path_imports(name: str, scripts: Path) -> None:
    for script in SHORT_PATH_SCRIPTS:
        result = subprocess.run([sys.executable, "-B", "-c", f"import {Path(script).stem}"], cwd=str(scripts),
                                capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            fail(name, f"{script} failed to import at {scripts}: {result.stderr.strip().splitlines()[-1:]}")
            return
    ok(name)


def test_status_report_help_exits_zero(tmp: Path) -> None:
    name = "status-report/help-exits-zero"
    result = subprocess.run([sys.executable, str(SCRIPTS / "craftflow_status_report.py"), "--help"],
                            capture_output=True, text=True, timeout=30, cwd=str(tmp))
    if result.returncode != 0 or "--statusline" not in result.stdout:
        fail(name, f"exit {result.returncode}: {result.stderr.strip()[-300:]}")
        return
    ok(name)


def _load_selfcheck():
    import importlib.util
    spec = importlib.util.spec_from_file_location("craftflow_hook_selfcheck_install_test", SCRIPTS / "craftflow_hook_selfcheck.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_selfcheck_scope_is_hook_registered_scripts(tmp: Path) -> None:
    name = "hook-selfcheck/scope-is-hook-registered-scripts"
    module = _load_selfcheck()
    names = module.hook_registered_names(PLUGIN_ROOT)
    if not names:
        fail(name, "no hook-registered scripts found in hooks/hooks.json or hooks.json")
        return
    for required in ("craftflow_pretooluse_guard.py", "craftflow_hook_selfcheck.py", "craftflow_cursor_adapter.py"):
        if required not in names:
            fail(name, f"{required} missing from the hook-registered set")
            return
    for dev_only in SHORT_PATH_SCRIPTS:
        if dev_only in names:
            fail(name, f"{dev_only} is a dev/CI script and should not be in the hook-registered set")
            return
    for script in names:
        if not (SCRIPTS / script).is_file():
            fail(name, f"hook file registers {script}, which does not exist")
            return
    if module.hook_registered_names(tmp) is not None:
        fail(name, "a plugin root with no hook file must return None (fall back to every sibling)")
        return
    ok(name)


def test_selfcheck_reports_broken_module_a_hook_imports(tmp: Path) -> None:
    name = "hook-selfcheck/reports-broken-module-a-hook-imports"
    root = tmp / "plugin"
    shutil.copytree(PLUGIN_ROOT / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(PLUGIN_ROOT / "hooks", root / "hooks")
    shutil.copy(PLUGIN_ROOT / "hooks.json", root / "hooks.json")
    shutil.copytree(PLUGIN_ROOT / "config", root / "config")
    with open(root / "scripts" / "craftflow_hooklib.py", "a", encoding="utf-8") as handle:
        handle.write("\nraise ImportError('selfcheck-test-broken')\n")
    result = subprocess.run([sys.executable, str(root / "scripts" / "craftflow_hook_selfcheck.py")], input="{}",
                            capture_output=True, text=True, timeout=60, cwd=str(tmp))
    context = ""
    try:
        context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    except (ValueError, KeyError, TypeError):
        pass
    if "selfcheck-test-broken" not in context or "craftflow_pretooluse_guard.py" not in context:
        fail(name, f"broken shared module not reported through its hook scripts: {result.stdout[:300]!r}")
        return
    ok(name)


def _run_installer(args: list[str], home: Path, stdin: str | None = None, extra_env: dict | None = None):
    env = dict(os.environ, HOME=str(home), HTTPS_PROXY="http://127.0.0.1:9", https_proxy="http://127.0.0.1:9")
    env.pop("CURSOR_RULES_DIR", None)
    env.pop("CURSOR_SKILLS_DIR", None)
    env.pop("CLAUDE_CONFIG_DIR", None)
    env.pop("CRAFTFLOW_CURSOR_HOOKS", None)
    env.update(extra_env or {})
    return subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=60, env=env, cwd=str(home))


def test_install_cursor_copies_rules_from_local_checkout(tmp: Path) -> None:
    name = "install-cursor/copies-rules-from-local-checkout"
    home = tmp / "home"
    home.mkdir(parents=True)
    # Proxy pointed at a closed port: any download attempt would fail, so success proves the copy is local.
    result = _run_installer(["bash", str(PLUGIN_ROOT / "install-cursor.sh")], home, stdin="")
    rules = home / ".cursor" / "rules" / "core"
    for rule in ("craftflow-router.mdc", "craftflow-state.mdc"):
        installed = rules / rule
        if not installed.is_file() or installed.read_bytes() != (PLUGIN_ROOT / "rules" / rule).read_bytes():
            fail(name, f"{rule} not copied from the local plugin folder (exit {result.returncode}): {result.stderr[-300:]}")
            return
    ok(name)


def test_install_cursor_leaves_hooks_to_installed_claude_plugin(tmp: Path) -> None:
    name = "install-cursor/no-duplicate-hooks-with-claude-plugin"
    home = tmp / "home"
    plugins = home / ".claude" / "plugins"
    plugins.mkdir(parents=True)
    (plugins / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": {"craftflow@craftflow": []}}))
    hooks = home / ".cursor" / "hooks.json"
    result = _run_installer(["bash", str(PLUGIN_ROOT / "install-cursor.sh")], home, stdin="")
    if result.returncode != 0 or hooks.exists():
        fail(name, f"hooks.json written although Cursor runs the Claude plugin's hooks (exit {result.returncode})")
        return
    result = _run_installer(["bash", str(PLUGIN_ROOT / "install-cursor.sh")], home, stdin="",
                            extra_env={"CRAFTFLOW_CURSOR_HOOKS": "1"})
    if result.returncode != 0 or not hooks.is_file():
        fail(name, f"CRAFTFLOW_CURSOR_HOOKS=1 did not write hooks.json (exit {result.returncode}): {result.stderr[-300:]}")
        return
    ok(name)


def test_install_cursor_offline_without_checkout_fails_closed(tmp: Path) -> None:
    name = "install-cursor/offline-without-checkout-fails-closed"
    home = tmp / "home"
    home.mkdir(parents=True)
    script = (PLUGIN_ROOT / "install-cursor.sh").read_text(encoding="utf-8")
    result = _run_installer(["bash"], home, stdin=script, extra_env={"CRAFTFLOW_OFFLINE": "1"})
    if result.returncode == 0 or "CRAFTFLOW_OFFLINE" not in result.stderr or (home / ".cursor").exists():
        fail(name, f"expected a non-zero exit with nothing written; got exit {result.returncode}: {result.stderr[-300:]}")
        return
    ok(name)


def test_install_cursor_ref_pins_download_url(tmp: Path) -> None:
    name = "install-cursor/ref-pins-download-url"
    content = (PLUGIN_ROOT / "install-cursor.sh").read_text(encoding="utf-8")
    if 'CRAFTFLOW_REPO="https://raw.githubusercontent.com/aicraft-sdk/craftflow/${CRAFTFLOW_REF}/plugins/craftflow"' not in content:
        fail(name, "CRAFTFLOW_REPO no longer takes its ref from CRAFTFLOW_REF")
        return
    if 'CRAFTFLOW_REF="${CRAFTFLOW_REF:-main}"' not in content:
        fail(name, "CRAFTFLOW_REF must default to main for curl-piped installs")
        return
    ok(name)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        tests = [
            test_scripts_import_at_short_install_path,
            test_status_report_help_exits_zero,
            test_selfcheck_scope_is_hook_registered_scripts,
            test_selfcheck_reports_broken_module_a_hook_imports,
            test_install_cursor_copies_rules_from_local_checkout,
            test_install_cursor_leaves_hooks_to_installed_claude_plugin,
            test_install_cursor_offline_without_checkout_fails_closed,
            test_install_cursor_ref_pins_download_url,
        ]
        for idx, test in enumerate(tests):
            path = tmp / f"t{idx}"
            path.mkdir()
            try:
                test(path)
            except Exception as exc:  # one broken test must not hide the others' results
                fail(test.__name__, f"raised {type(exc).__name__}: {exc}")
    print()
    for line in _errors:
        print(line)
    print(f"{_passes} passed, {len(_errors)} failed")
    return 1 if _errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
