#!/usr/bin/env python3
"""Tests for craftflow_model_override.py, part 1: core behavior, precedence, invalid entries, modes.

Standalone script (stdlib only, no pytest).
Run: python3 tests/fixtures/test_craftflow_model_override.py
"""
from __future__ import annotations

from model_override_harness import (  # the script directory is on sys.path when run as a script
    base_input, make_env, project_cfg, put, run, run_cases, set_mode, updated, user_cfg,
)


# ---------------------------------------------------------------------------
# core behavior
# ---------------------------------------------------------------------------

def test_no_config_no_output():
    env = make_env()
    rc, out, err = run(env, base_input())
    assert (rc, out) == (0, None)


def test_role_sets_model_and_effort_with_full_input_preserved():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    ti = base_input(run_in_background=True, extra={"nested": [1, 2]})
    rc, out, _ = run(env, ti)
    assert rc == 0
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert hso["permissionDecision"] == "allow"
    assert hso["permissionDecisionReason"]
    assert hso["updatedInput"] == {**ti, "model": "haiku", "effort": "low"}


def test_task_tool_name_also_handled():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    rc, out, _ = run(env, base_input(), tool_name="Task")
    assert updated(out)["model"] == "haiku"


def test_other_tool_names_ignored():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    rc, out, _ = run(env, base_input(), tool_name="Bash")
    assert out is None


def test_model_only_setting_leaves_effort_alone():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    _, out, _ = run(env, base_input(effort="high"))
    assert updated(out) == {**base_input(effort="high"), "model": "haiku"}


def test_explicit_model_kept_while_missing_effort_is_filled():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    _, out, _ = run(env, base_input(model="opus"))
    assert updated(out) == {**base_input(), "model": "opus", "effort": "low"}


def test_explicit_effort_kept_while_missing_model_is_filled():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    _, out, _ = run(env, base_input(effort="high"))
    assert updated(out) == {**base_input(), "model": "haiku", "effort": "high"}


def test_bakeoff_candidate_with_explicit_model_is_left_alone():
    env = make_env()
    user_cfg(env, {"roles": {"plan": {"model": "haiku"}}})
    rc, out, _ = run(env, base_input(subagent_type="craftflow:planner", model="opus"))
    assert (rc, out) == (0, None)


def test_unchanged_input_emits_nothing():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    rc, out, _ = run(env, base_input(model="haiku", effort="low"))
    assert (rc, out) == (0, None)


def test_bare_agent_name_is_not_touched():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}, "review": {"model": "haiku"}}})
    for st in ("component-builder", "code-reviewer"):
        rc, out, _ = run(env, base_input(subagent_type=st))
        assert (rc, out) == (0, None), st


def test_non_craftflow_subagents_untouched():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}, "agents": {"general-purpose": {"model": "haiku"}}})
    for st in ("general-purpose", "Explore", "other:component-builder", "craftflow:nonexistent", "", None, 5):
        ti = base_input()
        ti["subagent_type"] = st
        rc, out, _ = run(env, ti)
        assert (rc, out) == (0, None), repr(st)


def test_missing_subagent_type_untouched():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    rc, out, _ = run(env, {"prompt": "x", "description": "y"})
    assert (rc, out) == (0, None)


# ---------------------------------------------------------------------------
# precedence
# ---------------------------------------------------------------------------

