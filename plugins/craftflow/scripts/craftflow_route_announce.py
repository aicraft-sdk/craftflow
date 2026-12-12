#!/usr/bin/env python3
"""Route announce line: remind on router load, check at Stop.

The router must print its route line (`-> {WORKFLOW} workflow (...)`, plus a
lane line for BUILD/DEBUG) before other work. The 2026-12-11 router eval
found models often route correctly but describe the route in prose instead
(Haiku: 84 of 120 prompts), so the choice is invisible to the user and to
the eval.

Two events, one script:
- PostToolUse on Skill: when the loaded skill is the craftflow router, add a
  one-line reminder as additionalContext, naming the absolute path of
  references/workflow-kernel.md to read unless the route is DIRECT (the
  2026-12-12 slice 2 bench: Codex read it in 0 of 21 non-DIRECT runs from
  the SKILL.md pointer alone). Never blocks.
- Stop: when the router was loaded during the current turn and no route
  line appears in the assistant text of that turn, block once and ask for
  the line. When the route line was printed but no tool call followed it
  and the turn ends without a question, block once and ask the model to
  carry on: some models (gpt-5.3-codex in the 2026-12-12 gateway pilot,
  10 of 30 runs) treat the route line as their final answer and stop
  without doing the work. `stop_hook_active` is always honoured, so
  neither check can loop.

Mode key `routeAnnounce` in config/hook-mode.json: `block` (default) blocks
at Stop, `audit` only logs `route_announce_missing`, `off` disables both.
No transcript (Cursor, Grok), an unreadable one, or any error: allow.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List

from craftflow_hooklib import json_print, load_input, load_mode, log_event, posttool_context

ROUTER_SUFFIX = "craftflow-router"
STALL_TEXT = 300  # characters of non-route text after the route line that count as doing something
TAIL_BYTES = 4 * 1024 * 1024
_ARROW = r"(?:->|→)\s*"
WORKFLOW_LINE = re.compile(_ARROW + r"([A-Z][A-Z-]*) workflow\b")
LANE_LINE = re.compile(_ARROW + r"(?:DIRECT lane\b|FAST-PATH BUILD\b|FULL BUILD\b)")
REMINDER = (
    "Craftflow: print the route line now, before any other tool call: "
    "`-> {WORKFLOW} workflow (signals: ...)`, and for BUILD or DEBUG the lane line "
    "(`-> DIRECT lane (...)`, `-> FAST-PATH BUILD (...)` or `-> FULL BUILD (...)`). "
    "Describing the route in prose does not replace it."
)
KERNEL = Path(__file__).resolve().parents[1] / "skills" / "craftflow-router" / "references" / "workflow-kernel.md"
KERNEL_READ = (
    " Unless the route is DIRECT, next `Read()` `{path}` before any other work: it holds the router's "
    "sections 5-12 (preparation, dispatch, chain loop) that every other workflow follows."
)
BLOCK_REASON = (
    "Craftflow: the router ran this turn but no route line was printed. "
    "Print it now (`-> {WORKFLOW} workflow (signals: ...)`; for BUILD also the lane line "
    "`-> DIRECT lane (...)`, `-> FAST-PATH BUILD (...)` or `-> FULL BUILD (...)`) naming the route you took, then carry on with that workflow."
)
STALL_REASON = (
    "Craftflow: the route line is not the answer. You announced the route but did nothing after it. "
    "Carry on with that workflow now and do the work the user asked for; stop only when it is done "
    "or you need the user's input."
)


def mode_value() -> str:
    value = str(load_mode().get("routeAnnounce", "block")).strip().lower()
    return value if value in {"block", "audit", "off"} else "block"


def is_router_skill(tool_input: Any) -> bool:
    if not isinstance(tool_input, dict):
        return False
    name = tool_input.get("skill") or tool_input.get("name") or tool_input.get("command") or ""
    return isinstance(name, str) and name.strip().lstrip("/").endswith(ROUTER_SUFFIX)


def read_tail(path: Path) -> List[Dict[str, Any]]:
    """Last TAIL_BYTES of a JSONL transcript as parsed rows; bad lines skipped."""
    with path.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - TAIL_BYTES))
        data = fh.read()
    lines = data.decode("utf-8", errors="replace").splitlines()
    if size > TAIL_BYTES and lines:
        lines = lines[1:]  # first line may be cut
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _content(row: Dict[str, Any]) -> Any:
    msg = row.get("message")
    return msg.get("content") if isinstance(msg, dict) else None


def is_user_prompt(row: Dict[str, Any]) -> bool:
    """A real user turn: not a tool result, not injected meta text."""
    if row.get("type") != "user" or row.get("isMeta") or row.get("isSidechain"):
        return False
    content = _content(row)
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        kinds = {b.get("type") for b in content if isinstance(b, dict)}
        return "tool_result" not in kinds and bool(kinds)
    return False


def current_turn(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for i in range(len(rows) - 1, -1, -1):
        if is_user_prompt(rows[i]):
            return rows[i + 1:]
    return rows


def assistant_blocks(rows: Iterable[Dict[str, Any]]):
    for row in rows:
        if row.get("type") != "assistant" or row.get("isSidechain"):
            continue
        content = _content(row)
        if isinstance(content, str):
            yield {"type": "text", "text": content}
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    yield block


def turn_verdict(rows: List[Dict[str, Any]]) -> str:
    """'no_router', 'announced', 'stalled' or 'missing' for the current turn.

    'stalled': the route line was printed, then nothing happened: no tool call
    after it, under STALL_TEXT characters of other text after it (a direct
    answer, as ORIENT may give, is longer), and the turn's last text doesn't
    end in a question (a clarifying question is a legitimate stop)."""
    turn = current_turn(rows)
    router = lane = False
    workflows = set()
    tools_after_route = 0
    routed = False
    last_text = ""
    said_after_route = 0
    for block in assistant_blocks(turn):
        if block.get("type") == "tool_use":
            if block.get("name") == "Skill" and is_router_skill(block.get("input")):
                router = True
            elif routed:
                tools_after_route += 1
        elif block.get("type") == "text":
            text = str(block.get("text", ""))
            if text.strip():
                last_text = text
            found = WORKFLOW_LINE.findall(text)
            workflows.update(found)
            has_lane = bool(LANE_LINE.search(text))
            lane = lane or has_lane
            if router and (found or has_lane):
                routed, tools_after_route, said_after_route = True, 0, 0
            if routed:
                rest = [ln for ln in text.splitlines() if not (WORKFLOW_LINE.search(ln) or LANE_LINE.search(ln))]
                said_after_route += len("\n".join(rest).strip())
    if not router:
        return "no_router"
    # BUILD always has a lane line (DIRECT, FAST-PATH or FULL); DEBUG without DIRECT has none.
    if not (lane or workflows - {"BUILD"}):
        return "missing"
    if (routed and tools_after_route == 0 and said_after_route < STALL_TEXT
            and not last_text.rstrip().rstrip("*_`").endswith("?")):
        return "stalled"
    return "announced"


def handle_post_tool(payload: Dict[str, Any]) -> None:
    if payload.get("tool_name") == "Skill" and is_router_skill(payload.get("tool_input")):
        posttool_context(REMINDER + KERNEL_READ.format(path=KERNEL.as_posix()))


def handle_stop(payload: Dict[str, Any], mode: str) -> None:
    if payload.get("stop_hook_active"):
        return
    path = payload.get("transcript_path")
    if not isinstance(path, str) or not path:
        return
    p = Path(path)
    if not p.is_file():
        return
    verdict = turn_verdict(read_tail(p))
    if verdict not in ("missing", "stalled"):
        return
    log_event("route_announce_" + verdict, {"session_id": payload.get("session_id"), "mode": mode})
    if mode == "block":
        json_print({"decision": "block", "reason": BLOCK_REASON if verdict == "missing" else STALL_REASON})


def main() -> int:
    try:
        mode = mode_value()
        if mode == "off":
            return 0
        payload = load_input()
        event = payload.get("hook_event_name")
        if event == "PostToolUse":
            handle_post_tool(payload)
        elif event == "Stop":
            handle_stop(payload, mode)
    except Exception:  # fail open: this check must never break a session
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
