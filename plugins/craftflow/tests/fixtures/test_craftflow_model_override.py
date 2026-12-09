#!/usr/bin/env python3
"""Tests for craftflow_model_override.py (PreToolUse Agent|Task per-role model/effort override).

Run: python3 -m pytest tests/fixtures/test_craftflow_model_override.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN_ROOT / "scripts" / "craftflow_model_override.py"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

import craftflow_model_override as mo  # noqa: E402


# ---------------------------------------------------------------------------
# harness
# ---------------------------------------------------------------------------

@pytest.fixture
def env(tmp_path):
    """Isolated project, user config path and plugin root (hook-mode.json)."""
    project = tmp_path / "proj"
    (project / ".craftflow").mkdir(parents=True)
    plugin = tmp_path / "plugin"
    (plugin / "config").mkdir(parents=True)
    user_cfg = tmp_path / "home" / "models.json"
    user_cfg.parent.mkdir()
    return {"project": project, "plugin": plugin, "user": user_cfg, "tmp": tmp_path}


def put(path, data):
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def project_cfg(env, data):
    put(env["project"] / ".craftflow" / "models.json", data)


def user_cfg(env, data):
    put(env["user"], data)


def set_mode(env, value):
    put(env["plugin"] / "config" / "hook-mode.json", {"modelOverride": value})


def run(env, tool_input, tool_name="Agent", cwd=None, raw=None, project_env=True, extra_env=None, drop_env=()):
    payload = raw if raw is not None else json.dumps({
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": tool_input,
        "cwd": str(cwd or env["project"]),
    })
    e = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTFLOW_", "CLAUDE_"))}
    if env["user"].exists():  # a missing file named by the env var is itself warned about
        e["CRAFTFLOW_MODELS_USER_CONFIG"] = str(env["user"])
    e["HOME"] = str(env["tmp"] / "fakehome")
    e["CLAUDE_PLUGIN_ROOT"] = str(env["plugin"])
    if project_env:
        e["CLAUDE_PROJECT_DIR"] = str(env["project"])
    e.update(extra_env or {})
    for k in drop_env:
        e.pop(k, None)
    proc = subprocess.run([sys.executable, str(SCRIPT)], input=payload, capture_output=True,
                          text=True, env=e, timeout=30)
    out = json.loads(proc.stdout) if proc.stdout.strip() else None
    return proc.returncode, out, proc.stderr


def updated(out):
    return out["hookSpecificOutput"]["updatedInput"]


def base_input(**extra):
    d = {"description": "build it", "prompt": "do the thing", "subagent_type": "craftflow:component-builder"}
    d.update(extra)
    return d


# ---------------------------------------------------------------------------
# core behavior
# ---------------------------------------------------------------------------

def test_no_config_no_output(env):
    rc, out, err = run(env, base_input())
    assert (rc, out) == (0, None)


def test_role_sets_model_and_effort_with_full_input_preserved(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    ti = base_input(run_in_background=True, extra={"nested": [1, 2]})
    rc, out, _ = run(env, ti)
    assert rc == 0
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert hso["permissionDecision"] == "allow"
    assert hso["permissionDecisionReason"]
    assert hso["updatedInput"] == {**ti, "model": "haiku", "effort": "low"}


def test_task_tool_name_also_handled(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    rc, out, _ = run(env, base_input(), tool_name="Task")
    assert updated(out)["model"] == "haiku"


def test_other_tool_names_ignored(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    rc, out, _ = run(env, base_input(), tool_name="Bash")
    assert out is None


def test_model_only_setting_leaves_effort_alone(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    _, out, _ = run(env, base_input(effort="high"))
    assert updated(out) == {**base_input(effort="high"), "model": "haiku"}


def test_explicit_model_kept_while_missing_effort_is_filled(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    _, out, _ = run(env, base_input(model="opus"))
    assert updated(out) == {**base_input(), "model": "opus", "effort": "low"}


def test_explicit_effort_kept_while_missing_model_is_filled(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    _, out, _ = run(env, base_input(effort="high"))
    assert updated(out) == {**base_input(), "model": "haiku", "effort": "high"}


def test_bakeoff_candidate_with_explicit_model_is_left_alone(env):
    user_cfg(env, {"roles": {"plan": {"model": "haiku"}}})
    rc, out, _ = run(env, base_input(subagent_type="craftflow:planner", model="opus"))
    assert (rc, out) == (0, None)


def test_unchanged_input_emits_nothing(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    rc, out, _ = run(env, base_input(model="haiku", effort="low"))
    assert (rc, out) == (0, None)


@pytest.mark.parametrize("st", ["component-builder", "code-reviewer"])
def test_bare_agent_name_is_not_touched(env, st):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}, "review": {"model": "haiku"}}})
    rc, out, _ = run(env, base_input(subagent_type=st))
    assert (rc, out) == (0, None)


@pytest.mark.parametrize("st", ["general-purpose", "Explore", "other:component-builder",
                                "craftflow:nonexistent", "", None, 5])
def test_non_craftflow_subagents_untouched(env, st):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}, "agents": {"general-purpose": {"model": "haiku"}}})
    ti = base_input()
    ti["subagent_type"] = st
    rc, out, _ = run(env, ti)
    assert (rc, out) == (0, None)


def test_missing_subagent_type_untouched(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    rc, out, _ = run(env, {"prompt": "x", "description": "y"})
    assert (rc, out) == (0, None)


# ---------------------------------------------------------------------------
# precedence
# ---------------------------------------------------------------------------

def test_agent_beats_role_in_same_file(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}},
                   "agents": {"component-builder": {"model": "opus"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "opus"


def test_project_role_beats_user_role(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "sonnet"


def test_user_agent_beats_project_role_not_vice_versa(env):
    # project.agents > project.roles > user.agents > user.roles
    user_cfg(env, {"agents": {"component-builder": {"model": "opus"}}})
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "sonnet"


def test_project_agent_beats_everything(env):
    user_cfg(env, {"agents": {"component-builder": {"model": "opus"}}, "roles": {"build": {"model": "haiku"}}})
    project_cfg(env, {"agents": {"component-builder": {"model": "fable"}}, "roles": {"build": {"model": "sonnet"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "fable"


def test_model_and_effort_resolve_independently(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "max"}}})
    project_cfg(env, {"agents": {"component-builder": {"effort": "low"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "haiku"
    assert updated(out)["effort"] == "low"


def test_role_applies_to_every_agent_in_role_but_agent_entry_only_to_itself(env):
    project_cfg(env, {"roles": {"verify": {"model": "haiku"}},
                      "agents": {"doubt-verifier": {"model": "opus"}}})
    _, o1, _ = run(env, base_input(subagent_type="craftflow:doubt-verifier"))
    _, o2, _ = run(env, base_input(subagent_type="craftflow:integration-verifier"))
    assert updated(o1)["model"] == "opus"
    assert updated(o2)["model"] == "haiku"


# ---------------------------------------------------------------------------
# invalid entries: ignored, warned once, never blocking
# ---------------------------------------------------------------------------

def test_full_model_id_rejected_with_warning(env):
    user_cfg(env, {"roles": {"build": {"model": "claude-sonnet-4-5"}}})
    rc, out, err = run(env, base_input())
    assert rc == 0
    assert "hookSpecificOutput" not in out
    assert "claude-sonnet-4-5" in out["systemMessage"]
    assert "claude-sonnet-4-5" in err


def test_entry_with_bad_value_ignored_wholesale_and_lower_layer_used(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    project_cfg(env, {"roles": {"build": {"model": "sonnet", "effort": "turbo"}}})
    _, out, err = run(env, base_input())
    assert updated(out) == {**base_input(), "model": "haiku"}
    assert "turbo" in out["systemMessage"]
    assert "turbo" in err


def test_unknown_role_agent_and_key_warn_and_are_ignored(env):
    user_cfg(env, {"roles": {"wizard": {"model": "haiku"}, "build": {"model": "opus", "temperature": 1},
                             "review": {"model": "haiku"}},
                   "agents": {"nobody": {"model": "opus"}},
                   "extra": {}})
    _, out, err = run(env, base_input())
    msg = out["systemMessage"]
    for needle in ("wizard", "nobody", "temperature", "extra"):
        assert needle in msg
        assert needle in err
    assert "hookSpecificOutput" not in out  # build entry dropped (unknown key); nothing else applies to build


def test_warning_emitted_once_per_problem(env):
    user_cfg(env, {"roles": {"wizard": {"model": "haiku"}}})
    _, out, err = run(env, base_input())
    assert out["systemMessage"].count("wizard") == 1
    assert err.count("wizard") == 1


@pytest.mark.parametrize("content", ["{not json", "[]", '"str"', "null", '{"roles": []}',
                                     '{"roles": {"build": "haiku"}}', '{"agents": {"planner": null}}'])
def test_malformed_config_never_blocks(env, content):
    user_cfg(env, content)
    rc, out, _ = run(env, base_input())
    assert rc == 0
    assert out is None or "hookSpecificOutput" not in out


def test_invalid_project_does_not_discard_valid_user(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    project_cfg(env, "{broken")
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "haiku"
    assert "models.json" in out["systemMessage"]


# ---------------------------------------------------------------------------
# modes
# ---------------------------------------------------------------------------

def test_mode_off_does_nothing(env):
    set_mode(env, "off")
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    assert run(env, base_input())[:2] == (0, None)


def test_mode_audit_emits_only_system_message(env):
    set_mode(env, "audit")
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    rc, out, _ = run(env, base_input())
    assert rc == 0
    assert "hookSpecificOutput" not in out
    assert "haiku" in out["systemMessage"] and "low" in out["systemMessage"]
    assert "component-builder" in out["systemMessage"]


def test_mode_audit_unchanged_emits_nothing(env):
    set_mode(env, "audit")
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    assert run(env, base_input(model="haiku"))[:2] == (0, None)


@pytest.mark.parametrize("raw", [None, "apply"])
def test_mode_apply_default_and_explicit(env, raw):
    if raw:
        set_mode(env, raw)
    else:
        put(env["plugin"] / "config" / "hook-mode.json", {"protectedWrites": "block"})
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    assert updated(run(env, base_input())[1])["model"] == "haiku"


def test_mode_apply_when_hook_mode_file_missing(env):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    assert updated(run(env, base_input())[1])["model"] == "haiku"


# ---------------------------------------------------------------------------
# fail-open
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw", ["", "   ", "not json", "[1,2]", "null",
                                 '{"tool_input": "str", "tool_name": "Agent"}',
                                 '{"tool_name": "Agent"}', '{"tool_name": "Agent", "tool_input": null}'])
def test_malformed_hook_input_fails_open(env, raw):
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    rc, out, _ = run(env, None, raw=raw)
    assert (rc, out) == (0, None)


def test_exception_in_resolution_fails_open(env, monkeypatch, capsys):
    monkeypatch.setattr(mo, "resolve", lambda *a, **k: 1 / 0)
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(
        {"tool_name": "Agent", "tool_input": base_input()})))
    assert mo.main() == 0
    cap = capsys.readouterr()
    assert cap.out == ""
    assert cap.err.strip() == "craftflow_model_override: skipped (ZeroDivisionError)"


def test_project_root_anchored_from_state_subdir_cwd(env):
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    sub = env["project"] / ".craftflow" / "state" / "workflows"
    sub.mkdir(parents=True)
    _, out, _ = run(env, base_input(), cwd=sub)
    assert updated(out)["model"] == "sonnet"


def test_project_config_found_by_walking_up_from_subdir_cwd(env):
    (env["project"] / ".git").mkdir()
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    sub = env["project"] / "src" / "deep"
    sub.mkdir(parents=True)
    _, out, _ = run(env, base_input(), cwd=sub, project_env=False)
    assert updated(out)["model"] == "sonnet"


def test_project_walk_up_stops_at_git_root(env):
    # config above the repo root must not leak into the repo
    (env["tmp"] / ".craftflow").mkdir()
    put(env["tmp"] / ".craftflow" / "models.json", {"roles": {"build": {"model": "sonnet"}}})
    (env["project"] / ".git").mkdir()
    sub = env["project"] / "src"
    sub.mkdir()
    rc, out, _ = run(env, base_input(), cwd=sub, project_env=False)
    assert (rc, out) == (0, None)


def test_claude_project_dir_beats_cwd_walk_up(env):
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    other = env["tmp"] / "other"
    other.mkdir()
    _, out, _ = run(env, base_input(), cwd=other)
    assert updated(out)["model"] == "sonnet"


def test_missing_env_named_user_config_warns_but_missing_default_is_silent(env):
    gone = env["tmp"] / "nope.json"
    rc, out, err = run(env, base_input(), extra_env={"CRAFTFLOW_MODELS_USER_CONFIG": str(gone)})
    assert rc == 0
    assert "nope.json" in out["systemMessage"] and "nope.json" in err
    assert "hookSpecificOutput" not in out
    assert run(env, base_input())[:2] == (0, None)  # default path under fake HOME, absent


def test_warnings_repeat_on_every_dispatch(env):
    user_cfg(env, {"roles": {"wizard": {"model": "haiku"}}})
    assert "wizard" in run(env, base_input())[1]["systemMessage"]
    assert "wizard" in run(env, base_input())[1]["systemMessage"]


# ---------------------------------------------------------------------------
# user config path resolution (mirrors craftflow_context_nudge.user_override_path)
# ---------------------------------------------------------------------------

def test_home_unset_uses_userprofile_end_to_end(env):
    cfgdir = env["tmp"] / "winhome" / ".claude" / "craftflow"
    cfgdir.mkdir(parents=True)
    put(cfgdir / "models.json", {"roles": {"build": {"model": "haiku"}}})
    _, out, _ = run(env, base_input(), drop_env=("HOME",),
                    extra_env={"USERPROFILE": str(env["tmp"] / "winhome")})
    assert updated(out)["model"] == "haiku"


def test_user_config_path_env_override_home_and_pwd_fallback(tmp_path, monkeypatch):
    forced = tmp_path / "x.json"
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
