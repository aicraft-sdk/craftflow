#!/usr/bin/env python3
"""Decision report for one interactive Claude Code session (/craftflow:trace).

Reads the session transcript (<projects>/<session>.jsonl) and its subagents' files (<session>/subagents/agent-*.jsonl
with agent-*.meta.json, whose toolUseId links each file to the Agent call that started it), turns them into the
stream-json event shape craftflow_decision_log.py reads, and renders one markdown table per agent: every decision and
every tool call with the reason the agent gave. Thinking summaries are a reason only when Claude Code saved them;
some sessions keep only a signature, and the report says so.

  python3 craftflow_session_trace.py TRANSCRIPT.jsonl [-o REPORT.md]
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
dlog = importlib.import_module("craftflow_decision_log")

SOURCE_LABEL = {"thinking": "(thinking) ", "hook": "(guard) ", "tool_result": "(tool output) "}
HOOK_ATTACHMENTS = ("hook_success", "hook_additional_context")
ASYNC_RECEIPT = "Async agent launched successfully."  # the text decision_log reads as a background launch


def _lines(path: Path):
    """Parsed dict lines of a JSONL file, read as a stream (sessions reach tens of MB); bad lines are skipped."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    yield ev
    except OSError:
        return


def _text_of(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) and b["text"].strip():
                return b["text"].strip()
    return ""


def _turn_event(ev: dict, parent: Optional[str]) -> dict:
    out = {"type": ev["type"], "message": ev.get("message") or {}, "timestamp": ev.get("timestamp") or "",
           "uuid": ev.get("uuid"), "parent_tool_use_id": parent}
    tur = ev.get("toolUseResult")
    if ev["type"] == "user" and isinstance(tur, dict) and tur.get("isAsync"):
        # A background Agent call returns a receipt, not a result: mark it so the verdict comes from the subagent.
        msg = out["message"] if isinstance(out["message"], dict) else {}
        content = msg.get("content") if isinstance(msg.get("content"), list) else []
        out["message"] = dict(msg, content=[dict(b, content=ASYNC_RECEIPT) if isinstance(b, dict) and b.get("type") == "tool_result"
                                            else b for b in content])
    return out


