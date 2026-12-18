#!/usr/bin/env python3
"""craftflow_budget: opt-in hard budgets (cost, turns, subagents, wall time) per session.

Config (both optional, inert without one):

  user:    ~/.claude/craftflow/budget.json   (env CRAFTFLOW_BUDGET_USER_CONFIG overrides the path)
  project: <project root>/.craftflow/budget.json

Schema: {"max_cost_usd": 5, "max_turns": 80, "max_subagents": 20, "max_wall_minutes": 120,
         "warn_at": 0.8}. Every key is optional. The two files merge per key by the STRICTER value
(smaller limit, earlier warn_at), so a project can tighten a user cap but never loosen it.
A per-session extension (`extend`, written by the /craftflow:budget command) is added after the merge
and lives only in that session's state file, so the config files stay the source of truth.

Tiers: none -> warn (any limit at or past warn_at) -> exceeded (any limit reached).
Cost is an ESTIMATE from config/model-prices.json. A model without a price makes the cost unknown:
it is then never compared (the turn, subagent and wall limits still apply) and the status says so.
Cost is read from the transcript and the hook events log, so it lags by about one model call and a
cap can overshoot by that much.

Pure core (no I/O, no clock, no env):

  parse_config(data, source)          -> (limits, warnings)
  merge_limits(user, project)         -> limits (stricter wins)
  apply_extension(limits, extension)  -> limits
  evaluate(limits, usage)             -> {"level", "items", "cost_unknown"}

I/O shell (fail-open: a broken meter must never block a session):

  load_limits(data, environ)          -> (limits, warnings)
  gather_usage(data, now)             -> usage dict
  main(argv)                          CLI: `--status`, `--extend`, `--json`
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

KEYS = ("max_cost_usd", "max_turns", "max_subagents", "max_wall_minutes")
USAGE_OF = {"max_cost_usd": "cost_usd", "max_turns": "turns",
            "max_subagents": "subagents", "max_wall_minutes": "wall_minutes"}
LEVELS = ("none", "warn", "exceeded")
DEFAULT_WARN_AT = 0.8
WARN_AT_RANGE = (0.5, 0.99)
CONFIG_MAX_BYTES = 65536
MODES = ("enforce", "audit", "off")
DEFAULT_MODE = "enforce"
USER_CONFIG_ENV = "CRAFTFLOW_BUDGET_USER_CONFIG"
USER_CONFIG_SEGMENTS = (".claude", "craftflow", "budget.json")
PROJECT_CONFIG_SEGMENTS = (".craftflow", "budget.json")
STATE_DIRNAME = "budget"
SESSION_RE_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


# ---------------------------------------------------------------------------
# Pure core
# ---------------------------------------------------------------------------

def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def resolve_mode(raw):
    return raw if raw in MODES else DEFAULT_MODE


def parse_config(data, source):
    """Validate a parsed budget.json. Returns (limits, warnings); bad entries are ignored with a warning."""
    limits = {}
    warnings = []
    if not isinstance(data, dict):
        return limits, [source + ": top level must be an object, ignored"]
    for key, value in data.items():
        if key in KEYS:
            if _is_number(value) and value > 0 and value != float("inf"):
                limits[key] = float(value) if key == "max_cost_usd" else int(value)
            else:
                warnings.append(source + ": " + key + " must be a positive number, ignored")
        elif key == "warn_at":
            if _is_number(value) and WARN_AT_RANGE[0] <= value <= WARN_AT_RANGE[1]:
                limits[key] = float(value)
            else:
                warnings.append(source + ": warn_at must be between "
                                + str(WARN_AT_RANGE[0]) + " and " + str(WARN_AT_RANGE[1]) + ", ignored")
        else:
            warnings.append(source + ": unknown key " + repr(key) + ", ignored")
    return limits, warnings


def merge_limits(user, project):
    """Per key the STRICTER value wins (smaller limit; earlier warn_at). Neither input is mutated."""
    out = dict(user)
    for key, value in project.items():
        out[key] = min(value, out.get(key, value))
    return out


def apply_extension(limits, extension):
    """Add a per-session extension to the merged limits. Only keys that already have a limit grow."""
    out = dict(limits)
    if isinstance(extension, dict):
        for key in KEYS:
            add = extension.get(key)
            if key in out and _is_number(add) and add > 0:
                out[key] = out[key] + (float(add) if key == "max_cost_usd" else int(add))
    return out


def has_limits(limits):
    return any(key in limits for key in KEYS)


def evaluate(limits, usage):
    """Tier and per-limit detail for one session's usage. Unknown usage (None) is never a hit."""
    warn_at = limits.get("warn_at", DEFAULT_WARN_AT)
    items = []
    level = "none"
    cost_unknown = False
    for key in KEYS:
        limit = limits.get(key)
        if limit is None:
            continue
        used = usage.get(USAGE_OF[key])
        if used is None:
            if key == "max_cost_usd":
                cost_unknown = True
            items.append({"limit": key, "max": limit, "used": None, "ratio": None, "level": "none"})
            continue
        ratio = used / limit
        item_level = "exceeded" if ratio >= 1 else "warn" if ratio >= warn_at else "none"
        items.append({"limit": key, "max": limit, "used": used, "ratio": ratio, "level": item_level})
        if LEVELS.index(item_level) > LEVELS.index(level):
            level = item_level
    return {"level": level, "items": items, "cost_unknown": cost_unknown}


