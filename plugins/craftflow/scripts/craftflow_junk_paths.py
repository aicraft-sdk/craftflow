#!/usr/bin/env python3
"""Paths that are never source: dependency trees, tool caches and build output.

Shared by craftflow_staged_files_check.py (refuses to let them be committed) and craftflow_worktree_copy_fallback.py
(does not copy them from a BUILD worktree into the main tree). The list is applied whether or not the repository has a
.gitignore, because a repo without one (seen on a `node --test` repo where `npx vitest run` left node_modules/.vite
caches behind) otherwise gets them committed.
"""
from __future__ import annotations

JUNK_DIR_NAMES = frozenset({
    "node_modules", ".vite", ".vitest", ".cache", ".parcel-cache", ".turbo", ".next", ".nuxt", ".svelte-kit", ".nx",
    "coverage", ".nyc_output", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".venv", "venv",
    ".gradle", "dist", "build", "out",
})
JUNK_FILE_NAMES = frozenset({".eslintcache", ".DS_Store", "Thumbs.db", "npm-debug.log", "yarn-error.log", ".coverage"})
JUNK_SUFFIXES = (".pyc", ".pyo", ".tsbuildinfo")


def junk_reason(rel_path: str) -> "str | None":
    """Short reason when a repo-relative path is junk, else None. Accepts '/' or '\\' separators."""
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    if not parts:
        return None
    for part in parts[:-1]:
        if part in JUNK_DIR_NAMES:
            return f"{part}/"
    base = parts[-1]
    if base in JUNK_FILE_NAMES:
        return f"cache file {base}"
    for suffix in JUNK_SUFFIXES:
        if base.endswith(suffix):
            return f"compiled {suffix}"
    return None


def is_junk(rel_path: str) -> bool:
    return junk_reason(rel_path) is not None
