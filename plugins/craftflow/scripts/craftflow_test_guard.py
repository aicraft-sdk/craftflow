#!/usr/bin/env python3
"""craftflow_test_guard.py -- the agent never changes an existing test without asking.

Three layers, so no single trick gets around it:

  PreToolUse  (Edit|Write|MultiEdit|NotebookEdit)  an existing test file: asks unless the change only ADDS lines
                                                    (no old line removed or edited, no skip/early-exit marker added).
  PreToolUse  (Bash|PowerShell)                     shell commands that write, move, delete or rewrite a test file
                                                    (redirects, tee, sed -i, mv, rm, cp, find -delete, python -c,
                                                    snapshot-update flags, ...) ask. Commands are unwrapped first
                                                    ($(...), sh -c, eval), like every Bash guard.
  PostToolUse and Stop                              the backstop for what the first two can't see (a script, make,
                                                    npm run, a formatter): every existing test file is re-checked
                                                    against the session baseline. A non-additive change that was not
                                                    approved is put back from the baseline copy, the agent's version
                                                    is saved under .craftflow/state/test-guard/, and the agent is told.

"Existing" = present when the session's first tool call ran. Tests the agent creates are its own to edit.
Contract files (`.craftflow/test-guard.json` "contract" globs, e.g. an e2e folder) are denied outright, new files too.
Mode: config/hook-mode.json `testGuard` = enforce (default) | audit (tell, never block or restore) | off.
Env CRAFTFLOW_TEST_GUARD overrides it. Fail-open on internal errors. Claude Code only (Cursor payloads are skipped).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys

import craftflow_test_guard_lib as lib

MUTATING_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
SHELL_TOOLS = frozenset({"Bash", "PowerShell"})
POST_TOOLS = MUTATING_TOOLS | SHELL_TOOLS | frozenset({"Agent", "Task", "Skill"})
ASK_WHY = ("Changing an existing test needs the user's OK. If the test is wrong, say why and ask. "
           "If the code is wrong, fix the code and leave the test alone.")


def _mode():
    env = (os.environ.get("CRAFTFLOW_TEST_GUARD") or "").strip().lower()
    if env in ("enforce", "audit", "off"):
        return env
    try:
        import craftflow_hooklib as hooklib
        value = str(hooklib.load_mode().get("testGuard", "enforce")).lower()
    except (OSError, ValueError, ImportError, AttributeError):
        return "enforce"
    return value if value in ("enforce", "audit", "off") else "enforce"


def _root(data):
    cwd = data.get("cwd") or os.getcwd()
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and os.path.isdir(env):
        try:
            if os.path.commonpath([os.path.realpath(cwd), os.path.realpath(env)]) == os.path.realpath(env):
                return os.path.realpath(env), cwd
        except ValueError:
            pass
    probe = os.path.realpath(cwd)
    while True:
        if os.path.exists(os.path.join(probe, ".git")) or os.path.isdir(os.path.join(probe, ".craftflow")):
            return probe, cwd
        parent = os.path.dirname(probe)
        if parent == probe:
            return os.path.realpath(cwd), cwd
        probe = parent


class Session:
    def __init__(self, root, sid):
        safe = "".join(c for c in str(sid or "nosession") if c.isalnum() or c in "-_")[:80] or "nosession"
        self.dir = os.path.join(str(root), ".craftflow", "state", "test-guard", safe)
        self.base_file = os.path.join(self.dir, "baseline.json")
        self.pending_file = os.path.join(self.dir, "pending.json")
        self.blobs = os.path.join(self.dir, "blobs")

    def _read(self, path, default):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, type(default)) else default
        except (OSError, ValueError):
            return default

    def _write(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)

    def baseline(self, root, cfg):
        """The session baseline, created from the working tree on the first call."""
        data = self._read(self.base_file, {}) if os.path.exists(self.base_file) else {}
        if data:
            return data
        snap = lib.snapshot(root, cfg)
        os.makedirs(self.blobs, exist_ok=True)
        total = 0
        for rel, meta in snap.items():
            total += meta["size"]
            if total > lib.MAX_BLOB_TOTAL:
                break
            try:
                shutil.copyfile(os.path.join(str(root), rel), os.path.join(self.blobs, meta["sha"]))
            except OSError:
                pass
        self._write(self.base_file, snap)
        return snap

    def save_baseline(self, snap):
        self._write(self.base_file, snap)

    def pending(self):
        return self._read(self.pending_file, {})

    def save_pending(self, pend):
        self._write(self.pending_file, pend)


def call_key(data):
    raw = json.dumps([data.get("tool_name"), data.get("tool_input")], sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:20]


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _pre_out(decision, reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                   "permissionDecisionReason": reason}}


def decide_pre(data, root, cwd, mode):
    cfg = lib.load_config(root)
    session = Session(root, data.get("session_id"))
    baseline = session.baseline(root, cfg)
    tool, tin = data.get("tool_name"), data.get("tool_input")
    tin = tin if isinstance(tin, dict) else {}
    paths, reason_kind = [], None
    if tool in MUTATING_TOOLS:
        target = tin.get("file_path") or tin.get("notebook_path")
        rel = lib.resolve(target, cwd, root) if isinstance(target, str) else None
        if rel is None:
            return None
        if lib.is_contract(rel, cfg):
            return _pre_out("deny" if mode == "enforce" else "allow", "craftflow test guard: " + rel +
                            " is a contract test (.craftflow/test-guard.json). It is never edited by the agent. "
                            "Make the code pass it, or ask the user to change it.") if mode == "enforce" else None
        if rel not in baseline:
            return None
        orig = _read_text(os.path.join(session.blobs, baseline[rel]["sha"]))  # the session-start text
        cur = _read_text(os.path.join(str(root), rel))
        if orig is None:
            orig = cur
        # apply the edit to what is on disk now (it may hold the agent's own additions), judge it against the original
        new = lib.projected_text(tool, tin, cur) if cur is not None and tool != "NotebookEdit" else None
        if new is not None and orig is not None and lib.additive(orig, new):
            return None
        paths, reason_kind = [rel], "edit"
    elif tool in SHELL_TOOLS:
        command = tin.get("command")
        if not isinstance(command, str):
            return None
        words, _unparsed = lib.command_targets(command, cwd)
        hits = lib.protected_hits(words, cwd, root, baseline, cfg)
        all_words, _ = lib.command_targets(command, cwd, appends_count=True)  # contract tests refuse even appends
        contract = [h for h in lib.protected_hits(all_words, cwd, root, baseline, cfg) if lib.is_contract(h, cfg)]
        if contract and mode == "enforce":
            return _pre_out("deny", "craftflow test guard: this command writes to contract test(s) "
                            + ", ".join(contract[:5]) + ". Make the code pass them instead, or ask the user.")
        if not hits:
            return None
        paths, reason_kind = hits, "shell"
    else:
        return None
    shown = ", ".join(paths[:5]) + (" ..." if len(paths) > 5 else "")
    msg = "craftflow test guard: " + ("this edit changes" if reason_kind == "edit" else "this command may change") \
        + " existing test(s): " + shown + ". " + ASK_WHY
    if mode == "audit":
        return {"systemMessage": msg + " (audit mode, not enforced)"}
    pend = session.pending()
    pend[call_key(data)] = paths
    session.save_pending(pend)
    return _pre_out("ask", msg)


def verify(data, root, mode, stop=False):
    """Compare every baseline test file with disk. Returns (message or None)."""
    cfg = lib.load_config(root)
    session = Session(root, data.get("session_id"))
    if not os.path.exists(session.base_file):
        return None
    baseline = session.baseline(root, cfg)
    pend = session.pending()
    approved = set(pend.pop(call_key(data), [])) if not stop else set()
    changed = False
    problems, restored, kept = [], [], []
    for rel, meta in sorted(baseline.items()):
        full = os.path.join(str(root), rel)
        try:
            st = os.stat(full)
            if [st.st_size, st.st_mtime_ns] == (meta.get("seen") or [meta["size"], meta["mtime"]]):
                continue
            with open(full, "rb") as fh:
                raw = fh.read()
            digest = lib.sha(raw)
            exists = True
        except OSError:
            digest, raw, exists = None, b"", False
        if digest == meta["sha"]:
            meta["seen"] = [st.st_size, st.st_mtime_ns]
            changed = True
            continue
        blob = os.path.join(session.blobs, meta["sha"])
        if exists and lib.is_contract(rel, cfg) is False:
            old = _read_text(blob)
            try:
                new = raw.decode("utf-8")
            except UnicodeDecodeError:
                new = None
            if old is not None and new is not None and lib.additive(old, new):
                meta["seen"] = [st.st_size, st.st_mtime_ns]  # the session-start text stays the reference
                changed = True
                continue
        if rel in approved or _fnmatch_any(rel, approved):
            if exists:
                _accept(session, baseline, rel, raw, st, root)
            else:
                baseline.pop(rel, None)
            changed = True
            continue
        problems.append(rel + (" (deleted)" if not exists else ""))
        if mode == "enforce" and os.path.exists(blob):
            try:
                if exists:
                    keep = os.path.join(session.dir, "agent-versions", rel)
                    os.makedirs(os.path.dirname(keep), exist_ok=True)
                    shutil.copyfile(full, keep)
                    kept.append(rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                shutil.copyfile(blob, full)
                restored.append(rel)
                st2 = os.stat(full)
                meta["seen"] = [st2.st_size, st2.st_mtime_ns]
                changed = True
            except OSError:
                pass
    if changed:
        session.save_baseline(baseline)
    session.save_pending(pend)
    if not problems:
        return None
    msg = ("craftflow test guard: existing test(s) changed without approval: " + ", ".join(problems[:8])
           + (" ..." if len(problems) > 8 else "") + ". ")
    if mode == "enforce":
        msg += ("Restored " + str(len(restored)) + " of " + str(len(problems)) + " from the session baseline"
                + ("; your versions are in .craftflow/state/test-guard/" + os.path.basename(session.dir)
                   + "/agent-versions/" if kept else "") + ". ")
    else:
        msg += "(audit mode, not restored) "
    return msg + ASK_WHY


def _accept(session, baseline, rel, raw, st, root):
    digest = lib.sha(raw)
    meta = {"sha": digest, "size": st.st_size, "mtime": st.st_mtime_ns}
    baseline[rel] = meta
    try:
        os.makedirs(session.blobs, exist_ok=True)
        with open(os.path.join(session.blobs, digest), "wb") as fh:
            fh.write(raw)
    except OSError:
        pass


def _fnmatch_any(rel, patterns):
    import fnmatch
    return any(fnmatch.fnmatch(rel, p) for p in patterns if any(c in p for c in "*?["))


def run(data, stop):
    from craftflow_host_payload import normalize
    if os.environ.get("CURSOR_PLUGIN_ROOT"):
        return None
    mode = _mode()
    if mode == "off":
        return None
    data = normalize(data)
    root, cwd = _root(data)
    event = "Stop" if stop else data.get("hook_event_name")
    tool = data.get("tool_name")
    if event == "PreToolUse":
        return decide_pre(data, root, cwd, mode)
    if event == "PostToolUse" and tool in POST_TOOLS or stop:
        if stop and data.get("stop_hook_active"):
            return None
        msg = verify(data, root, mode, stop=stop)
        if not msg:
            return None
        if stop and mode == "enforce":
            return {"decision": "block", "reason": msg}
        if stop:
            return {"systemMessage": msg}
        return {"systemMessage": msg, "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}
    return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            return 0
        out = run(data, "--stop" in argv)
        if out:
            sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
    except (OSError, ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RuntimeError,
            RecursionError, ImportError, UnicodeError) as exc:  # fail-open: a broken guard must not stop a session
        try:
            print("craftflow_test_guard: skipped (" + type(exc).__name__ + ")", file=sys.stderr)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