def describe(result):
    """One line naming each limit that is warn or exceeded (empty string when none)."""
    parts = []
    for item in result["items"]:
        if item["level"] == "none":
            continue
        used = item["used"]
        shown_used = "$" + format(used, ".2f") if item["limit"] == "max_cost_usd" else format(used, "g")
        shown_max = "$" + format(item["max"], ".2f") if item["limit"] == "max_cost_usd" else format(item["max"], "g")
        parts.append(item["limit"] + " " + shown_used + " of " + shown_max)
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# I/O shell
# ---------------------------------------------------------------------------

def user_config_path(environ):
    forced = environ.get(USER_CONFIG_ENV)
    if isinstance(forced, str) and forced.strip():
        return Path(os.path.expanduser(forced))
    home = next((v for v in (environ.get("HOME"), environ.get("USERPROFILE"))
                 if isinstance(v, str) and v.strip()), None)
    if home is None:
        try:
            home = str(Path.home())
        except (RuntimeError, KeyError, OSError):
            return None
    return Path(os.path.join(home, *USER_CONFIG_SEGMENTS)) if os.path.isabs(home) else None


def _read_config(path, source):
    if path is None:
        return {}, []
    try:
        if not path.is_file():
            return {}, []
        if path.stat().st_size > CONFIG_MAX_BYTES:
            return {}, [source + ": larger than " + str(CONFIG_MAX_BYTES) + " bytes, ignored"]
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, [source + ": unreadable (" + type(exc).__name__ + "), ignored"]
    return parse_config(data, source)


def project_root(cwd, environ):
    """CLAUDE_PROJECT_DIR, else the nearest ancestor of cwd with .craftflow/budget.json (stop at .git)."""
    forced = environ.get("CLAUDE_PROJECT_DIR")
    if isinstance(forced, str) and forced.strip():
        return Path(forced)
    start = Path(cwd) if isinstance(cwd, str) and cwd else Path.cwd()
    for candidate in (start, *start.parents):
        if candidate.joinpath(*PROJECT_CONFIG_SEGMENTS).is_file():
            return candidate
        if candidate.joinpath(".git").exists():
            return candidate
    return start


def load_limits(data, environ):
    """(limits, warnings, root) merged from the user and project files. Missing files are silent."""
    root = project_root(data.get("cwd") if isinstance(data, dict) else None, environ)
    user, w1 = _read_config(user_config_path(environ), "user budget.json")
    project, w2 = _read_config(root.joinpath(*PROJECT_CONFIG_SEGMENTS), "project budget.json")
    return merge_limits(user, project), w1 + w2, root


def _safe_session(session_id):
    return isinstance(session_id, str) and 0 < len(session_id) <= 128 and set(session_id) <= SESSION_RE_CHARS


def session_state_path(root, session_id):
    if not _safe_session(session_id):
        return None
    return root / ".craftflow" / "state" / STATE_DIRNAME / (session_id + ".json")


def read_state(root, session_id):
    path = session_state_path(root, session_id)
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(root, session_id, state):
    """Persist the session state (atomic replace). Returns the path, or None when the id is unsafe."""
    path = session_state_path(root, session_id)
    if path is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    os.replace(str(tmp), str(path))
    return path


def read_extension(root, session_id):
    ext = read_state(root, session_id).get("extension")
    return ext if isinstance(ext, dict) else {}


def write_extension(root, session_id, extension):
    """Store a per-session extension, keeping the rest of the session state."""
    state = read_state(root, session_id)
    state["extension"] = extension
    return write_state(root, session_id, state)


