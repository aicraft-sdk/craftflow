#!/usr/bin/env python3
"""Compaction journal: what the session did, kept outside the context window.

Hook modes (stdin is the hook payload; every mode fails open):
  --precompact      PreCompact: read the session transcript, write the journal
                    (.craftflow/state/journal/<session_id>.json): prompts, files
                    edited, commands that failed, tool errors, the open todo list.
  --sessionstart    SessionStart(compact): inject a state block of at most
                    BLOCK_MAX_BYTES built from the journal, with the command that
                    expands any part of it.
  --prompt          UserPromptSubmit: once a session has compacted, re-surface up
                    to SURFACE_MAX_ROWS journal rows that share words with the new
                    prompt and are not in the block (each row at most once).
CLI:
  show --session ID [--kind prompt|edit|cmd|error|todo] [--grep TEXT] [--limit N]

Mode key `compactionJournal` in config/hook-mode.json: "on" (default) or "off".
Claude Code only (Cursor has no PreCompact transcript). Concept from
context-mode's session journal (ELv2; idea only, no code copied).
"""
from __future__ import annotations

import json
import os
import re
import sys

BLOCK_MAX_BYTES = 2048
SURFACE_MAX_ROWS = 3
SURFACE_MAX_BYTES = 600
TRANSCRIPT_TAIL_BYTES = 16 * 1024 * 1024
ROW_TEXT_MAX = 300
MAX_ROWS = 2000
KINDS = ("prompt", "edit", "cmd", "error", "todo")
_EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
_SHELL_TOOLS = ("Bash", "PowerShell")  # Windows Claude Code offers PowerShell and agents write files through it
# Files a shell command writes: PowerShell writers, `>`/`>>` redirects and tee. Quoted or bare path; one per match.
_SHELL_WRITE = re.compile(
    r"""(?:\b(?:Set-Content|Add-Content|Out-File)\b[^|;\n]*?[\s'"]|(?<![<>\d&-])>>?\s*|\btee\s+(?:-a\s+)?|WriteAllText\(\s*)['"]?([\w./\\:~-]+\.\w+)""",
    re.I,
)
_SKIP_PROMPT_PREFIXES = (
    "<command-name>", "<command-message>", "<local-command", "<system-reminder>", "<user-prompt-submit-hook>",
    "This session is being continued from a previous conversation", "Caveat:", "[Request interrupted",
    "Base directory for this skill:", "<task-notification>", "<bash-input>", "<bash-stdout>",
)
_STOPWORDS = frozenset(
    "this that with from have what when where which there their about would could should them they then than "
    "into also just like make sure some more need want please thanks file files code test tests run fix add use "
    "does done will your yours ours here only very".split()
)


# --------------------------------------------------------------------------- paths


def _valid_session(session_id) -> bool:
    return (
        isinstance(session_id, str)
        and 0 < len(session_id) <= 128
        and all(c.isalnum() or c in "-_" for c in session_id)
    )


def journal_dir(project=None) -> str:
    root = project or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    return os.path.join(root, ".craftflow", "state", "journal")


def journal_path(session_id: str, project=None) -> str:
    return os.path.join(journal_dir(project), f"{session_id}.json")


def _plugin_root() -> str:
    return os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _mode_on() -> bool:
    try:
        with open(os.path.join(_plugin_root(), "config", "hook-mode.json"), encoding="utf-8") as fh:
            mode = json.load(fh)
        return not (isinstance(mode, dict) and mode.get("compactionJournal") == "off")
    except Exception:
        return True


def _clip(text: str, limit: int = ROW_TEXT_MAX) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --------------------------------------------------------------------------- transcript -> rows


def _read_tail_lines(path: str, max_bytes: int = TRANSCRIPT_TAIL_BYTES) -> list:
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - max_bytes))
        data = fh.read()
    lines = data.split(b"\n")
    if size > max_bytes and lines:
        lines = lines[1:]  # first line is cut
    return lines


def _blocks(content) -> list:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    return " ".join(b.get("text", "") for b in _blocks(content) if b.get("type") == "text")


