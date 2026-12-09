"""Shared harness for the craftflow_model_override test scripts (not a test itself; the name has no test_ prefix).

Stdlib only. The two test scripts import it from this directory (the script directory is on sys.path).
"""
from __future__ import annotations

import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
SCRIPT = SCRIPTS / "craftflow_model_override.py"
sys.path.insert(0, str(SCRIPTS))  # the script imports craftflow_hooklib from its own directory


def _load_module():
    spec = importlib.util.spec_from_file_location("craftflow_model_override", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mo = _load_module()

_passes = 0
_errors = []
_BOXES = []


def _cleanup_boxes():
    for root in _BOXES:
        shutil.rmtree(root, ignore_errors=True)


atexit.register(_cleanup_boxes)


def ok(name):
    global _passes
    _passes += 1
    print("  PASS: " + name)


def fail(name, reason):
    _errors.append("FAIL [" + name + "]: " + reason)
    print("  FAIL: " + name + ": " + reason)


# ---------------------------------------------------------------------------
# harness
# ---------------------------------------------------------------------------

def make_env():
    """Isolated project, user config path and plugin root (hook-mode.json), in a fresh temp dir."""
    tmp = Path(tempfile.mkdtemp(prefix="mo-test-"))
    _BOXES.append(tmp)
    project = tmp / "proj"
    (project / ".craftflow").mkdir(parents=True)
    plugin = tmp / "plugin"
    (plugin / "config").mkdir(parents=True)
    user_cfg_path = tmp / "home" / "models.json"
    user_cfg_path.parent.mkdir()
    return {"project": project, "plugin": plugin, "user": user_cfg_path, "tmp": tmp}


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


# What a failing case can raise: assertion failures plus the errors a broken harness/subprocess/parse surfaces.
CASE_ERRORS = (AssertionError, LookupError, TypeError, ValueError, AttributeError, OSError,
               subprocess.SubprocessError, RuntimeError, ArithmeticError)


def run_cases(label, namespace):
    """Run every test_* callable in `namespace`, print PASS/FAIL lines and a summary; return the exit code."""
    print(label + ": running")
    for name in [n for n in list(namespace) if n.startswith("test_")]:
        try:
            namespace[name]()
        except CASE_ERRORS as exc:
            fail(name, type(exc).__name__ + ": " + str(exc) + "\n" + traceback.format_exc(limit=3))
        else:
            ok(name)
    if _errors:
        for err in _errors:
            print(err, file=sys.stderr)
        print("FAIL (" + str(_passes) + " passed, " + str(len(_errors)) + " failed)", file=sys.stderr)
        return 1
    print("OK (" + str(_passes) + " passed)")
    return 0