def session_events(transcript_path) -> List[dict]:
    """Main and subagent events in time order (stable for ties), in the shape decision_log's extractor reads."""
    path = Path(transcript_path)
    events = []
    for ev in _lines(path):
        typ = ev.get("type")
        if typ in ("user", "assistant") and not ev.get("isSidechain"):
            events.append(_turn_event(ev, None))
        elif typ == "attachment" and isinstance(ev.get("attachment"), dict) and ev["attachment"].get("type") in HOOK_ATTACHMENTS:
            att = ev["attachment"]
            events.append({"type": "system", "subtype": "hook_response", "stdout": att.get("stdout") or att.get("content") or "",
                           "hook_name": att.get("hookName"), "timestamp": ev.get("timestamp") or "", "uuid": ev.get("uuid"),
                           "parent_tool_use_id": None})
    sub_dir = path.parent / path.stem / "subagents"
    for f in sorted(sub_dir.glob("agent-*.jsonl")) if sub_dir.is_dir() else []:
        try:
            meta = json.loads(f.with_suffix(".meta.json").read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        tid = meta.get("toolUseId") if isinstance(meta, dict) else None
        if not tid:
            continue
        last_text, last_ts = "", ""
        for ev in _lines(f):
            if ev.get("type") not in ("user", "assistant"):
                continue
            events.append(_turn_event(ev, tid))
            if ev["type"] == "assistant":
                txt = _text_of((ev.get("message") or {}).get("content"))
                if txt:
                    last_text, last_ts = txt, ev.get("timestamp") or ""
        if last_text:
            events.append({"type": "system", "subtype": "task_notification", "tool_use_id": tid, "summary": last_text,
                           "status": "completed", "timestamp": last_ts})
    events.sort(key=lambda e: e.get("timestamp") or "")
    return events


def first_prompt(transcript_path) -> str:
    for ev in _lines(Path(transcript_path)):
        if ev.get("type") == "user" and not ev.get("isMeta") and not ev.get("isSidechain"):
            txt = _text_of((ev.get("message") or {}).get("content"))
            if txt and not txt.startswith("<"):  # skip command and reminder wrappers
                return txt
    return ""


def thinking_stats(events) -> Tuple[int, int]:
    total = nonempty = 0
    for ev in events:
        if ev.get("type") != "assistant":
            continue
        for b in (ev.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "thinking":
                total += 1
                nonempty += bool(str(b.get("thinking") or "").strip())
    return total, nonempty


def model_of(events) -> str:
    for ev in events:
        m = (ev.get("message") or {}).get("model") if ev.get("type") == "assistant" else None
        if m and not str(m).startswith("<"):
            return str(m)
    return "unknown"


def md_cell(s, limit: int = 300) -> str:
    s = re.sub(r"[\r\n]+", " ", str(s or "").replace("|", "\\|")).strip()
    return s[:limit] + "…" if len(s) > limit else s


def render_decisions(rows) -> str:
    """One table per agent in order of first appearance; '#' is the log's seq so rows can be cross-referenced."""
    by_agent = {}
    for r in rows:
        by_agent.setdefault(r.get("agent", ""), []).append(r)
    parts = []
    for agent, items in by_agent.items():
        lines = [f"### {agent}", "", "| # | Decision | Reasoning | Outcome |", "|---|---|---|---|"]
        for r in items:
            kind, choice = r.get("kind", ""), r.get("choice", "")
            decision = choice if kind == "action" else f"{kind}: {choice}"
            if kind == "spawn":
                decision = f"**{decision}**"
            reason = r.get("reason")
            reasoning = SOURCE_LABEL.get(r.get("reason_source"), "") + reason if reason else "no reason given"
            outcome = r.get("outcome") or ""
            if r.get("error"):
                outcome = f"{outcome}: {r['error']}" if outcome else r["error"]
            lines.append(f"| {r.get('seq', '')} | {md_cell(decision)} | {md_cell(reasoning)} | {md_cell(outcome)} |")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def render(transcript_path, session_id: str = "", since: str = "") -> str:
    events = session_events(transcript_path)
    rows = dlog.extract_events(events)
    prompt = first_prompt(transcript_path)
    first = next((ln.strip() for ln in prompt.splitlines() if ln.strip()), "session")
    title = first[:80] + ("…" if len(first) > 80 else "")
    decisions = [r for r in rows if r.get("kind") not in ("action", "stop", "pause")]
    actions = [r for r in rows if r.get("kind") == "action"]
    explained = sum(1 for r in rows if r.get("reason"))
    total, nonempty = thinking_stats(events)
    agents = len({r.get("agent") for r in rows})
    out = [f"# Craftflow trace: {title}", "",
           f"**session {session_id or Path(transcript_path).stem} · model {model_of(events)} · tracing on since {since or 'the start'}**", "",
           f"{len(decisions)} decisions and {len(actions)} tool calls by {agents} agent(s); {explained} of {len(rows)} rows "
           "have a reason. Reasoning marked (thinking) is the model's thinking summary, (guard) a Craftflow hook's "
           "message, (tool output) a subagent's reported result; unmarked reasons are the agent's own words. `#` is the "
           "log's order, so numbers jump where agents ran in parallel.", ""]
    if total and not nonempty:
        out += [f"Thinking was not saved for this session ({total} blocks, signature only), so reasons come from the "
                "agents' visible text. Sessions that save thinking summaries give more reasons.", ""]
    out += ["## Decisions", "", render_decisions(rows) or "No decisions yet.", ""]
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("transcript")
    ap.add_argument("-o", "--out", help="write the report here instead of printing it")
    args = ap.parse_args(argv)
    md = render(args.transcript)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(md, encoding="utf-8")
    else:
        sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
