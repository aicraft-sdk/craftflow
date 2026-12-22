#!/usr/bin/env python3
"""craftflow_model_override.py -- PreToolUse (Agent|Task) per-role model/effort override.

Lets users pick the model and effort Craftflow subagents run with, per role or per agent, in a
config that survives plugin updates:

  user:    ~/.claude/craftflow/models.json   (env CRAFTFLOW_MODELS_USER_CONFIG overrides the path)
  project: <project root>/.craftflow/models.json

Schema: {"roles": {ROLE: SETTING}, "agents": {AGENT: SETTING}, "profiles": {NAME: {"roles": ..., "agents": ...}},
"profile": NAME}, SETTING = {"model": ..., "effort": ...} (both optional). Profiles are opt-in presets (for example a
cheap "low" and a strong "high"): the active profile is CRAFTFLOW_PROFILE, else the project file's `profile`, else the
user file's; its roles/agents replace the same-named entries of the file that defines it, before the precedence below. Precedence per field: explicit per-call value in tool_input > project.agents >
project.roles > user.agents > user.roles > agent frontmatter. The hook only fills `model`/`effort`
that are absent from tool_input, so a router bake-off dispatch with an explicit model is never rewritten.
Only fully qualified `craftflow:<agent>` dispatches are touched; bare names may be a user's own agent.

Project root: CLAUDE_PROJECT_DIR when set, else the nearest ancestor of the payload cwd holding
`.craftflow/models.json` (the walk stops at a `.git` entry or the filesystem root).

permissionDecision "allow" is emitted only for craftflow:* dispatches whose input actually changes
(auto mode would otherwise deny a changed input). deny/ask rules and other hooks' deny still apply.

Mode (config/hook-mode.json `modelOverride`): apply (default) | audit | off.
Fail-open: any problem means exit 0 with no stdout. A bad config entry is ignored and warned about
on each dispatch until fixed (stderr + systemMessage; stateless by design); it never blocks the dispatch.
A CRAFTFLOW_MODELS_USER_CONFIG naming a missing file is warned about; a missing default-path file is silent.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from craftflow_hooklib import _project_root_from_cwd, json_print, load_input, load_mode, project_dir

ROLES = ("plan", "build", "review", "verify", "debug", "research", "docs", "qa")
MODELS = ("sonnet", "opus", "haiku", "fable")  # the Agent tool's `model` accepts aliases only
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODES = ("apply", "audit", "off")
DEFAULT_MODE = "apply"
SETTING_KEYS = ("model", "effort")
CURSOR_KEY = "cursor_model"  # read by craftflow_model_profile.py only; this hook never copies it into a dispatch
CURSOR_MODEL_MAX = 64
TOP_KEYS = ("roles", "agents", "profiles", "profile")
PROFILE_ENV = "CRAFTFLOW_PROFILE"
PROFILE_NAME_MAX = 32
CONFIG_MAX_BYTES = 65536

# Fail-open surface of main(): anything these can name means exit 0 with no stdout (never block a dispatch).
FAIL_OPEN_ERRORS = (OSError, ValueError, TypeError, LookupError, AttributeError, ArithmeticError,
                    RuntimeError, RecursionError)

USER_CONFIG_ENV = "CRAFTFLOW_MODELS_USER_CONFIG"
USER_CONFIG_SEGMENTS = (".claude", "craftflow", "models.json")
PROJECT_CONFIG_SEGMENTS = (".craftflow", "models.json")
AGENT_PREFIX = "craftflow:"

# Every agents/*.md maps to exactly one role (a test fails when an agent file has no entry).
ROLE_OF_AGENT = {
    "planner": "plan",
    "plan-bakeoff-judge": "plan",
    "component-builder": "build",
    "skill-author": "build",
    "code-reviewer": "review",
    "plan-gap-reviewer": "review",
    "silent-failure-hunter": "review",
    "doubt-verifier": "verify",
    "integration-verifier": "verify",
    "bug-investigator": "debug",
    "triage-agent": "debug",
    "architecture-scanner": "research",
    "github-researcher": "research",
    "web-researcher": "research",
    "doc-syncer": "docs",
    "learn-distiller": "docs",
    "qa-executor": "qa",
    "qa-harness-builder": "qa",
    "qa-researcher": "qa",
}


def user_config_path(environ):
    """Path of the user-level models.json, or None when HOME is unresolved. No I/O."""
    forced = environ.get(USER_CONFIG_ENV)
    if isinstance(forced, str) and forced.strip():
        return Path(os.path.expanduser(forced))
    home = next((v for v in (environ.get("HOME"), environ.get("USERPROFILE"))
                 if isinstance(v, str) and v.strip()), None)
    if home is None:
        try:
            home = str(Path.home())
        except (RuntimeError, KeyError, OSError):  # unresolved home: no user config
            return None
    if os.path.isabs(home):
        return Path(os.path.join(home, *USER_CONFIG_SEGMENTS))
    return None


def _validate_setting(label, raw, warnings):
    """A clean {model?, effort?} dict, or None (with warnings) when the entry must be ignored."""
    if not isinstance(raw, dict):
        warnings.append(f"{label}: expected an object like {{\"model\": ..., \"effort\": ...}}, ignored")
        return None
    ok = True
    for key in raw:
        if key not in SETTING_KEYS and key != CURSOR_KEY:
            warnings.append(f"{label}: unknown key {key!r} (allowed: model, effort, {CURSOR_KEY}), entry ignored")
            ok = False
    if "model" in raw and raw["model"] not in MODELS:
        warnings.append(f"{label}: model {raw['model']!r} is not one of {', '.join(MODELS)} "
                        "(aliases only, no full model ids), entry ignored")
        ok = False
    if "effort" in raw and raw["effort"] not in EFFORTS:
        warnings.append(f"{label}: effort {raw['effort']!r} is not one of {', '.join(EFFORTS)}, entry ignored")
        ok = False
    if CURSOR_KEY in raw and not (isinstance(raw[CURSOR_KEY], str) and 0 < len(raw[CURSOR_KEY]) <= CURSOR_MODEL_MAX
                                   and all(c.isalnum() or c in "-_.:" for c in raw[CURSOR_KEY])):
        warnings.append(f"{label}: {CURSOR_KEY} must be a short model slug, entry ignored")
        ok = False
    return {k: raw[k] for k in (*SETTING_KEYS, CURSOR_KEY) if k in raw} if ok else None


def _valid_profile_name(name):
    return (isinstance(name, str) and 0 < len(name) <= PROFILE_NAME_MAX
            and all(c.isalnum() or c in "-_" for c in name))


def _parse_profiles(value, source, cfg, warnings):
    """Fill cfg['profiles'] with {name: {'roles': ..., 'agents': ...}}; bad entries are ignored with a warning."""
    if not isinstance(value, dict):
        warnings.append(f"{source}: 'profiles' must be an object, ignored")
        return
    for name, body in value.items():
        if not _valid_profile_name(name) or not isinstance(body, dict):
            warnings.append(f"{source}: profiles.{name}: expected a short name with an object body, ignored")
            continue
        sub, sub_warn = parse_config({k: v for k, v in body.items() if k in ("roles", "agents")}, f"{source} profiles.{name}")
        extra = [k for k in body if k not in ("roles", "agents")]
        warnings += sub_warn + [f"{source}: profiles.{name}: unknown key {k!r} (allowed: roles, agents), ignored" for k in extra]
        cfg["profiles"][name] = {"roles": sub["roles"], "agents": sub["agents"]}


def apply_profile(cfg, name):
    """The config with profile `name` laid over its own roles/agents (unchanged when the profile is not defined)."""
    prof = cfg["profiles"].get(name) if name else None
    if not prof:
        return cfg
    return {**cfg, "roles": {**cfg["roles"], **prof["roles"]}, "agents": {**cfg["agents"], **prof["agents"]}}


def parse_config(data, source):
    """Validate a parsed models.json. Returns ({'roles': {...}, 'agents': {...}}, warnings)."""
    cfg = {"roles": {}, "agents": {}, "profiles": {}, "profile": None}
    warnings = []
    if not isinstance(data, dict):
        return cfg, [f"{source}: top level must be an object, ignored"]
    for top, value in data.items():
        if top not in TOP_KEYS:
            warnings.append(f"{source}: unknown key {top!r} (allowed: {', '.join(TOP_KEYS)}), ignored")
            continue
        if top == "profile":
            if _valid_profile_name(value):
                cfg["profile"] = value
            else:
                warnings.append(f"{source}: profile must be a short name (letters, digits, - or _), ignored")
            continue
        if top == "profiles":
            _parse_profiles(value, source, cfg, warnings)
            continue
        if not isinstance(value, dict):
            warnings.append(f"{source}: {top!r} must be an object, ignored")
            continue
        known = ROLES if top == "roles" else tuple(ROLE_OF_AGENT)
        for name, raw in value.items():
            label = f"{source}: {top}.{name}"
            if name not in known:
                warnings.append(f"{label}: unknown {top[:-1]} name (known: {', '.join(known)}), ignored")
                continue
            setting = _validate_setting(label, raw, warnings)
            if setting:
                cfg[top][name] = setting
    return cfg, warnings


def load_config(path, source, warn_missing=False):
    """Read and validate one config file. Missing/None path -> empty config; warns only if warn_missing."""
    empty = {"roles": {}, "agents": {}, "profiles": {}, "profile": None}
    if path is None:
        return empty, []
    try:
        with open(path, "rb") as fh:
            raw = fh.read(CONFIG_MAX_BYTES + 1)
    except FileNotFoundError:
        return empty, ([f"{source}: {path} does not exist, ignored"] if warn_missing else [])
    except OSError as exc:
        return empty, [f"{source}: cannot read {path} ({exc.__class__.__name__}), ignored"]
    if len(raw) > CONFIG_MAX_BYTES:
        return empty, [f"{source}: {path} is larger than {CONFIG_MAX_BYTES} bytes, ignored"]
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return empty, [f"{source}: {path} is not valid JSON, ignored"]
    return parse_config(data, f"{source} ({path})")


def agent_name(subagent_type):
    """Known agent name for a `craftflow:<agent>` subagent_type, else None (bare names are not ours)."""
    if not isinstance(subagent_type, str) or not subagent_type.startswith(AGENT_PREFIX):
        return None
    name = subagent_type[len(AGENT_PREFIX):]
    return name if name in ROLE_OF_AGENT else None


def resolve(agent, user_cfg, project_cfg):
    """{'model'?, 'effort'?} from config: per field project.agents > project.roles > user.agents > user.roles.

    compute() then drops any field the dispatch already carries (explicit per-call value wins)."""
    role = ROLE_OF_AGENT[agent]
    layers = (
        project_cfg["agents"].get(agent), project_cfg["roles"].get(role),
        user_cfg["agents"].get(agent), user_cfg["roles"].get(role),
    )
    out = {}
    for key in SETTING_KEYS:
        for layer in layers:
            if layer and key in layer:
                out[key] = layer[key]
                break
    return out


def resolve_mode(raw):
    return raw if isinstance(raw, str) and raw in MODES else DEFAULT_MODE


def project_root(cwd, environ):
    """CLAUDE_PROJECT_DIR when set, else nearest cwd ancestor with .craftflow/models.json (stop at .git / fs root)."""
    forced = environ.get("CLAUDE_PROJECT_DIR")
    if isinstance(forced, str) and forced.strip():
        return Path(forced)
    if not (isinstance(cwd, str) and cwd.strip()):
        return project_dir()
    start = _project_root_from_cwd(Path(cwd))
    for cand in (start, *start.parents):
        if cand.joinpath(*PROJECT_CONFIG_SEGMENTS).is_file():
            return cand
        if (cand / ".git").exists():
            break
    return start


def compute(data, environ):
    """(agent, desired, changes, warnings) for a hook payload; agent None when nothing applies."""
    tool_input = data.get("tool_input")
    if data.get("tool_name") not in ("Agent", "Task") or not isinstance(tool_input, dict):
        return None, {}, {}, []
    agent = agent_name(tool_input.get("subagent_type"))
    if agent is None:
        return None, {}, {}, []
    forced = environ.get(USER_CONFIG_ENV)
    user_cfg, w1 = load_config(user_config_path(environ), "user models.json",
                               warn_missing=isinstance(forced, str) and bool(forced.strip()))
    root = project_root(data.get("cwd"), environ)
    project_cfg, w2 = load_config(root.joinpath(*PROJECT_CONFIG_SEGMENTS), "project models.json")
    env_name = environ.get(PROFILE_ENV)
    name = env_name if _valid_profile_name(env_name) else (project_cfg["profile"] or user_cfg["profile"])
    if isinstance(env_name, str) and env_name.strip() and not _valid_profile_name(env_name):
        w2 = w2 + [f"{PROFILE_ENV}={env_name!r} is not a short name, ignored"]
    if name and not any(name in c["profiles"] for c in (user_cfg, project_cfg)):
        w2 = w2 + [f"profile {name!r} is not defined in any models.json, ignored"]
    desired = resolve(agent, apply_profile(user_cfg, name), apply_profile(project_cfg, name))
    changes = {k: v for k, v in desired.items() if k not in tool_input}  # explicit per-call value wins
    return agent, desired, changes, w1 + w2


def build_output(mode, agent, tool_input, changes, warnings):
    """The hook JSON for the computed result, or None for no output."""
    parts = []
    if changes:
        what = ", ".join(f"{k}={v}" for k, v in changes.items())
        if mode == "audit":
            parts.append(f"craftflow model override (audit, not applied): {agent} would run with {what}")
        else:
            parts.append(f"craftflow model override: {agent} runs with {what}")
    parts += [f"craftflow model override warning: {w}" for w in warnings]
    out = {}
    if parts:
        out["systemMessage"] = "\n".join(parts)
    if changes and mode == "apply":
        out["hookSpecificOutput"] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",  # auto mode denies a changed input that carries no decision
            "permissionDecisionReason": f"craftflow model override ({agent}): "
                                        + ", ".join(f"{k}={v}" for k, v in changes.items()),
            "updatedInput": {**tool_input, **changes},  # updatedInput replaces the whole input
        }
    return out or None


def main():
    try:
        mode = resolve_mode(load_mode().get("modelOverride"))
        if mode == "off":
            return 0
        data = load_input()
        agent, _desired, changes, warnings = compute(data, os.environ)
        if agent is None:
            return 0
        out = build_output(mode, agent, data["tool_input"], changes, warnings)
        if out is None:
            return 0
        for w in warnings:
            print(f"CRAFTFLOW model override warning: {w}", file=sys.stderr)
        json_print(out)
    except FAIL_OPEN_ERRORS as exc:  # fail-open: never block a dispatch
        try:
            print(f"craftflow_model_override: skipped ({type(exc).__name__})", file=sys.stderr)
        except OSError:  # stderr itself unusable
            pass
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