def rows_from_transcript(lines) -> list:
    """Journal rows from transcript JSONL lines (bytes or str). Pure; never raises on bad lines."""
    rows: list = []
    pending: dict = {}  # tool_use_id -> (name, short text)
    todos: list = []
    for raw in lines:
        try:
            rec = json.loads(raw)
        except Exception:
            continue
        if not isinstance(rec, dict) or rec.get("isMeta") or rec.get("isCompactSummary") or rec.get("isSidechain") or rec.get("parent_tool_use_id"):
            continue
        msg = rec.get("message")
        if not isinstance(msg, dict):
            continue
        kind = rec.get("type")
        for block in _blocks(msg.get("content")):
            btype = block.get("type")
            if kind == "user" and btype == "text":
                text = block.get("text") or ""
                if isinstance(text, str) and text.strip() and not text.lstrip().startswith(_SKIP_PROMPT_PREFIXES):
                    rows.append({"kind": "prompt", "text": _clip(text)})
            elif kind == "assistant" and btype == "tool_use":
                name = block.get("name")
                tin = block.get("input") if isinstance(block.get("input"), dict) else {}
                if name in _EDIT_TOOLS:
                    path = tin.get("file_path") or tin.get("notebook_path")
                    if isinstance(path, str) and path:
                        rows.append({"kind": "edit", "file": path, "text": f"{name} {path}"})
                elif name in _SHELL_TOOLS and isinstance(tin.get("command"), str):
                    for path in dict.fromkeys(_SHELL_WRITE.findall(tin["command"])):
                        rows.append({"kind": "edit", "file": path, "text": f"{name} write {path}"})
                if name == "TodoWrite" and isinstance(tin.get("todos"), list):
                    todos = [t for t in tin["todos"] if isinstance(t, dict)]
                summary = tin.get("command") if name in _SHELL_TOOLS else tin.get("file_path") or tin.get("pattern") or tin.get("url")
                if isinstance(block.get("id"), str):
                    pending[block["id"]] = (name, _clip(summary or "", 200))
            elif kind == "user" and btype == "tool_result" and block.get("is_error"):
                name, summary = pending.get(block.get("tool_use_id"), ("tool", ""))
                text_lines = [ln.strip() for ln in _result_text(block).splitlines() if ln.strip()]
                code = text_lines.pop(0) if text_lines and text_lines[0].startswith("Exit code ") else ""
                first = " ".join(x for x in (code, text_lines[0] if text_lines else "") if x)
                if name in _SHELL_TOOLS:
                    rows.append({"kind": "cmd", "text": _clip(f"`{summary}` -> {first}")})
                else:
                    rows.append({"kind": "error", "text": _clip(f"{name} {summary}: {first}")})
    for t in todos:
        if t.get("status") != "completed":
            rows.append({"kind": "todo", "text": _clip(f"[{t.get('status', 'pending')}] {t.get('content', '')}", 200)})
    rows = rows[-MAX_ROWS:]
    for i, row in enumerate(rows):
        row["id"] = i
    return rows


# --------------------------------------------------------------------------- block


def _short(path: str, project) -> str:
    """`path` relative to the project when it is inside it."""
    if project and isinstance(path, str) and path.startswith(project.rstrip("/\\") + os.sep):
        return path[len(project.rstrip("/\\")) + 1:]
    return path


def build_block(rows: list, session_id: str, script: str, project=None) -> str:
    """State block of at most BLOCK_MAX_BYTES (UTF-8). Records each shown row id in row['shown']."""
    by = {k: [r for r in rows if r["kind"] == k] for k in KINDS}
    edits: dict = {}
    for r in by["edit"]:
        name = _short(r["file"], project)
        edits[name] = edits.get(name, 0) + 1
    recent_files = list(dict.fromkeys(_short(r["file"], project) for r in reversed(by["edit"])))
    header = (
        f"CRAFTFLOW compaction journal (session {session_id}): {len(by['prompt'])} prompts, "
        f"{len(edits)} files edited, {len(by['cmd'])} failed commands, {len(by['error'])} tool errors. "
        f'Expand any part: python3 "{script}" show --session {session_id} --kind prompt|edit|cmd|error|todo [--grep TEXT]'
    )
    sections = []
    if by["prompt"]:
        sections.append(("Task (first prompt)", [by["prompt"][0]]))
        sections.append(("Latest asks", by["prompt"][-3:][::-1] if len(by["prompt"]) > 1 else []))
    sections.append(("Open todos", by["todo"][:6]))
    sections.append(("Recent failures", (by["cmd"] + by["error"])[-3:][::-1]))
    out = header
    for title, items in sections:
        for item in items:
            line = f"\n- {title}: {_clip(item['text'], 240)}"
            if len((out + line).encode("utf-8")) > BLOCK_MAX_BYTES - 200:
                break
            out += line
            item["shown"] = True
    if recent_files:
        line = "\n- Files edited (most recent first): "
        names = []
        for f in recent_files:
            cand = line + ", ".join(names + [f"{f} (x{edits[f]})"])
            if len(cand.encode("utf-8")) + len(out.encode("utf-8")) > BLOCK_MAX_BYTES - 40:
                break
            names.append(f"{f} (x{edits[f]})")
        if names:
            out += line + ", ".join(names) + (f", +{len(recent_files) - len(names)} more" if len(names) < len(recent_files) else "")
    encoded = out.encode("utf-8")
    if len(encoded) > BLOCK_MAX_BYTES:
        out = encoded[: BLOCK_MAX_BYTES - 3].decode("utf-8", "ignore") + "…"
    return out


# --------------------------------------------------------------------------- re-surfacing


def _words(text: str) -> set:
    import re

    return {
        w for w in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]{3,}", text.lower())
        if w not in _STOPWORDS and not w.isdigit()
    }


