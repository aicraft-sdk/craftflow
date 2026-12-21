#!/usr/bin/env python3
"""Tests for craftflow_model_override.py profiles: opt-in presets selected by CRAFTFLOW_PROFILE or a `profile` key.

Standalone script (stdlib only, no pytest).
Run: python3 tests/fixtures/test_craftflow_model_profiles.py
"""
from __future__ import annotations

from model_override_harness import base_input, make_env, project_cfg, run, run_cases, updated, user_cfg

LOW = {"low": {"roles": {"build": {"model": "haiku", "effort": "low"}}}}


def test_profile_key_replaces_the_role_setting():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "opus"}}, "profiles": LOW, "profile": "low"})
    ti = updated(run(env, base_input())[1])
    assert (ti["model"], ti["effort"]) == ("haiku", "low")


def test_no_profile_selected_keeps_the_base_roles():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "opus"}}, "profiles": LOW})
    assert updated(run(env, base_input())[1])["model"] == "opus"


def test_env_var_selects_and_beats_the_file_key():
    env = make_env()
    both = {**LOW, "high": {"roles": {"build": {"model": "opus", "effort": "xhigh"}}}}
    user_cfg(env, {"profiles": both, "profile": "low"})
    ti = updated(run(env, base_input(), extra_env={"CRAFTFLOW_PROFILE": "high"})[1])
    assert (ti["model"], ti["effort"]) == ("opus", "xhigh")


def test_project_profile_key_beats_user_key():
    env = make_env()
    user_cfg(env, {"profiles": LOW, "profile": "low"})
    project_cfg(env, {"profiles": {"low": {"roles": {"build": {"model": "sonnet"}}}}, "profile": "low"})
    assert updated(run(env, base_input())[1])["model"] == "sonnet"


def test_unknown_profile_warns_and_changes_nothing():
    env = make_env()
    user_cfg(env, {"roles": {"build": {"model": "opus"}}, "profile": "ghost"})
    rc, out, err = run(env, base_input())
    assert updated(out)["model"] == "opus"
    assert "ghost" in out["systemMessage"] and "ghost" in err


def test_bad_profile_entry_is_ignored_with_a_warning():
    env = make_env()
    user_cfg(env, {"profiles": {"low": {"roles": {"build": {"model": "gpt-9"}}}}, "profile": "low"})
    rc, out, _ = run(env, base_input())
    assert rc == 0 and "gpt-9" in out["systemMessage"] and "hookSpecificOutput" not in out


def test_explicit_per_call_model_still_wins():
    env = make_env()
    user_cfg(env, {"profiles": LOW, "profile": "low"})
    ti = updated(run(env, base_input(model="opus"))[1])
    assert ti["model"] == "opus" and ti["effort"] == "low"


if __name__ == "__main__":
    raise SystemExit(run_cases("test_craftflow_model_profiles", globals()))
