#!/usr/bin/env python3
"""Tests for craftflow_model_override.py, part 2: fail-open, project/user path resolution, role table, wiring.

Standalone script (stdlib only, no pytest).
Run: python3 tests/fixtures/test_craftflow_model_override_runtime.py
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
from pathlib import Path

from model_override_harness import (  # the script directory is on sys.path when run as a script
    PLUGIN_ROOT, base_input, make_env, mo, project_cfg, put, run, run_cases, updated, user_cfg,
)


# ---------------------------------------------------------------------------
# fail-open
# ---------------------------------------------------------------------------

def test_malformed_hook_input_fails_open():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    for raw in ("", "   ", "not json", "[1,2]", "null",
                '{"tool_input": "str", "tool_name": "Agent"}',
                '{"tool_name": "Agent"}', '{"tool_name": "Agent", "tool_input": null}'):
        rc, out, _ = run(env, None, raw=raw)
        assert (rc, out) == (0, None), repr(raw)


def test_exception_in_resolution_fails_open():
    def boom(*_args, **_kwargs):
        return 1 / 0

    real_resolve, real_stdin = mo.resolve, sys.stdin
    out, err = io.StringIO(), io.StringIO()
    mo.resolve = boom
    sys.stdin = io.StringIO(json.dumps({"tool_name": "Agent", "tool_input": base_input()}))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = mo.main()
    finally:
        mo.resolve, sys.stdin = real_resolve, real_stdin
    assert rc == 0
    assert out.getvalue() == ""
    assert err.getvalue().strip() == "craftflow_model_override: skipped (ZeroDivisionError)"


def test_project_root_anchored_from_state_subdir_cwd():
    env = make_env()
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    sub = env["project"] / ".craftflow" / "state" / "workflows"
    sub.mkdir(parents=True)
    _, out, _ = run(env, base_input(), cwd=sub)
    assert updated(out)["model"] == "sonnet"


def test_project_config_found_by_walking_up_from_subdir_cwd():
    env = make_env()
    (env["project"] / ".git").mkdir()
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    sub = env["project"] / "src" / "deep"
    sub.mkdir(parents=True)
    _, out, _ = run(env, base_input(), cwd=sub, project_env=False)
    assert updated(out)["model"] == "sonnet"


def test_project_walk_up_stops_at_git_root():
    env = make_env()
    # config above the repo root must not leak into the repo
    (env["tmp"] / ".craftflow").mkdir()
    put(env["tmp"] / ".craftflow" / "models.json", {"roles": {"build": {"model": "sonnet"}}})
    (env["project"] / ".git").mkdir()
    sub = env["project"] / "src"
    sub.mkdir()
    rc, out, _ = run(env, base_input(), cwd=sub, project_env=False)
    assert (rc, out) == (0, None)


def test_claude_project_dir_beats_cwd_walk_up():
    env = make_env()
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    other = env["tmp"] / "other"
    other.mkdir()
    _, out, _ = run(env, base_input(), cwd=other)
    assert updated(out)["model"] == "sonnet"


def test_missing_env_named_user_config_warns_but_missing_default_is_silent():
    env = make_env()
    gone = env["tmp"] / "nope.json"
    rc, out, err = run(env, base_input(), extra_env={"CRAFTFLOW_MODELS_USER_CONFIG": str(gone)})
    assert rc == 0
    assert "nope.json" in out["systemMessage"] and "nope.json" in err
    assert "hookSpecificOutput" not in out
    assert run(env, base_input())[:2] == (0, None)  # default path under fake HOME, absent


def test_warnings_repeat_on_every_dispatch():
    env = make_env()
    user_cfg(env, {"roles": {"wizard": {"model": "haiku"}}})
    assert "wizard" in run(env, base_input())[1]["systemMessage"]
    assert "wizard" in run(env, base_input())[1]["systemMessage"]


# ---------------------------------------------------------------------------
# user config path resolution (mirrors craftflow_context_nudge.user_override_path)
# ---------------------------------------------------------------------------

def test_home_unset_uses_userprofile_end_to_end():
    env = make_env()
    cfgdir = env["tmp"] / "winhome" / ".claude" / "craftflow"
    cfgdir.mkdir(parents=True)
    put(cfgdir / "models.json", {"roles": {"build": {"model": "haiku"}}})
    _, out, _ = run(env, base_input(), drop_env=("HOME",),
                    extra_env={"USERPROFILE": str(env["tmp"] / "winhome")})
    assert updated(out)["model"] == "haiku"


def test_user_config_path_env_override_home_and_pwd_fallback():
    forced = make_env()["tmp"] / "x.json"
    assert mo.user_config_path({"CRAFTFLOW_MODELS_USER_CONFIG": str(forced)}) == forced
    assert mo.user_config_path({"HOME": "/h"}) == Path("/h/.claude/craftflow/models.json")
    assert mo.user_config_path({"HOME": "relative"}) is None
    assert mo.user_config_path({"USERPROFILE": "/u"}) == Path("/u/.claude/craftflow/models.json")
    assert mo.user_config_path({"HOME": "", "USERPROFILE": "/u"}) == Path("/u/.claude/craftflow/models.json")
    got = mo.user_config_path({})
    assert got is None or got.parts[-3:] == (".claude", "craftflow", "models.json")


# ---------------------------------------------------------------------------
# agent <-> role table
# ---------------------------------------------------------------------------

def test_every_agent_file_has_a_role_mapping():
    stems = {p.stem for p in (PLUGIN_ROOT / "agents").glob("*.md")}
    assert len(stems) == 19
    assert stems - set(mo.ROLE_OF_AGENT) == set(), "agent files without a role mapping"
    assert set(mo.ROLE_OF_AGENT) - stems == set(), "mapping entries without an agent file"


def test_role_table_uses_only_known_roles():
    assert set(mo.ROLE_OF_AGENT.values()) <= set(mo.ROLES)
    assert mo.ROLES == ("plan", "build", "review", "verify", "debug", "research", "docs", "qa")


# ---------------------------------------------------------------------------
# wiring
# ---------------------------------------------------------------------------

def test_registered_in_claude_hooks_only():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
    entries = [(g.get("matcher"), h) for g in hooks["hooks"]["PreToolUse"] for h in g["hooks"]
               if h["command"].endswith('craftflow_model_override.py"')]
    assert len(entries) == 1
    matcher, h = entries[0]
    assert matcher == "Agent|Task"
    assert h["type"] == "command" and h["timeout"] <= 10
    assert "craftflow_model_override" not in (PLUGIN_ROOT / "hooks.json").read_text()


def test_hook_mode_declares_model_override_apply():
    mode = json.loads((PLUGIN_ROOT / "config" / "hook-mode.json").read_text())
    assert mode["modelOverride"] == "apply"


def test_listed_in_hooks_readme_index():
    assert re.search(r"\| `craftflow_model_override\.py` \|", (PLUGIN_ROOT / "hooks" / "README.md").read_text())


if __name__ == "__main__":
    raise SystemExit(run_cases("test_craftflow_model_override_runtime", globals()))
