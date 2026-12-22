#!/usr/bin/env python3
"""craftflow_model_profile.py -- the model slug the Cursor router passes on a Task call, or `inherit`.

Cursor has no hook that rewrites a subagent's model, so the router asks this script per dispatch:
    python3 craftflow_model_profile.py --agent <agent-name> [--cwd DIR]
It reads the same models.json files as craftflow_model_override.py (user, then project), lays the active
profile (CRAFTFLOW_PROFILE, else the project file's `profile`, else the user file's) over each file, and
prints the `cursor_model` of the agent's role (project agents > project roles > user agents > user roles).
Prints `inherit` when nothing applies. Always exits 0: a missing file, bad entry or any error means `inherit`.
"""
from __future__ import annotations

import argparse
import os
import sys

import craftflow_model_override as mo

INHERIT = "inherit"


def pick(agent, environ, cwd):
    name = agent[len(mo.AGENT_PREFIX):] if agent.startswith(mo.AGENT_PREFIX) else agent
    if name not in mo.ROLE_OF_AGENT:
        return INHERIT
    user_cfg, _ = mo.load_config(mo.user_config_path(environ), "user models.json")
    root = mo.project_root(cwd, environ)
    project_cfg, _ = mo.load_config(root.joinpath(*mo.PROJECT_CONFIG_SEGMENTS), "project models.json")
    env_name = environ.get(mo.PROFILE_ENV)
    prof = env_name if mo._valid_profile_name(env_name) else (project_cfg["profile"] or user_cfg["profile"])
    role = mo.ROLE_OF_AGENT[name]
    layers = []
    for cfg in (project_cfg, user_cfg):
        cfg = mo.apply_profile(cfg, prof)
        layers += [cfg["agents"].get(name), cfg["roles"].get(role)]
    for layer in layers:
        if layer and mo.CURSOR_KEY in layer:
            return layer[mo.CURSOR_KEY]
    return INHERIT


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", required=True)
    ap.add_argument("--cwd", default=os.getcwd())
    args = ap.parse_args(argv)
    try:
        print(pick(args.agent, os.environ, args.cwd))
    except (OSError, ValueError, TypeError, LookupError, AttributeError, RuntimeError):
        print(INHERIT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