def pick_rows(rows: list, prompt: str) -> list:
    """Rows sharing words with `prompt`, not shown in the block and not surfaced before, best first."""
    want = _words(prompt)
    if not want:
        return []
    scored = []
    for row in rows:
        if row.get("shown") or row.get("surfaced"):
            continue
        hay = _words(row.get("text", "")) | ({os.path.basename(row["file"]).lower()} if row.get("file") else set())
        score = len(want & hay)
        if score:
            scored.append((score, row["id"], row))
    scored.sort(key=lambda t: (-t[0], -t[1]))
    picked, used = [], 0
    for _, _, row in scored:
        line = f"- {row['kind']}: {_clip(row['text'], 200)}"
        if len(picked) >= SURFACE_MAX_ROWS or used + len(line.encode("utf-8")) > SURFACE_MAX_BYTES:
            break
        picked.append(row)
        used += len(line.encode("utf-8")) + 1
    return picked


# --------------------------------------------------------------------------- io


def load_journal(session_id: str, project=None):
    try:
        with open(journal_path(session_id, project), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) and isinstance(data.get("rows"), list) else None
    except Exception:
        return None


def save_journal(session_id: str, data: dict, project=None) -> None:
    path = journal_path(session_id, project)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _log(event: str, payload: dict) -> None:
    try:
        from craftflow_hooklib import log_event

        log_event("plugin_compaction_journal", {"event": event, **payload})
    except Exception:
        pass


def _emit(event_name: str, text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": text}}, ensure_ascii=True))


def _payload() -> dict:
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        data = json.loads(raw) if raw.strip() else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def precompact(data: dict) -> None:
    sid, transcript = data.get("session_id"), data.get("transcript_path")
    if not _valid_session(sid) or not isinstance(transcript, str) or not os.path.isfile(transcript):
        return
    rows = rows_from_transcript(_read_tail_lines(transcript))
    prior = load_journal(sid) or {}
    save_journal(sid, {"session_id": sid, "compactions": int(prior.get("compactions") or 0) + 1, "rows": rows})
    _log("journal_written", {"session_id": sid, "rows": len(rows), "trigger": data.get("trigger")})


def sessionstart(data: dict) -> None:
    sid = data.get("session_id")
    if data.get("source") != "compact" or not _valid_session(sid):
        return
    journal = load_journal(sid)
    if not journal or not journal["rows"]:
        return
    script = os.path.join(_plugin_root(), "scripts", "craftflow_compaction_journal.py")
    project = os.environ.get("CLAUDE_PROJECT_DIR") or (data.get("cwd") if isinstance(data.get("cwd"), str) else None)
    block = build_block(journal["rows"], sid, script, project)
    save_journal(sid, journal)  # keeps the `shown` marks for re-surfacing
    _emit("SessionStart", block)
    _log("journal_injected", {"session_id": sid, "bytes": len(block.encode("utf-8"))})


def on_prompt(data: dict) -> None:
    sid, prompt = data.get("session_id"), data.get("prompt")
    if not _valid_session(sid) or not isinstance(prompt, str) or not os.path.isfile(journal_path(sid)):
        return
    journal = load_journal(sid)
    if not journal:
        return
    picked = pick_rows(journal["rows"], prompt)
    if not picked:
        return
    for row in picked:
        row["surfaced"] = True
    save_journal(sid, journal)
    lines = [f"- {r['kind']}: {_clip(r['text'], 200)}" for r in picked]
    _emit("UserPromptSubmit", "CRAFTFLOW compaction journal, earlier in this session:\n" + "\n".join(lines))


def show(argv: list) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="craftflow_compaction_journal.py show")
    p.add_argument("--session", required=True)
    p.add_argument("--kind", choices=KINDS)
    p.add_argument("--grep")
    p.add_argument("--limit", type=int, default=50)
    a = p.parse_args(argv)
    if not _valid_session(a.session):
        print("invalid session id", file=sys.stderr)
        return 2
    journal = load_journal(a.session)
    if not journal:
        print(f"no journal at {journal_path(a.session)}", file=sys.stderr)
        return 1
    rows = [r for r in journal["rows"] if (not a.kind or r["kind"] == a.kind)]
    if a.grep:
        rows = [r for r in rows if a.grep.lower() in r.get("text", "").lower()]
    for r in rows[-a.limit:]:
        print(f"{r['id']:>4} {r['kind']:<6} {r['text']}")
    return 0


def main(argv: list) -> int:
    if argv[:1] == ["show"]:
        return show(argv[1:])
    try:
        if not _mode_on():
            return 0
        data = _payload()
        if "--precompact" in argv:
            precompact(data)
        elif "--sessionstart" in argv:
            sessionstart(data)
        elif "--prompt" in argv:
            on_prompt(data)
    except Exception as exc:  # fail open: a journal bug never blocks the session
        _log("journal_error", {"error": repr(exc)[:300], "argv": argv[:2]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
