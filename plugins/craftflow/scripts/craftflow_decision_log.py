#!/usr/bin/env python3
"""Turn a Claude Code `--output-format stream-json --verbose` bench transcript into a decisions JSONL.

One row per decision: route, lane, spawn, verdict, guard_deny, retry, skip, verify, pause, stop, plus one `action`
row for every other tool call (read, search, edit, command...) with its outcome (ok/error) and error text.
Each row has seq, ts, agent ("main" or "<subagent_type>#<tool_use id tail>"), kind, choice, reason,
reason_source ("stated" visible assistant text | "thinking" thinking summary | "hook" hook output |
"tool_result" tool output | "none"), ref and optionally detail, outcome, error, next_action. Thinking is only
there when the run asked for summaries (run_bench passes --thinking-display summarized); otherwise thinking
blocks are empty. reason_source "none" counts as unexplained ("action_unexplained" for action rows).

  python3 craftflow_decision_log.py extract TRANSCRIPT [-o OUT.jsonl]
  python3 craftflow_decision_log.py backfill RESULTS_DIR      # transcripts/*.jsonl -> decisions/*.jsonl
  python3 craftflow_decision_log.py why DECISIONS_or_TRANSCRIPT.jsonl
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

# Test-run detection and pass/fail reading live in a sibling module (file-size limit); re-exported here.
sys.path.insert(0, str(Path(__file__).resolve().parent))
_outcome = importlib.import_module("craftflow_decision_outcome")
is_test_command = _outcome.is_test_command
outcome_of = _outcome.outcome_of

# Same pattern as run_bench.py (duplicated: importing run_bench pulls in hosts and the whole harness).
HANDOFF = re.compile(r"\b(next steps?|remaining work|still (to do|needs?)|not (yet )?(done|finished|implemented)|"
                     r"left (to do|for later)|hand-?off|TODO)\b", re.I)
# run_bench.py uses this one too. Some guards deny without saying "blocked" ("CRAFTFLOW big-output guard: X is 17 KB"):
# that form counts only at the start of a result, so reading a file that quotes the message is not a denial.
DENIAL = re.compile(r"CRAFTFLOW[^\n]{0,80}(blocked|denied)|craftflow-policy:|\A\s*CRAFTFLOW [\w -]+? guard\b", re.I)
# A refused test command never ran, so its verify outcome is "not_run" rather than "fail".
NOT_RUN = re.compile(r"requires (?:manual )?approval|No such tool available", re.I)
SHELL_TOOLS = ("Bash", "PowerShell")  # Claude Code on Windows may offer only PowerShell

ARROW = r"(?:->|→)"
ROUTE = re.compile(ARROW + r"\s*([A-Za-z][\w-]*)\s+workflow\b\s*(?:\((.*)\))?")
LANE = re.compile(ARROW + r"\s*(DIRECT|FAST-PATH|FULL)\b[^\n(]*(?:\((.*)\))?")
ESCALATED = re.compile(ARROW + r"[^\n(]*\((escalated from[^\n]*)\)", re.I)
VERDICT = re.compile(r"\b(?:STATUS|VERDICT|RESULT)\b\s*[:=]\s*[\"'`*]*\s*(PASS|FAIL|BLOCKED|COMPLETE|PARTIAL|APPROVED|REJECTED|SKIPPED)",
                     re.I)
# Skip heuristic: a sentence with one of these words that is the agent's own choice, so it also needs a first-person
# choice ("I'll skip the lint step") or starts with the verb ("Skipping the worktree"). Findings, advice and status
# lines ("STATUS: SKIPPED", "use X rather than Y") are not choices.
SKIP = re.compile(r"\b(skip(?:ping|ped)?|instead of|rather than|deviat\w*|bypass\w*)\b", re.I)
FIRST_PERSON = re.compile(r"\b(?:I|[Ww]e)(?:['\u2019](?:m|ll|ve|d|re)|\s+(?:am|are|will|have|chose|decided|used?|kept|ran|run|made|"
                          r"went|skip(?:ped)?|bypass(?:ed)?|deviated?))\b")
SKIP_START = re.compile(r"^\W*(?:skipping|bypassing|deviating)\b", re.I)
CONTRACT = re.compile(r"CONTRACT\s*\{[^}]*?[\"']s[\"']\s*:\s*[\"']([A-Z_]+)[\"']")
HEADER_VERDICT = re.compile(r"^#+\s*[\w -]+:\s*([A-Za-z][\w ]{1,30}?)\s*$", re.M)
SUMMARY = re.compile(r"^\s*SUMMARY:\s*[\"']?(.+?)[\"']?\s*$", re.M)


def is_skip(sentence):
    """True when the sentence states the agent's own choice to skip or replace something (see SKIP)."""
    return bool(SKIP_START.search(sentence) or (SKIP.search(sentence) and FIRST_PERSON.search(sentence)))


