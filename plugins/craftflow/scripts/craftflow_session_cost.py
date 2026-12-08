#!/usr/bin/env python3
"""craftflow_session_cost: per-session cost meter (main chain plus subagents).

The SubagentStop hook already logs one `agent_usage` row per subagent. This adds
the main conversation: the Stop hook (craftflow_stop_persist.py) logs a
`session_usage` row with the main transcript's token totals at the end of each
turn, cumulative, so the last row per session wins.

Pure core (no I/O, no clock, no env):

  session_usage_payload(data, summary, mode)          -> log payload (no "event" key)
  aggregate_sessions(session_rows, usage_rows, prices) -> report dict

I/O shell:

  log_session_usage(data, mode)  called from the Stop hook; fail-open, never raises
  main(argv)                     CLI: text table or --json

Costs are ESTIMATES from config/model-prices.json via craftflow_model_report:
an unknown model gives None, never a guessed value. Set `sessionUsageTelemetry`
to "off" in config/hook-mode.json to stop logging.
"""
from __future__ import annotations

import json
import os

import craftflow_model_report as cmr

SCHEMA_VERSION = 1


def session_usage_payload(data, summary, mode):
    """Build the `session_usage` log payload. DD-2: never an "event" key."""
    row = {
        "schema": SCHEMA_VERSION,
        "session_id": data.get("session_id") or None,
        "stop_hook_active": bool(data.get("stop_hook_active", False)),
        "mode": mode,
    }
    row.update({k: v for k, v in summary.items() if k != "event"})
    return row


def _cost_of(models, price_models):
    """(cost or None, usage totals) for one row's `models` dict."""
    total = cmr._empty_usage()
    costs = []
    if not isinstance(models, dict) or not models:
        return None, total
    for raw_model, bucket in models.items():
        if not isinstance(bucket, dict):
            continue
        usage = cmr._empty_usage()
        cmr._add_usage(usage, bucket)
        cmr._add_usage(total, bucket)
        costs.append(cmr.estimate_cost(usage, price_models.get(cmr.normalize_model_id(raw_model))))
    if not costs or any(c is None for c in costs):
        return None, total
    return sum(costs), total


def _add(a, b):
    return None if a is None or b is None else a + b


def aggregate_sessions(session_rows, usage_rows, prices):
    """Join the last `session_usage` row per session with its deduped `agent_usage` rows."""
    prices = prices if isinstance(prices, dict) else {}
    price_models = prices.get("models") if isinstance(prices.get("models"), dict) else {}

    main = {}
    for row in session_rows:
        sid = row.get("session_id") if isinstance(row, dict) else None
        if isinstance(sid, str) and sid:
            main[sid] = row  # cumulative: last wins

    subs = {}
    for row in cmr._dedupe_last_wins(usage_rows):
        sid = row.get("session_id")
        if isinstance(sid, str) and sid and not row.get("error"):
            subs.setdefault(sid, []).append(row)

    sessions = []
    for sid in sorted(set(main) | set(subs)):
        mrow = main.get(sid)
        main_cost, main_usage = _cost_of(mrow.get("models"), price_models) if mrow else (None, cmr._empty_usage())
        sub_cost = 0.0
        usage = dict(main_usage)
        for srow in subs.get(sid, []):
            cost, su = _cost_of(srow.get("models"), price_models)
            sub_cost = _add(sub_cost, cost)
            cmr._add_usage(usage, su)
        tokens = cmr._total_tokens(usage)
        sessions.append({
            "session_id": sid,
            "main_cost_usd": main_cost,
            "subagent_cost_usd": sub_cost,
            "total_cost_usd": _add(main_cost, sub_cost),
            "main_turns": (mrow or {}).get("turns"),
            "subagents": len(subs.get(sid, [])),
            "tokens": tokens,
            "cache_read_share": (usage["cache_read_input_tokens"] / tokens) if tokens else 0.0,
        })
    sessions.sort(key=lambda r: (r["total_cost_usd"] is None, -(r["total_cost_usd"] or 0.0), r["session_id"]))

    known = [r["total_cost_usd"] for r in sessions if r["total_cost_usd"] is not None]
    return {
        "sessions": sessions,
        "totals": {
            "sessions": len(sessions),
            "priced_sessions": len(known),
            "total_cost_usd": sum(known) if known else None,
            "mean_cost_usd": (sum(known) / len(known)) if known else None,
        },
        "price_label": prices.get("label"),
    }


def _money(value):
    return "n/a" if value is None else "$" + format(value, ".2f")


def format_text(report):
    lines = ["Craftflow session cost (" + str(report.get("price_label") or "ESTIMATE") + ")", ""]
    lines.append("session | total | main | subagents | turns | subagent runs | cache-read share")
    for r in report["sessions"]:
        lines.append(" | ".join([
            r["session_id"], _money(r["total_cost_usd"]), _money(r["main_cost_usd"]),
            _money(r["subagent_cost_usd"]), str(r["main_turns"] if r["main_turns"] is not None else "n/a"),
            str(r["subagents"]), format(r["cache_read_share"], ".0%"),
        ]))
    t = report["totals"]
    lines += ["", "sessions " + str(t["sessions"]) + ", priced " + str(t["priced_sessions"])
              + ", total " + _money(t["total_cost_usd"]) + ", mean " + _money(t["mean_cost_usd"])]
    return "\n".join(lines) + "\n"


def log_session_usage(data, mode):
    """Stop-hook side: summarize the main transcript and log it. Fail-open: never raises."""
    try:
        raw = (mode or {}).get("sessionUsageTelemetry", "audit")
        if raw == "off":
            return
        mode_str = raw if raw == "audit" else "audit-unrecognized-config-value"
        from craftflow_hooklib import log_event
        from craftflow_transcript_usage import summarize_transcript

        summary = summarize_transcript(data.get("transcript_path"), want_final_text=False)
        log_event("session_usage", session_usage_payload(data, summary, mode_str))
    except Exception:  # telemetry is fail-open by design
        pass


def main(argv=None):
    import argparse
    import sys

    ap = argparse.ArgumentParser(description="Per-session cost meter: main conversation plus subagents.")
    ap.add_argument("--log", help="hook events log (default: this project's .craftflow/state log)")
    ap.add_argument("--prices", help="price table (default: config/model-prices.json)")
    ap.add_argument("--since", help="only rows with ts >= this ISO string")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if not (args.log and args.prices):
        import craftflow_hooklib as hooklib
        log = args.log or str(hooklib.state_root() / "craftflow-hook-events.log")
        prices_path = args.prices or str(hooklib.plugin_config_dir() / "model-prices.json")
    else:
        log, prices_path = args.log, args.prices
    try:
        with open(prices_path, "r", encoding="utf-8") as fh:
            prices = json.load(fh)
    except (OSError, ValueError) as exc:
        print("craftflow_session_cost: cannot read --prices " + prices_path + ": " + str(exc), file=sys.stderr)
        return 2
    if not os.path.isfile(log):
        print("craftflow_session_cost: cannot read --log " + log, file=sys.stderr)
        return 2
    session_rows, usage_rows = [], []
    for event, row in cmr.iter_log_rows(log, events=("session_usage", "agent_usage"), since=args.since):
        (session_rows if event == "session_usage" else usage_rows).append(row)
    report = aggregate_sessions(session_rows, usage_rows, prices)
    sys.stdout.write(json.dumps(report, indent=2, sort_keys=True) + "\n" if args.json else format_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
