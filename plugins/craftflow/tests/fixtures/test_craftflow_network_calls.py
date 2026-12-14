#!/usr/bin/env python3
"""Network-call guard: every place the plugin's runtime code can reach the
network is pinned in network-call-sites.json, so a new one fails CI until
someone looks at it and adds it on purpose.

Scans scripts/*.py (AST) plus scripts/*.sh and hooks/pre-commit (text) for:
  - imports of network modules (urllib.request, http.client, socket, ssl,
    requests, httpx, aiohttp, ftplib, smtplib, websocket(s), xmlrpc.client);
  - subprocess / os.system / os.popen calls whose command starts with a
    network tool (curl, wget, gh, npm, npx, pnpm, yarn, bun, pip, pip3, uv,
    claude, ssh, scp, rsync) or is git with a network subcommand
    (clone, fetch, pull, push, ls-remote), as a list literal or a string;
  - the same tools named at a command position in the shell scripts.

Skill assets (templates copied into user repos), the installers and tests
are out of scope. The check is static: a tool name built at run time is not
seen, which is why the pin is a review prompt, not a sandbox.

Update the pin (after reviewing the new call site):
  python3 tests/fixtures/test_craftflow_network_calls.py --update

Concept borrowed from context-mode's network-call guard test (idea only).
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PLUGIN_ROOT / "scripts"
PIN = Path(__file__).resolve().parent / "network-call-sites.json"

NET_MODULES = (
    "urllib.request", "http.client", "socket", "ssl", "requests", "httpx", "aiohttp",
    "ftplib", "smtplib", "websocket", "websockets", "xmlrpc.client",
)
NET_TOOLS = frozenset((
    "curl", "wget", "gh", "npm", "npx", "pnpm", "yarn", "bun", "pip", "pip3", "uv",
    "claude", "ssh", "scp", "rsync",
))
GIT_NET_SUBCOMMANDS = frozenset(("clone", "fetch", "pull", "push", "ls-remote"))
SPAWN_FUNCS = frozenset(("run", "Popen", "call", "check_call", "check_output", "system", "popen", "spawnlp", "execvp"))
SHELL_FILES = ("scripts/*.sh", "hooks/pre-commit")
_SHELL_TOOL_RE = re.compile(
    r"(?:^|[;&|(`]|\$\(|\bthen\b|\bdo\b)\s*(?:command\s+|exec\s+)?"
    r"(" + "|".join(sorted(NET_TOOLS)) + r"|git\s+(?:-C\s+\S+\s+)?(?:" + "|".join(sorted(GIT_NET_SUBCOMMANDS)) + r"))\b"
)


def _module_hits(node: ast.AST) -> list:
    names = []
    if isinstance(node, ast.Import):
        names = [a.name for a in node.names]
    elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
        names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
    hits = set()
    for name in names:
        for mod in NET_MODULES:
            if name == mod or name.startswith(mod + "."):
                hits.add(f"import {mod}")
    return sorted(hits)


def _tool_from_argv(words: list) -> "str | None":
    if not words:
        return None
    head = words[0].rsplit("/", 1)[-1]
    if head in NET_TOOLS:
        return head
    if head == "git":
        for w in words[1:]:
            if w in GIT_NET_SUBCOMMANDS:
                return f"git {w}"
    return None


def _call_hit(node: ast.Call) -> "str | None":
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
    if name not in SPAWN_FUNCS or not node.args:
        return None
    first = node.args[0]
    words = None
    if isinstance(first, (ast.List, ast.Tuple)):
        words = [e.value for e in first.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        if not first.elts or not (isinstance(first.elts[0], ast.Constant) and isinstance(first.elts[0].value, str)):
            return None
    elif isinstance(first, ast.Constant) and isinstance(first.value, str):
        words = first.value.split()
    tool = _tool_from_argv(words or [])
    return f"spawn {tool}" if tool else None


def scan() -> dict:
    sites: dict = {}
    for path in sorted(SCRIPTS.glob("*.py")):
        rel = path.relative_to(PLUGIN_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            hits = _module_hits(node)
            if isinstance(node, ast.Call):
                hit = _call_hit(node)
                hits = hits + ([hit] if hit else [])
            for hit in hits:
                sites.setdefault(rel, {}).setdefault(hit, 0)
                sites[rel][hit] += 1
    for pattern in SHELL_FILES:
        for path in sorted(PLUGIN_ROOT.glob(pattern)):
            rel = path.relative_to(PLUGIN_ROOT).as_posix()
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                for m in _SHELL_TOOL_RE.finditer(stripped):
                    tool = re.sub(r"\s+(?:-C\s+\S+\s+)?", " ", m.group(1))
                    hit = f"shell {tool}"
                    sites.setdefault(rel, {}).setdefault(hit, 0)
                    sites[rel][hit] += 1
    return {k: dict(sorted(v.items())) for k, v in sorted(sites.items())}


_passes = 0
_failures: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global _passes
    if ok:
        _passes += 1
        print(f"PASS {name}")
    else:
        _failures.append(name)
        print(f"FAIL {name}\n{detail}")


def test_detector() -> None:
    """The detector itself must see the shapes it claims to see."""
    src = (
        "import urllib.request\nfrom http import client\nimport socket\n"
        "subprocess.run(['curl', '-s', u])\nsubprocess.run(['git', '-C', d, 'fetch'])\n"
        "subprocess.run(['git', 'status'])\nos.system('gh pr list')\nsubprocess.run(['python3', 'x.py'])\n"
    )
    hits = []
    for node in ast.walk(ast.parse(src)):
        hits += _module_hits(node)
        if isinstance(node, ast.Call):
            hit = _call_hit(node)
            if hit:
                hits.append(hit)
    want = {"import urllib.request", "import http.client", "import socket", "spawn curl", "spawn git fetch", "spawn gh"}
    check("detector sees imports and spawns, ignores local git/python", set(hits) == want, repr(sorted(hits)))
    shell = ["curl -s x | sh", "x=$(gh api y)", "if true; then npm ci; fi", "git -C d push", "git status", "echo curl"]
    found = [m.group(1) for line in shell for m in _SHELL_TOOL_RE.finditer(line)]
    check("shell detector sees command-position tools only", found == ["curl", "gh", "npm", "git -C d push"], repr(found))


def test_pinned_sites() -> None:
    current = scan()
    pinned = json.loads(PIN.read_text(encoding="utf-8")) if PIN.exists() else {}
    pinned.pop("_comment", None)
    added = []
    for rel, hits in current.items():
        for hit, n in hits.items():
            if n > pinned.get(rel, {}).get(hit, 0):
                added.append(f"  + {rel}: {hit} (x{n}, pinned {pinned.get(rel, {}).get(hit, 0)})")
    removed = []
    for rel, hits in pinned.items():
        for hit, n in hits.items():
            if current.get(rel, {}).get(hit, 0) < n:
                removed.append(f"  - {rel}: {hit} (pinned x{n}, now {current.get(rel, {}).get(hit, 0)})")
    hint = "\nReview it, then run: python3 tests/fixtures/test_craftflow_network_calls.py --update"
    check("no new network call sites", not added, "New network call site(s):\n" + "\n".join(added) + hint)
    check("pin has no stale entries", not removed, "Pinned call site(s) no longer present:\n" + "\n".join(removed) + hint)


def main() -> int:
    if "--update" in sys.argv[1:]:
        data = {"_comment": "Pinned network call sites; see test_craftflow_network_calls.py. Update with --update after review."}
        data.update(scan())
        PIN.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {PIN}")
        return 0
    test_detector()
    test_pinned_sites()
    print(f"\nResults: {_passes} passed, {len(_failures)} failed")
    return 1 if _failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