def verdict_of(body, fallback):
    """Verdict word of a subagent's answer: STATUS/VERDICT line, compact CONTRACT, or a '## X: Y' header."""
    m = VERDICT.search(body)
    if m:
        return m.group(1).upper()
    m = CONTRACT.search(body)
    if m:
        return m.group(1).upper()
    m = HEADER_VERDICT.search(body)
    if m:
        return "_".join(m.group(1).upper().split())
    return fallback


def verdict_reason(body):
    """The subagent's own summary line when it gave one, else the start of its answer."""
    m = SUMMARY.search(body)
    return _t(m.group(1), 300) if m else _t(body, 300)


def _t(s, n):
    s = " ".join(str(s).split())
    if len(s) <= n:
        return s
    cut = s[: n - 1]
    space = cut.rfind(" ")  # end on a whole word, unless one long token (a path) would be lost
    return (cut[:space] if space >= n * 0.6 and s[n - 1] != " " else cut).rstrip() + "…"


def _result_text(block):
    c = block.get("content")
    if isinstance(c, list):
        return " ".join(x.get("text", "") for x in c if isinstance(x, dict) and isinstance(x.get("text"), str))
    return c if isinstance(c, str) else ""


def describe(name, inp):
    """Short human form of a tool call: `Read src/a.js`, `Bash npm test`, `Grep wrap in src`."""
    inp = inp if isinstance(inp, dict) else {}
    if name in SHELL_TOOLS:
        return _t(f"{name} {inp.get('command') or ''}", 200)
    if name in ("Grep", "Glob"):
        where = inp.get("path") or inp.get("glob") or ""
        return _t(f"{name} {inp.get('pattern') or ''}" + (f" in {where}" if where else ""), 200)
    for key in ("file_path", "notebook_path", "path", "url", "skill", "query", "description"):
        if inp.get(key):
            return _t(f"{name} {inp[key]}", 200)
    return _short_input(name, inp)


def _short_input(name, inp):
    return _t(f"{name} {json.dumps(inp, sort_keys=True, default=str)}", 120)


def _blocks(ev):
    msg = ev.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _hook_deny(ev):
    for key in ("output", "stdout"):
        raw = ev.get(key)
        if not isinstance(raw, str) or "deny" not in raw:
            continue
        try:
            spec = json.loads(raw).get("hookSpecificOutput") or {}
        except (json.JSONDecodeError, AttributeError):
            continue
        if isinstance(spec, dict) and spec.get("permissionDecision") == "deny":
            return str(spec.get("permissionDecisionReason") or "")
    return None


