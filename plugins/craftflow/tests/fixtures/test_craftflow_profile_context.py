#!/usr/bin/env python3
"""Tests for craftflow_profile_context.py (SPEC-2026-12-craftflow-role-profiles, SC-001..SC-005 and SC-007).

Kept out of scripts/craftflow_hook_unit_tests.py because the file-size ratchet forbids that file from growing.

Run: python3 tests/fixtures/test_craftflow_profile_context.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"

_passes = 0
_errors: list[str] = []


def ok(name: str) -> None:
    global _passes
    _passes += 1
    print(f"  PASS: {name}")


def fail(name: str, reason: str) -> None:
    _errors.append(f"FAIL [{name}]: {reason}")


def run_hook(script: str, payload: dict, env: dict | None = None) -> tuple[int, str]:
    """Run a hook script with the given JSON payload on stdin. Returns (exit_code, stdout)."""
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / script)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
    )
    return result.returncode, result.stdout.strip()


def _profile_env(tmp_dir: Path, project: str = "proj") -> tuple[dict, Path, Path, Path]:
    """Isolated env for craftflow_profile_context.py: (env, project_root, profiles_root, global_pointer_path)."""
    project_root = tmp_dir / project
    project_root.mkdir(parents=True)
    profiles_root = tmp_dir / "profiles"
    profiles_root.mkdir(exist_ok=True)
    global_ptr = tmp_dir / "home" / "active-profile.json"
    env = {
        "CLAUDE_PROJECT_DIR": str(project_root),
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        "CRAFTFLOW_PROFILES_DIR": str(profiles_root),
        "CRAFTFLOW_ACTIVE_PROFILE_FILE": str(global_ptr),
    }
    return env, project_root, profiles_root, global_ptr


def _write_profile(profiles_root: Path, name: str, body: str, refs: tuple = ()) -> Path:
    folder = profiles_root / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "PROFILE.md").write_text(body, encoding="utf-8")
    if refs:
        (folder / "references").mkdir(exist_ok=True)
        for ref in refs:
            (folder / "references" / ref).write_text("ref", encoding="utf-8")
    return folder


def _write_pointer(path: Path, profiles) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"profiles": profiles}), encoding="utf-8")


def _profile_message(out: str) -> str:
    if not out:
        return ""
    return json.loads(out).get("hookSpecificOutput", {}).get("additionalContext", "")


def _est_tokens(text: str) -> int:
    return -(-len(text) // 4)


def test_project_pointer_injects_body_and_refs_for_all_sources(tmp_dir: Path) -> None:
    name = "SC-001-project-pointer-injects-body-and-refs"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "sc1")
    folder = _write_profile(profiles_root, "devops", "# Role\nUNIQUE_DEVOPS_BODY\n", refs=("terraform.md",))
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["devops"])
    for source in ("startup", "resume", "compact"):
        exit_code, out = run_hook("craftflow_profile_context.py", {"source": source}, env)
        if exit_code != 0:
            fail(name, f"[{source}] expected exit 0; got {exit_code}")
            return
        message = _profile_message(out)
        if "UNIQUE_DEVOPS_BODY" not in message or str(folder / "references" / "terraform.md") not in message:
            fail(name, f"[{source}] expected body and reference path in context; got: {message!r}")
            return
        if str(folder) not in message:
            fail(name, f"[{source}] expected profile folder path in header; got: {message!r}")
            return
    ok(name)


def test_global_pointer_and_empty_project_pointer(tmp_dir: Path) -> None:
    name = "SC-002-global-fallback-and-empty-project-pointer"
    env, project_root, profiles_root, global_ptr = _profile_env(tmp_dir, "sc2")
    _write_profile(profiles_root, "devops", "GLOBAL_BODY_MARKER\n")
    _write_pointer(global_ptr, ["devops"])
    exit_code, out = run_hook("craftflow_profile_context.py", {"source": "startup"}, env)
    if exit_code != 0 or "GLOBAL_BODY_MARKER" not in _profile_message(out):
        fail(name, f"expected global profile injected; exit={exit_code} out={out!r}")
        return
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", [])
    exit_code, out = run_hook("craftflow_profile_context.py", {"source": "startup"}, env)
    if exit_code != 0 or out != "":
        fail(name, f"expected no output for empty project pointer; exit={exit_code} out={out!r}")
        return
    ok(name)


def test_truncates_to_max_tokens_with_marker(tmp_dir: Path) -> None:
    name = "SC-003-per-profile-truncation-marker"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "sc3")
    body = "".join(f"line {i:04d} " + "x" * 30 + "\n" for i in range(250))  # ~10,000 chars
    folder = _write_profile(profiles_root, "big", "---\nmax_tokens: 500\n---\n" + body)
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["big"])
    exit_code, out = run_hook("craftflow_profile_context.py", {"source": "startup"}, env)
    message = _profile_message(out)
    kept = [ln for ln in message.splitlines() if ln.startswith("line ")]
    if exit_code != 0 or not kept or kept[0] != "line 0000 " + "x" * 30:
        fail(name, f"expected truncated body starting at line 0000; exit={exit_code} out={out[:200]!r}")
        return
    if _est_tokens("\n".join(kept)) > 500:
        fail(name, f"kept body exceeds 500 estimated tokens: {len(kept)} lines")
        return
    if len(kept) >= 250:
        fail(name, "body was not cut")
        return
    tail = message.split(kept[-1], 1)[1]
    if str(folder / "PROFILE.md") not in tail:
        fail(name, f"expected a marker naming {folder / 'PROFILE.md'} after the cut; got tail: {tail!r}")
        return
    ok(name)


def test_combined_cap_lists_overflow_profiles(tmp_dir: Path) -> None:
    name = "SC-003-combined-cap-lists-overflow-by-name-and-path"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "sc3b")
    big = "".join(f"@@ {i:04d} " + "y" * 20 + "\n" for i in range(400))  # ~10,000 chars = 2,500 tokens
    for pname in ("alpha", "beta"):
        _write_profile(profiles_root, pname, "---\nmax_tokens: 3000\n---\n" + big.replace("@@", pname[:2]))
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["alpha", "beta"])
    exit_code, out = run_hook("craftflow_profile_context.py", {"source": "startup"}, env)
    message = _profile_message(out)
    al = [ln for ln in message.splitlines() if ln.startswith("al ")]
    be = [ln for ln in message.splitlines() if ln.startswith("be ")]
    if exit_code != 0 or not al:
        fail(name, f"exit={exit_code}; expected the first profile body injected")
        return
    if _est_tokens("\n".join(al + be)) > 3000:
        fail(name, f"combined bodies exceed 3000 estimated tokens: {_est_tokens(chr(10).join(al + be))}")
        return
    if be and len(be) >= 400:
        fail(name, "second profile fully injected; combined cap not applied")
        return
    if not be and str(profiles_root / "beta") not in message:
        fail(name, f"expected beta listed by name and path when it does not fit; got: {message[-300:]!r}")
        return
    ok(name)


def test_overflow_profile_listed_when_cap_already_reached(tmp_dir: Path) -> None:
    name = "SC-003-profile-after-full-cap-listed-by-name-and-path"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "sc3c")
    big = "".join(f"@@ {i:04d} " + "y" * 20 + "\n" for i in range(600))  # ~15,000 chars > 3000 tokens
    _write_profile(profiles_root, "alpha", "---\nmax_tokens: 3000\n---\n" + big.replace("@@", "al"))
    _write_profile(profiles_root, "beta", "BETA_BODY_MUST_NOT_APPEAR\n")
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["alpha", "beta"])
    exit_code, out = run_hook("craftflow_profile_context.py", {"source": "startup"}, env)
    message = _profile_message(out)
    if exit_code != 0 or "BETA_BODY_MUST_NOT_APPEAR" in message:
        fail(name, f"exit={exit_code}; second profile body injected past the combined cap")
        return
    if f"- beta: {profiles_root / 'beta'}" not in message:
        fail(name, f"expected beta listed by name and path; got tail: {message[-300:]!r}")
        return
    ok(name)


def test_fail_open_on_bad_pointer_names_and_missing_files(tmp_dir: Path) -> None:
    name = "SC-004-fail-open-no-traceback"
    cases = [
        ("malformed-json", "{not json", None, None),
        ("unknown-name", json.dumps({"profiles": ["ghost"]}), None, "ghost"),
        ("traversal-name", json.dumps({"profiles": ["../etc"]}), None, "../etc"),
        ("missing-profile-md", json.dumps({"profiles": ["empty"]}), "empty", "empty"),
        ("non-list-profiles", json.dumps({"profiles": "devops"}), None, None),
    ]
    for idx, (label, raw, mkdir_name, probe) in enumerate(cases):
        sub = tmp_dir / f"sc4-{idx}"
        sub.mkdir(parents=True)
        env, project_root, profiles_root, _ = _profile_env(sub, "p")
        if mkdir_name:
            (profiles_root / mkdir_name).mkdir()
        ptr = project_root / ".craftflow" / "state" / "profile.json"
        ptr.parent.mkdir(parents=True, exist_ok=True)
        ptr.write_text(raw, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "craftflow_profile_context.py")],
            input=json.dumps({"source": "startup"}), capture_output=True, text=True, env={**os.environ, **env},
        )
        if result.returncode != 0 or "Traceback" in result.stderr or "Traceback" in result.stdout:
            fail(name, f"[{label}] exit={result.returncode} stderr={result.stderr[-300:]!r}")
            return
        if probe and probe not in _profile_message(result.stdout.strip()):
            fail(name, f"[{label}] expected {probe!r} named in a note; got: {result.stdout!r}")
            return
    ok(name)


def test_frontmatter_stripped_and_max_tokens_clamped(tmp_dir: Path) -> None:
    name = "SC-005-frontmatter-stripped-and-max-tokens-clamped"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "sc5")
    long_body = "".join(f"c{i:05d} " + "z" * 20 + "\n" for i in range(600))  # ~15,600 chars, > 3000 tokens
    _write_profile(profiles_root, "clamp", "---\nname: clamp\ndescription: d\nmax_tokens: 99999\nfoo: bar\n---\n" + long_body)
    _write_profile(profiles_root, "junk", "---\nmax_tokens: lots\n---\n" + long_body)
    ptr = project_root / ".craftflow" / "state" / "profile.json"

    _write_pointer(ptr, ["clamp"])
    _, out = run_hook("craftflow_profile_context.py", {"source": "startup"}, env)
    message = _profile_message(out)
    kept = "\n".join(ln for ln in message.splitlines() if ln.startswith("c0"))
    if "max_tokens" in message or "foo: bar" in message:
        fail(name, "frontmatter leaked into injected body")
        return
    if not (1500 < _est_tokens(kept) <= 3000):
        fail(name, f"expected clamped body between 1500 and 3000 tokens; got {_est_tokens(kept)}")
        return

    _write_pointer(ptr, ["junk"])
    _, out = run_hook("craftflow_profile_context.py", {"source": "startup"}, env)
    message = _profile_message(out)
    kept = "\n".join(ln for ln in message.splitlines() if ln.startswith("c0"))
    if "lots" in message or not (1000 < _est_tokens(kept) <= 1500):
        fail(name, f"expected non-integer max_tokens to fall back to 1500; got {_est_tokens(kept)} tokens")
        return
    ok(name)


def test_registered_once_in_claude_hooks_not_cursor(tmp_dir: Path) -> None:
    name = "SC-007-registered-once-claude-only"
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    entries = [
        (entry.get("matcher"), h)
        for entry in hooks["hooks"].get("SessionStart", [])
        for h in entry.get("hooks", [])
        if "craftflow_profile_context.py" in h.get("command", "")
    ]
    if len(entries) != 1 or entries[0][0] != "startup|resume|compact" or entries[0][1].get("timeout") != 10 or not entries[0][1].get("statusMessage"):
        fail(name, f"expected exactly one SessionStart registration with matcher/timeout/statusMessage; got {entries!r}")
        return
    if "craftflow_profile_context" in (PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"):
        fail(name, "profile hook must not be registered in the Cursor root hooks.json")
        return
    ok(name)


def test_skill_documents_subcommands_cursor_exclude_redaction_wiki(tmp_dir: Path) -> None:
    name = "SC-006-skill-documents-contract"
    skill = PLUGIN_ROOT / "skills" / "profile"
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    missing = [
        needle
        for needle in (
            "### new <name>", "### use <name...>", "### off", "### refresh <name>", "### list", "### show <name>",
            "alwaysApply: true", ".cursor/rules/profile-<name>.mdc", ".git/info/exclude", "[REDACTED]", "wiki",
        )
        if needle not in text
    ]
    ingest = (skill / "references" / "ingest.md").read_text(encoding="utf-8")
    missing += [n for n in ("wiki_query", "wiki_browse", "parent = KEY", "CQL", "sources.json", "read_at") if n not in ingest]
    template = (skill / "references" / "profile-template.md").read_text(encoding="utf-8")
    sections = ("Role", "Responsibilities", "Systems map", "Glossary", "Key constraints and decisions", "How to help me", "References")
    missing += [f"## {s}" for s in sections if f"## {s}\n" not in template]
    missing += [n for n in ("blast radius", "read-only commands first") if n not in template]
    if missing:
        fail(name, f"profile skill is missing: {missing}")
        return
    ok(name)


def _run(env: dict, timeout: int = 20) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "craftflow_profile_context.py")],
        input=json.dumps({"source": "startup"}), capture_output=True, text=True, env={**os.environ, **env}, timeout=timeout,
    )


def _log_text(project_root: Path) -> str:
    log = project_root / ".craftflow" / "state" / "craftflow-hook-events.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


def test_symlinks_escaping_profile_folder_are_skipped(tmp_dir: Path) -> None:
    name = "REM-1-symlink-escape-skipped"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "r1")
    outside = tmp_dir / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("OUTSIDE_SECRET_MARKER\n", encoding="utf-8")
    evil = profiles_root / "evil"
    evil.mkdir()
    (evil / "PROFILE.md").symlink_to(outside / "secret.md")
    good = _write_profile(profiles_root, "good", "GOOD_BODY\n", refs=("ok.md",))
    (good / "references" / "leak.md").symlink_to(outside / "secret.md")
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["evil", "good"])
    result = _run(env)
    message = _profile_message(result.stdout.strip())
    if result.returncode != 0 or "OUTSIDE_SECRET_MARKER" in message:
        fail(name, f"exit={result.returncode}; content outside the profile folder was read or injected: {message!r}")
        return
    if "evil" not in message or "GOOD_BODY" not in message:
        fail(name, f"expected evil named in the note and good still injected; got {message!r}")
        return
    listed = [ln for ln in message.splitlines() if ln.startswith("- ")]
    note = [ln for ln in message.splitlines() if ln.startswith("Role profile note")]
    if any(ln.endswith("leak.md") for ln in listed) or not any(ln.endswith("ok.md") for ln in listed):
        fail(name, f"expected the escaping reference unlisted and ok.md listed; got {message!r}")
        return
    if not note or "good/references/leak.md" not in note[0]:
        fail(name, f"expected the escaping reference surfaced in the note; got {note!r}")
        return
    if "evil" not in _log_text(project_root):
        fail(name, "expected the skipped profile logged by name")
        return
    ok(name)


def test_one_bad_profile_does_not_block_others_and_decode_is_distinct(tmp_dir: Path) -> None:
    name = "REM-2-5-isolation-and-decode-error-reported-distinctly"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "r2")
    bad = profiles_root / "badenc"
    bad.mkdir()
    (bad / "PROFILE.md").write_bytes(b"\xff\xfe\xfa not utf8 \x80\n")
    _write_profile(profiles_root, "good", "GOOD_BODY\n")
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["badenc", "missing", "good"])
    result = _run(env)
    message = _profile_message(result.stdout.strip())
    if result.returncode != 0 or "GOOD_BODY" not in message:
        fail(name, f"exit={result.returncode}; good profile not injected after a bad one: {message!r}")
        return
    note = [ln for ln in message.splitlines() if ln.startswith("Role profile note")]
    if not note or "badenc" not in note[0] or "not valid UTF-8" not in note[0] or "missing" not in note[0]:
        fail(name, f"expected a note naming badenc as not valid UTF-8 and missing; got {note!r}")
        return
    if "no readable PROFILE.md" in note[0].split("badenc", 1)[1].split(";", 1)[0]:
        fail(name, f"decode error reported as a missing file: {note[0]!r}")
        return
    ok(name)


def test_duplicate_names_inject_once_in_order(tmp_dir: Path) -> None:
    name = "REM-3-duplicate-pointer-names-deduplicated"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "r3")
    _write_profile(profiles_root, "aa", "AA_BODY_MARKER\n")
    _write_profile(profiles_root, "bb", "BB_BODY_MARKER\n")
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["aa", "bb", "aa"])
    result = _run(env)
    message = _profile_message(result.stdout.strip())
    if message.count("AA_BODY_MARKER") != 1 or message.index("AA_BODY_MARKER") > message.index("BB_BODY_MARKER"):
        fail(name, f"expected aa once, before bb; got {message!r}")
        return
    ok(name)


def test_oversize_and_non_regular_files_are_skipped_with_note(tmp_dir: Path) -> None:
    name = "REM-4-bounded-reads-oversize-and-fifo"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "r4")
    _write_profile(profiles_root, "huge", "HUGE_BODY_MARKER\n" + "x" * (300 * 1024))
    fifo = profiles_root / "pipe"
    fifo.mkdir()
    os.mkfifo(fifo / "PROFILE.md")
    _write_profile(profiles_root, "good", "GOOD_BODY\n")
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["huge", "pipe", "good"])
    try:
        result = _run(env, timeout=10)
    except subprocess.TimeoutExpired:
        fail(name, "hook hung on a FIFO PROFILE.md")
        return
    message = _profile_message(result.stdout.strip())
    note = [ln for ln in message.splitlines() if ln.startswith("Role profile note")]
    if result.returncode != 0 or "HUGE_BODY_MARKER" in message or "GOOD_BODY" not in message:
        fail(name, f"exit={result.returncode}; oversize body injected or good profile lost: {message[:300]!r}")
        return
    if not note or "huge" not in note[0] or "pipe" not in note[0] or "256" not in note[0]:
        fail(name, f"expected a note naming huge (with the 256 KiB limit) and pipe; got {note!r}")
        return
    ok(name)


def test_utf8_bom_pointer_and_profile_are_read(tmp_dir: Path) -> None:
    name = "REM-5-utf8-bom-tolerated"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "r5")
    folder = profiles_root / "bom"
    folder.mkdir()
    (folder / "PROFILE.md").write_bytes("﻿---\nmax_tokens: 100\nfoo: bar\n---\nBOM_BODY_MARKER\n".encode("utf-8"))
    ptr = project_root / ".craftflow" / "state" / "profile.json"
    ptr.parent.mkdir(parents=True)
    ptr.write_bytes("﻿".encode("utf-8") + json.dumps({"profiles": ["bom"]}).encode("utf-8"))
    result = _run(env)
    message = _profile_message(result.stdout.strip())
    if "BOM_BODY_MARKER" not in message or "foo: bar" in message or "max_tokens" in message:
        fail(name, f"expected BOM-prefixed pointer and profile read with frontmatter stripped; got {message!r}")
        return
    ok(name)


def test_problem_reasons_and_empty_pointer_are_logged(tmp_dir: Path) -> None:
    name = "REM-6-sanitized-problems-and-empty-pointer-logged"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "r6")
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["ghost"])
    _run(env)
    if "ghost" not in _log_text(project_root):
        fail(name, "expected the skipped profile's name and reason in the log, not only a count")
        return
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", [])
    _run(env)
    if "empty-" not in _log_text(project_root):
        fail(name, "expected the empty-list pointer skip to be logged")
        return
    ok(name)


def test_reference_names_with_control_chars_are_skipped(tmp_dir: Path) -> None:
    name = "REM-7-reference-control-char-names-skipped"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "r7")
    _write_profile(profiles_root, "devops", "BODY\n", refs=("ok.md", "bad\nINJECTED_INSTRUCTION.md"))
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["devops"])
    message = _profile_message(_run(env).stdout.strip())
    if "INJECTED_INSTRUCTION" in message or "ok.md" not in message:
        fail(name, f"expected the control-char reference omitted and ok.md listed; got {message!r}")
        return
    ok(name)


def test_empty_cut_body_goes_to_overflow_list(tmp_dir: Path) -> None:
    name = "REM-8-empty-cut-body-listed-as-overflow"
    env, project_root, profiles_root, _ = _profile_env(tmp_dir, "r8")
    folder = _write_profile(profiles_root, "wide", "---\nmax_tokens: 10\n---\n" + "w" * 400 + "\n")
    _write_pointer(project_root / ".craftflow" / "state" / "profile.json", ["wide"])
    message = _profile_message(_run(env).stdout.strip())
    if "## Role profile: wide" in message:
        fail(name, f"expected no empty block for a body cut to nothing; got {message!r}")
        return
    if f"- wide: {folder}" not in message:
        fail(name, f"expected wide listed by name and path; got {message!r}")
        return
    ok(name)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="craftflow_profile_test_") as tmpdir:
        tmp = Path(tmpdir)
        tests = [
            test_project_pointer_injects_body_and_refs_for_all_sources,
            test_global_pointer_and_empty_project_pointer,
            test_truncates_to_max_tokens_with_marker,
            test_combined_cap_lists_overflow_profiles,
            test_overflow_profile_listed_when_cap_already_reached,
            test_fail_open_on_bad_pointer_names_and_missing_files,
            test_frontmatter_stripped_and_max_tokens_clamped,
            test_registered_once_in_claude_hooks_not_cursor,
            test_skill_documents_subcommands_cursor_exclude_redaction_wiki,
            test_symlinks_escaping_profile_folder_are_skipped,
            test_one_bad_profile_does_not_block_others_and_decode_is_distinct,
            test_duplicate_names_inject_once_in_order,
            test_oversize_and_non_regular_files_are_skipped_with_note,
            test_utf8_bom_pointer_and_profile_are_read,
            test_problem_reasons_and_empty_pointer_are_logged,
            test_reference_names_with_control_chars_are_skipped,
            test_empty_cut_body_goes_to_overflow_list,
        ]
        for idx, test in enumerate(tests):
            test(tmp / f"t{idx}")
    print()
    for line in _errors:
        print(line)
    print(f"{_passes} passed, {len(_errors)} failed")
    return 1 if _errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