def gather_usage(data, log_path=None, prices=None):
    """{cost_usd, turns, subagents, wall_minutes} for the session in the hook payload.

    Main conversation from its transcript, subagents from `agent_usage` rows in the events log.
    A value that cannot be measured is None (never a guess). Never raises.
    """
    usage = {"cost_usd": None, "turns": None, "subagents": None, "wall_minutes": None}
    try:
        import craftflow_model_report as cmr
        import craftflow_session_cost as csc
        from craftflow_transcript_usage import summarize_transcript

        summary = summarize_transcript(data.get("transcript_path"), want_final_text=False)
        if summary.get("error"):
            return usage
        usage["turns"] = summary.get("turns")
        duration = summary.get("duration_s")
        usage["wall_minutes"] = duration / 60.0 if isinstance(duration, (int, float)) else None
        price_models = (prices or {}).get("models") if isinstance(prices, dict) else None
        main_cost = None
        if isinstance(price_models, dict):
            main_cost, _ = csc._cost_of(summary.get("models"), price_models)
        sub_cost, subs = 0.0, 0
        sid = data.get("session_id")
        if log_path and os.path.isfile(log_path) and isinstance(sid, str) and sid:
            rows = [row for _e, row in cmr.iter_log_rows(log_path, events=("agent_usage",))
                    if row.get("session_id") == sid and not row.get("error")]
            for row in cmr._dedupe_last_wins(rows):
                subs += 1
                if isinstance(price_models, dict):
                    cost, _ = csc._cost_of(row.get("models"), price_models)
                    sub_cost = csc._add(sub_cost, cost)
        usage["subagents"] = subs
        usage["cost_usd"] = csc._add(main_cost, sub_cost)
    except Exception:
        pass
    return usage


def _format_status(limits, result, usage, warnings):
    lines = []
    if not has_limits(limits):
        lines.append("No budget set (create ~/.claude/craftflow/budget.json or .craftflow/budget.json).")
    for item in result["items"]:
        used = "unknown" if item["used"] is None else format(item["used"], ".2f" if item["limit"] == "max_cost_usd" else "g")
        lines.append(item["limit"] + ": " + used + " / " + format(item["max"], "g") + " [" + item["level"] + "]")
    if result["cost_unknown"]:
        lines.append("cost is unknown for this session (a model has no price); the other limits still apply")
    lines += ["warning: " + w for w in warnings]
    return "\n".join(lines) + "\n"


def main(argv=None):
    import argparse

    ap = argparse.ArgumentParser(description="Show or extend this session's hard budget.")
    ap.add_argument("--transcript", help="transcript .jsonl of the session to measure")
    ap.add_argument("--session-id")
    ap.add_argument("--cwd")
    ap.add_argument("--extend", nargs=2, metavar=("LIMIT", "AMOUNT"),
                    help="add AMOUNT to LIMIT (one of " + ", ".join(KEYS) + ") for this session only")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    environ = dict(os.environ)
    data = {"transcript_path": args.transcript, "session_id": args.session_id, "cwd": args.cwd or os.getcwd()}
    limits, warnings, root = load_limits(data, environ)
    if args.extend:
        key, raw = args.extend
        try:
            amount = float(raw)
        except ValueError:
            amount = -1.0
        if key not in KEYS or amount <= 0 or amount == float("inf") or amount != amount:
            print("craftflow_budget: --extend needs a limit name from " + ", ".join(KEYS) + " and a positive amount",
                  file=sys.stderr)
            return 2
        ext = read_extension(root, args.session_id)
        ext[key] = ext.get(key, 0) + amount
        if write_extension(root, args.session_id, ext) is None:
            print("craftflow_budget: --extend needs a valid --session-id", file=sys.stderr)
            return 2
    limits = apply_extension(limits, read_extension(root, args.session_id))
    import craftflow_hooklib as hooklib
    prices = None
    try:
        with open(str(hooklib.plugin_config_dir() / "model-prices.json"), "r", encoding="utf-8") as fh:
            prices = json.load(fh)
    except (OSError, ValueError):
        pass
    usage = gather_usage(data, str(hooklib.state_root(root) / "craftflow-hook-events.log"), prices)
    result = evaluate(limits, usage)
    if args.json:
        sys.stdout.write(json.dumps({"limits": limits, "usage": usage, "result": result, "warnings": warnings},
                                    indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write(_format_status(limits, result, usage, warnings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