class _Extractor:
    def __init__(self):
        self.rows = []
        self.labels = {}        # Task tool_use id -> agent label
        self.spawn_agent = {}   # Task tool_use id -> label of the agent that spawned it
        self.recent = {}        # agent key -> visible text since its previous tool call
        self.think = {}         # agent key -> thinking text since its previous tool call
        self.action_rows = {}   # tool_use id -> action row (outcome filled from its tool_result)
        # agent key -> its latest explanation {msg, why, src, used}; used = a spawn or verify row already took it
        self.turn = {}
        self.last_use = {}      # agent key -> (tool_use id, signature)
        self.errors = {}        # (agent key, signature) -> error text of a failed or denied call
        self.use_sig = {}       # tool_use id -> (agent key, signature)
        # Hook deny rows not yet matched to their tool_result. hook_response events carry no parent id, even for a
        # subagent's call, so the next denied tool_result (of any agent) is the same decision and owns the row.
        self.pending_hooks = []
        self.pending_next = {}  # agent key -> guard_deny rows waiting for the next tool_use
        self.verify_rows = {}   # tool_use id -> verify row
        self.verdict_done = set()
        self.background = []    # Task tool_use ids of agents launched in the background
        self.stop_row = None
        self.turns = 0

    def agent(self, parent):
        return self.labels.get(parent, f"agent#{str(parent)[:8]}") if parent else "main"

    def add(self, ev, agent, kind, choice, reason, source, ref, **extra):
        row = {"seq": len(self.rows), "ts": ev.get("written_at") if isinstance(ev, dict) else None, "agent": agent,
               "kind": kind, "choice": _t(choice, 200), "reason": _t(reason, 300) if reason else "",
               "reason_source": source if reason else "none", "ref": ref}
        row.update({k: v for k, v in extra.items() if v is not None})
        self.rows.append(row)
        return row

    def text_block(self, ev, agent, key, txt):
        for line in txt.splitlines():
            m = ROUTE.search(line)
            if m:
                self.add(ev, agent, "route", m.group(1), m.group(2) or "", "stated", ev.get("uuid"))
                continue
            esc, m = ESCALATED.search(line), LANE.search(line)
            if esc or m:
                self.add(ev, agent, "lane", "ESCALATED" if esc else m.group(1),
                         esc.group(1) if esc else (m.group(2) or ""), "stated", ev.get("uuid"))
                continue
            if line.lstrip().startswith(("->", "→")):
                continue
            for sent in re.split(r"(?<=[.!?])\s+", line):
                if is_skip(sent):
                    self.add(ev, agent, "skip", _t(sent, 200), _t(sent, 200), "stated", ev.get("uuid"))
        prose = " ".join(ln for ln in txt.splitlines() if not ln.lstrip().startswith(("->", "\u2192"))).strip()
        if prose:  # route and lane lines are decisions themselves, not the reason for the next tool call
            self.recent[key] = (self.recent.get(key, "") + " " + prose).strip()

    def thinking_block(self, key, txt):
        txt = " ".join(str(txt or "").split())
        if txt:  # empty when the CLI omits thinking text
            self.think[key] = (self.think.get(key, "") + " " + txt).strip()

    def _why(self, parent, msg_id, said, thought, decision=None):
        """(reason, source, marks) for a call: what the agent said since its previous call, else its thinking, else
        the reason of an earlier call in the same turn (one model message can hold several calls after one thought),
        marked same_turn. A decision ("spawn", "verify") may also take the agent's latest explanation from an
        earlier turn, marked earlier_turn, if no other decision used it: agents often explain, edit a file or update
        a task, then run the tests or start a subagent. For verify that must be visible text, not thinking."""
        prev = self.turn.get(parent)
        if said or thought:
            prev = self.turn[parent] = {"msg": msg_id, "why": said or thought, "src": "stated" if said else "thinking",
                                        "used": False}
            marks = {}
        elif msg_id and prev and prev["msg"] == msg_id:
            marks = {"same_turn": True}
        elif prev and not prev["used"] and (decision == "spawn" or (decision == "verify" and prev["src"] == "stated")):
            prev["msg"] = msg_id
            marks = {"earlier_turn": True}
        else:
            return "", "stated", {}
        prev["used"] = prev["used"] or bool(decision)
        return prev["why"], prev["src"], marks

    def tool_use(self, ev, block, parent):
        agent, name, tid = self.agent(parent), block.get("name"), block.get("id")
        inp = block.get("input") if isinstance(block.get("input"), dict) else {}
        sig = (name, json.dumps(inp, sort_keys=True, default=str))
        recent, thought = self.recent.pop(parent, ""), self.think.pop(parent, "")
        msg_id = (ev.get("message") or {}).get("id") if isinstance(ev.get("message"), dict) else None
        for row in self.pending_next.pop(parent, []):
            row["next_action"] = _short_input(name, inp)
        if (parent, sig) in self.errors:
            err, src = self.errors[(parent, sig)]
            self.add(ev, agent, "retry", _short_input(name, inp), err[:200], src, tid)
        self.last_use[parent] = (tid, sig)
        self.use_sig[tid] = (parent, sig)
        if name in ("Task", "Agent"):
            sub = str(inp.get("subagent_type") or "general-purpose")
            self.labels[tid] = f"{sub}#{str(tid)[-6:]}"  # ids share a "toolu_01" prefix
            self.spawn_agent[tid] = agent
            detail = _t(f"{inp.get('description') or ''}: {inp.get('prompt') or ''}".strip(": "), 330)
            why, src, marks = self._why(parent, msg_id, recent, thought, decision="spawn")
            self.add(ev, agent, "spawn", sub, why, src, tid, detail=detail, **marks)
        elif name in SHELL_TOOLS and is_test_command(inp.get("command")):
            why, src, marks = self._why(parent, msg_id, recent, thought, decision="verify")
            self.verify_rows[tid] = self.add(ev, agent, "verify", str(inp.get("command")), why, src, tid, **marks)
        elif name:
            why, src, marks = self._why(parent, msg_id, recent, thought)
            self.action_rows[tid] = self.add(ev, agent, "action", describe(name, inp), why, src, tid, **marks)

    def tool_result(self, ev, block, parent):
        tid, body, is_err = block.get("tool_use_id"), _result_text(block), bool(block.get("is_error"))
        agent = self.agent(parent)
        if tid in self.spawn_agent and body.startswith("Async agent launched"):
            self.background.append(tid)  # not an answer: that comes later in a task_notification
        elif tid in self.spawn_agent and tid not in self.verdict_done:
            self.verdict_done.add(tid)
            self.add(ev, self.spawn_agent[tid], "verdict", verdict_of(body, "returned"), verdict_reason(body),
                     "tool_result", tid)
        arow = self.action_rows.get(tid)
        if arow is not None:
            arow["outcome"] = "error" if is_err else "ok"
            if is_err:
                arow["error"] = _t(body, 200)
        vrow = self.verify_rows.get(tid)
        if vrow is not None:
            if is_err and (NOT_RUN.search(body) or DENIAL.search(body)):
                vrow["outcome"] = "not_run"
            else:
                vrow["outcome"] = outcome_of(body, is_err)
        key, sig = self.use_sig.get(tid, (parent, None))
        denied = bool(DENIAL.search(body))
        if denied and self.pending_hooks:
            (hrow, hkey), extra = self.pending_hooks[0], self.pending_hooks[1:]
            self.pending_hooks = []  # the hook row already records this denial
            for xrow, xkey in extra:  # several hooks denied the same call: one decision, all reasons
                hrow["reason"] = _t(f"{hrow['reason']}; also {xrow['choice']}: {xrow['reason']}", 600)
                self.rows.remove(xrow)
                if xrow in self.pending_next.get(xkey, []):
                    self.pending_next[xkey].remove(xrow)
            for i, r in enumerate(self.rows):
                r["seq"] = i
            if hkey != key:
                waiting = self.pending_next.get(hkey, [])
                if hrow in waiting:
                    waiting.remove(hrow)
                self.pending_next.setdefault(key, []).append(hrow)
                hrow["agent"] = agent
        elif denied:
            row = self.add(ev, agent, "guard_deny", "tool_result", _t(body, 300), "tool_result", tid)
            self.pending_next.setdefault(key, []).append(row)
        if sig is not None and (is_err or denied) and (key, sig) not in self.errors:
            self.errors[(key, sig)] = (_t(body, 200), "tool_result")

    def hook(self, ev):
        reason = _hook_deny(ev)
        if reason is None:
            return
        parent = ev.get("parent_tool_use_id")
        row = self.add(ev, self.agent(parent), "guard_deny", ev.get("hook_name") or "hook", reason, "hook",
                       ev.get("uuid"))
        self.pending_next.setdefault(parent, []).append(row)
        self.pending_hooks.append((row, parent))
        last = self.last_use.get(parent)
        if last:
            self.errors[(parent, last[1])] = (_t(reason, 200), "hook")

    def event(self, ev):
        typ, parent = ev.get("type"), ev.get("parent_tool_use_id")
        if typ == "assistant":
            for b in _blocks(ev):
                if b.get("type") == "thinking":
                    self.thinking_block(parent, b.get("thinking"))
                elif b.get("type") == "text" and isinstance(b.get("text"), str):
                    self.text_block(ev, self.agent(parent), parent, b["text"])
                elif b.get("type") == "tool_use":
                    self.tool_use(ev, b, parent)
        elif typ == "user":
            for b in _blocks(ev):
                if b.get("type") == "tool_result":
                    self.tool_result(ev, b, parent)
        elif typ == "system" and ev.get("subtype") == "hook_response":
            self.hook(ev)
        elif typ == "system" and ev.get("subtype") == "task_notification":
            tid = ev.get("tool_use_id")
            if tid in self.spawn_agent and tid not in self.verdict_done:
                self.verdict_done.add(tid)
                summary = str(ev.get("summary") or "")
                self.add(ev, self.spawn_agent[tid], "verdict", verdict_of(summary, str(ev.get("status") or "returned")),
                         verdict_reason(summary), "tool_result", tid)
        elif typ == "result":
            self.stop(ev)

    def stop(self, ev):
        """The CLI writes one result event per segment when the main agent waited for background agents. Only the
        last one is the stop; the earlier ones become pause rows. turns is the total over all segments."""
        txt = str(ev.get("result") or "")
        if self.stop_row is not None:
            self.stop_row.update(kind="pause", reason="turn ended, run continued")
            self.stop_row.pop("turns", None)
        self.turns += ev.get("num_turns") or 0
        self.stop_row = self.add(ev, "main", "stop", str(ev.get("subtype") or "result"),
                                 "handoff" if HANDOFF.search(txt) else "finished", "stated", ev.get("uuid"),
                                 detail=_t(txt, 300), turns=self.turns or None)

    def finish(self):
        """A background agent that never reported back gets a no_result verdict."""
        for tid in self.background:
            if tid not in self.verdict_done:
                self.add(None, self.spawn_agent[tid], "verdict", "no_result", "", "tool_result", tid)


