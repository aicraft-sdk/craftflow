#!/usr/bin/env python3
"""SessionStart hook: keep Craftflow's per-session scratch out of `git status`, and seed empty project memory.

Bench 2026-12-09: 14 of 40 Craftflow final reports warned the user about an untracked `.craftflow/` folder, and the
judge scored that as noise (report score -0.30 vs plain Claude Code). This adds the transient state paths to
`.git/info/exclude` (local, never committed, never touches .gitignore or a tracked file) once per clone. Versioned
state such as `.craftflow/state/project/*.json` stays visible to git. Best effort: a worktree (`.git` is a file), no
git repo, or any error is silence, and the hook always exits 0.

Seeding: a fresh project has no `.craftflow/state/project/{activeContext,patterns,progress}.md`. The router reads them
as MISSING and its auto-heal rule tells it to Write them, which the pretooluse guard denies (memory files are router-
owned), so every run lost 3 tool calls to the guard (2026-12-18 bench, 15 denials in 5 runs). The hook creates the three
files once with their required section headings, only when neither project/ nor the legacy root-flat layer holds any.
"""
import os
import sys

MARK = "# craftflow transient state (added by craftflow)"
LINES = (
    ".craftflow/state/workflows/", ".craftflow/state/.*", ".craftflow/state/*.md", ".craftflow/state/*.json",
    ".craftflow/state/*.log", ".craftflow/state/project/*.md", ".craftflow/state/project/*.lock",
    ".craftflow/state/context-nudge/", ".craftflow/review/", ".craftflow/state/project/skill-candidates.json",
)


def exclude_transient(root):
    """Append the block to <root>/.git/info/exclude unless it is already there. True when it wrote."""
    info = os.path.join(root, ".git", "info")
    if not os.path.isdir(info):
        return False
    path = os.path.join(info, "exclude")
    text = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    if MARK in text:
        return False
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(("" if not text or text.endswith("\n") else "\n") + MARK + "\n" + "\n".join(LINES) + "\n")
    return True


def seed_memory(root):
    """Create the three project memory files with their required headings. True when it wrote them."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from craftflow_state_digest import MEMORY_FILES, REQUIRED_SECTIONS

    state = os.path.join(root, ".craftflow", "state")
    project = os.path.join(state, "project")
    for base in (project, state):
        if any(os.path.isfile(os.path.join(base, name)) for name in MEMORY_FILES):
            return False
    os.makedirs(project, exist_ok=True)
    for name in MEMORY_FILES:
        title = "# " + {"activeContext.md": "Active Context", "patterns.md": "Patterns", "progress.md": "Progress"}[name]
        body = "\n\n".join("## " + heading for heading in REQUIRED_SECTIONS[name])
        with open(os.path.join(project, name), "x", encoding="utf-8", newline="\n") as fh:
            fh.write(title + "\n\n" + body + "\n")
    return True


def main():
    root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    try:
        sys.stdin.read()
        exclude_transient(root)
    except Exception:
        pass
    try:
        seed_memory(root)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
