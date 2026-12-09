#!/usr/bin/env python3
"""plan_commit: a heredoc's consumer is its own command (and pipeline), not the whole line.

2026-12-09 benchmark: `python3 -m pytest -q 2>&1 | tail -1 && git add ... && git commit -q -F - <<'EOF'` was denied as
"unparseable" because `python3` earlier on the line made the commit message body count as executed code, so it was lexed
as shell and its backticks/apostrophes broke the tokenizer. The body is git's stdin, so it is blanked like any inert body.

Run: python3 tests/fixtures/test_plan_commit_heredoc_consumer.py
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_policy_guards as pg

BT = "`"
MSG = "feat: add BuyXGetY\n\nItem promos run first; " + BT + "PercentOff" + BT + " can't stack.\n"


def verdict(repo, command):
    rc, out, _ = pg.run(pg.BASH_GUARD, pg.bash(command, repo), repo)
    return rc, pg.decision(out)[0] if out else "allow", out


def main() -> int:
    try:
        repo = pg.make_repo(ignore_plans=False)
        (repo / "a.txt").write_text("x\n")
        bench = "python3 -m pytest -q 2>&1 | tail -1 && git add a.txt && git commit -q -F - <<'EOF'\n" + MSG + "EOF\ngit log --oneline -1"
        rc, got, out = verdict(repo, bench)
        pg.check("bench_shape_allows", rc == 0 and got == "allow", f"out={out!r}")
        pg.git(repo, "reset", "-q")
        (repo / "docs" / "plans" / "x.md").write_text("changed\n")
        plan = "python3 -m pytest -q | tail -1 && git add -f docs/plans/x.md && git commit -q -F - <<'EOF'\n" + MSG + "EOF\n"
        rc, got, out = verdict(repo, plan)
        pg.check("bench_shape_with_plan_still_denies", rc == 0 and got == "deny", f"out={out!r}")
        piped = "git add -f docs/plans/x.md; cat <<'EOF' | python3\nprint('" + BT + "')\nEOF\n"
        rc, got, out = verdict(repo, piped)
        pg.check("heredoc_piped_to_python_still_denies_plan", rc == 0 and got == "deny", f"out={out!r}")
    finally:
        for path in pg._scratch:
            shutil.rmtree(path, ignore_errors=True)
    print(f"Results: {pg._passes} passed, {len(pg._errors)} failed")
    for line in pg._errors:
        print(line)
    return 1 if pg._errors else 0


if __name__ == "__main__":
    sys.exit(main())