def extract_events(events):
    """Decision rows for already-parsed events (stream-json shape). Pure; skips odd event shapes."""
    ex = _Extractor()
    for ev in events:
        if not isinstance(ev, dict):
            continue
        try:
            ex.event(ev)
        except (AttributeError, TypeError, KeyError, ValueError):
            continue
    ex.finish()
    return ex.rows


def _read_events(path):
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def extract(path):
    """Decision rows for one transcript. Pure; skips malformed lines and odd event shapes."""
    return extract_events(_read_events(path))


def unexplained(rows, kind=None):
    """Rows with no reason: decisions (kind None, stop and action rows excluded) or one kind."""
    if kind:
        return sum(1 for r in rows if r.get("reason_source") == "none" and r.get("kind") == kind)
    return sum(1 for r in rows if r.get("reason_source") == "none" and r.get("kind") not in ("stop", "action"))


def write(path, out_path):
    """Write the decisions JSONL for a transcript; returns counts by kind plus "unexplained"."""
    rows = extract(path)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    counts = dict(Counter(r["kind"] for r in rows))
    counts["unexplained"] = unexplained(rows)
    counts["action_unexplained"] = unexplained(rows, "action")
    return counts


def _load_rows(path):
    lines = [ln for ln in Path(path).read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    for ln in lines:
        try:
            first = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(first, dict):
            if "kind" in first and "seq" in first:
                return [r for r in (_loads(x) for x in lines) if r]
            break
    return extract(path)


def _loads(s):
    try:
        v = json.loads(s)
    except json.JSONDecodeError:
        return None
    return v if isinstance(v, dict) else None


def why_line(r):
    if r.get("reason"):
        tail = f" — {'thinking' if r.get('reason_source') == 'thinking' else 'because'}: {r['reason']}"
    else:
        tail = " — (no stated reason)"
    out = f" [{r['outcome']}{': ' + r['error'] if r.get('error') else ''}]" if r.get("outcome") else ""
    return f"{r['seq']:>3} {r['agent']} {r['kind']} {_t(r['choice'], 120)}{' ' + _t(out, 140) if out else ''}{tail}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract")
    e.add_argument("transcript")
    e.add_argument("-o", "--out")
    sub.add_parser("backfill").add_argument("results")
    sub.add_parser("why").add_argument("path")
    args = ap.parse_args(argv)
    if args.cmd == "extract":
        if args.out:
            print(json.dumps(write(Path(args.transcript), args.out)))
        else:
            for r in extract(Path(args.transcript)):
                print(json.dumps(r))
    elif args.cmd == "backfill":
        root, total = Path(args.results), Counter()
        for t in sorted((root / "transcripts").glob("*.jsonl")):
            total.update(write(t, root / "decisions" / t.name))
        for k, v in sorted(total.items()):
            print(f"{k}: {v}")
    else:
        for r in _load_rows(args.path):
            print(why_line(r))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:  # `why ... | head` closed the pipe
        sys.stderr.close()
        sys.exit(0)