def test_agent_beats_role_in_same_file():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}},
                   "agents": {"component-builder": {"model": "opus"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "opus"


def test_project_role_beats_user_role():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "sonnet"


def test_user_agent_beats_project_role_not_vice_versa():
    env = make_env()
    # project.agents > project.roles > user.agents > user.roles
    user_cfg(env, {"agents": {"component-builder": {"model": "opus"}}})
    project_cfg(env, {"roles": {"build": {"model": "sonnet"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "sonnet"


def test_project_agent_beats_everything():
    env = make_env()
    user_cfg(env, {"agents": {"component-builder": {"model": "opus"}}, "roles": {"build": {"model": "haiku"}}})
    project_cfg(env, {"agents": {"component-builder": {"model": "fable"}}, "roles": {"build": {"model": "sonnet"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "fable"


def test_model_and_effort_resolve_independently():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "max"}}})
    project_cfg(env, {"agents": {"component-builder": {"effort": "low"}}})
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "haiku"
    assert updated(out)["effort"] == "low"


def test_role_applies_to_every_agent_in_role_but_agent_entry_only_to_itself():
    env = make_env()
    project_cfg(env, {"roles": {"verify": {"model": "haiku"}},
                      "agents": {"doubt-verifier": {"model": "opus"}}})
    _, o1, _ = run(env, base_input(subagent_type="craftflow:doubt-verifier"))
    _, o2, _ = run(env, base_input(subagent_type="craftflow:integration-verifier"))
    assert updated(o1)["model"] == "opus"
    assert updated(o2)["model"] == "haiku"


# ---------------------------------------------------------------------------
# invalid entries: ignored, warned once, never blocking
# ---------------------------------------------------------------------------

def test_full_model_id_rejected_with_warning():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "claude-sonnet-4-5"}}})
    rc, out, err = run(env, base_input())
    assert rc == 0
    assert "hookSpecificOutput" not in out
    assert "claude-sonnet-4-5" in out["systemMessage"]
    assert "claude-sonnet-4-5" in err


def test_entry_with_bad_value_ignored_wholesale_and_lower_layer_used():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    project_cfg(env, {"roles": {"build": {"model": "sonnet", "effort": "turbo"}}})
    _, out, err = run(env, base_input())
    assert updated(out) == {**base_input(), "model": "haiku"}
    assert "turbo" in out["systemMessage"]
    assert "turbo" in err


def test_unknown_role_agent_and_key_warn_and_are_ignored():
    env = make_env()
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


def test_warning_emitted_once_per_problem():
    env = make_env()
    user_cfg(env, {"roles": {"wizard": {"model": "haiku"}}})
    _, out, err = run(env, base_input())
    assert out["systemMessage"].count("wizard") == 1
    assert err.count("wizard") == 1


def test_malformed_config_never_blocks():
    env = make_env()
    for content in ("{not json", "[]", '"str"', "null", '{"roles": []}',
                    '{"roles": {"build": "haiku"}}', '{"agents": {"planner": null}}'):
        user_cfg(env, content)
        rc, out, _ = run(env, base_input())
        assert rc == 0, content
        assert out is None or "hookSpecificOutput" not in out, content


def test_invalid_project_does_not_discard_valid_user():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    project_cfg(env, "{broken")
    _, out, _ = run(env, base_input())
    assert updated(out)["model"] == "haiku"
    assert "models.json" in out["systemMessage"]


# ---------------------------------------------------------------------------
# modes
# ---------------------------------------------------------------------------

def test_mode_off_does_nothing():
    env = make_env()
    set_mode(env, "off")
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    assert run(env, base_input())[:2] == (0, None)


def test_mode_audit_emits_only_system_message():
    env = make_env()
    set_mode(env, "audit")
    user_cfg(env, {"roles": {"build": {"model": "haiku", "effort": "low"}}})
    rc, out, _ = run(env, base_input())
    assert rc == 0
    assert "hookSpecificOutput" not in out
    assert "haiku" in out["systemMessage"] and "low" in out["systemMessage"]
    assert "component-builder" in out["systemMessage"]


def test_mode_audit_unchanged_emits_nothing():
    env = make_env()
    set_mode(env, "audit")
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    assert run(env, base_input(model="haiku"))[:2] == (0, None)


def test_mode_apply_default_and_explicit():
    for raw in (None, "apply"):
        env = make_env()
        if raw:
            set_mode(env, raw)
        else:
            put(env["plugin"] / "config" / "hook-mode.json", {"protectedWrites": "block"})
        user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
        assert updated(run(env, base_input())[1])["model"] == "haiku", raw


def test_mode_apply_when_hook_mode_file_missing():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "haiku"}}})
    assert updated(run(env, base_input())[1])["model"] == "haiku"


if __name__ == "__main__":
    raise SystemExit(run_cases("test_craftflow_model_override", globals()))
