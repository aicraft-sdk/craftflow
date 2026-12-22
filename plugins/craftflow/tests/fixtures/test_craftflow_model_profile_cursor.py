#!/usr/bin/env python3
"""Tests for craftflow_model_profile.py (the Cursor side of model profiles). Stdlib only.
Run: python3 tests/fixtures/test_craftflow_model_profile_cursor.py
"""
from __future__ import annotations

import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "craftflow_model_profile.py"
OVERRIDE = Path(__file__).resolve().parents[2] / "scripts" / "craftflow_model_override.py"
FAILS = []


def check(name, ok, detail=""):
    print(("  PASS: " if ok else "  FAIL: ") + name + ("" if ok else f" -- {detail}"))
    if not ok:
        FAILS.append(name)


def pick(cfg, agent="component-builder", env_extra=None):
    d = Path(tempfile.mkdtemp(prefix="mp-"))
    path = d / "user.json"
    if cfg is not None:
        path.write_text(json.dumps(cfg), encoding="utf-8")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(d), "CRAFTFLOW_MODELS_USER_CONFIG": str(path),
           "CLAUDE_PROJECT_DIR": str(d), **(env_extra or {})}
    r = subprocess.run([sys.executable, str(SCRIPT), "--agent", agent, "--cwd", str(d)],
                       capture_output=True, text=True, env=env)
    return r.returncode, r.stdout.strip()


LOW = {"profiles": {"low": {"roles": {"build": {"cursor_model": "composer-2"}}}}}
check("no config prints inherit", pick(None) == (0, "inherit"))
check("profile not selected prints inherit", pick(LOW) == (0, "inherit"))
check("profile key selects the slug", pick({**LOW, "profile": "low"}) == (0, "composer-2"))
check("env var selects the slug", pick(LOW, env_extra={"CRAFTFLOW_PROFILE": "low"}) == (0, "composer-2"))
check("craftflow: prefix accepted", pick({**LOW, "profile": "low"}, "craftflow:component-builder") == (0, "composer-2"))
check("other role stays inherit", pick({**LOW, "profile": "low"}, "code-reviewer") == (0, "inherit"))
check("unknown agent prints inherit", pick({**LOW, "profile": "low"}, "nope") == (0, "inherit"))
check("bad slug is ignored", pick({"profiles": {"low": {"roles": {"build": {"cursor_model": "a b;rm"}}}}, "profile": "low"}) == (0, "inherit"))
check("garbage config prints inherit", pick([1, 2]) == (0, "inherit"))

sys.path.insert(0, str(OVERRIDE.parent))
mo = importlib.import_module("craftflow_model_override")

cfg, _ = mo.parse_config({"roles": {"build": {"model": "haiku", "cursor_model": "composer-2"}}}, "t")
check("the Claude hook never copies cursor_model into a dispatch",
      mo.resolve("component-builder", cfg, {"roles": {}, "agents": {}}) == {"model": "haiku"})
print("OK" if not FAILS else f"FAIL ({len(FAILS)})")
raise SystemExit(1 if FAILS else 0)
