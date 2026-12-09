#!/usr/bin/env python3
"""PreToolUse guard for the Bash tool.

Blocks rm/rmdir invocations whose resolved target path escapes the
session's own current working directory (the agent's assigned worktree
or the project root) -- e.g. a relative-path traversal like
`.claude/worktrees/wf-xxx/../../..` that resolves above the worktree.

See docs/incidents/2026-07-25-phase3-verifier-rm-attempt.md: a dispatched
subagent issued exactly this shape of command and was only stopped by the
harness's own built-in destructive-command detector, not by anything
craftflow shipped. This hook is craftflow's own deterministic layer for
the same failure mode.
"""
from __future__ import annotations

import fnmatch
import itertools
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from craftflow_hooklib import (
    CONTROL_OPERATORS,
    command_has_traversal_or_wildcard,
    extract_redirect_targets,
    is_cursor_host,
    is_env_assignment,
    latest_live_workflow_payload,
    load_input,
    load_mode,
    load_policy,
    log_event,
    looks_dynamic,
    policy_value,
    matches_memory_finalize_permit_shape,
    memory_finalize_permit_path,
    pretool_deny,
    project_state_dir,
    _project_root_from_cwd,
    resolve_confinement,
    resolve_toggle_decision,
    split_subcommands,
    state_root,
    workflows_dir,
)

# Plain command-name match: positional-token target model applies unchanged
# (existing `_positional_targets()` walk). `chmod` uses the identical
# positional-token model but is tracked separately per the design's
# disclosed imprecision on the mode-string token (e.g. `777` in
# `chmod 777 path` is harmlessly-but-uselessly resolved as a path too).
SIMPLE_DESTRUCTIVE = {"rm", "rmdir", "mv", "shred", "truncate"}

# Critical top-level children of cwd: "configurable" per the design means
# editable-in-source, not a new hook-mode.json schema key (Durable Decision,
# plan line 17).
CRITICAL_TOP_LEVEL_CHILDREN = (".git", "packages", "tools")

# The 3 memory .md files -- duplicated-by-design from
# craftflow_pretooluse_guard.py's identically-named constant/helper (Task
# 3.2 step 2): bash_guard.py and pretooluse_guard.py are separate scripts
# with no import dependency between them, each independently defining its
# own protected-path membership.
PROTECTED_MEMORY_FILES = ("activeContext.md", "patterns.md", "progress.md")

_DD_OF_RE = re.compile(r"^of=(.+)$")

# mv's long-option destination -- carries a real path despite starting with
# "-", so it must not be silently skipped as a bare flag (HIGH 6).
_TARGET_DIRECTORY_RE = re.compile(r"^--target-directory=(.+)$")

# mv's ATTACHED short-option destination form (no space, no "=" -- e.g.
# `-t/tmp`), distinct from the bare `-t <dir>` two-token form (already
# handled by the generic positional fallback since the following token
# doesn't start with "-"). Finding 1, REM-FIX doubt-verify cycle 1: this
# attached form was silently skipped as a bare flag, hiding the real
# destination from confinement checking entirely.
_TARGET_DIRECTORY_SHORT_RE = re.compile(r"^-t(.+)$")

# Bundled short git-clean force flags where `f` isn't necessarily the first
# character (e.g. -xdf, -df) -- single leading "-", no "--", containing an
# `f` anywhere (CRITICAL 2).
_BUNDLED_SHORT_FORCE_RE = re.compile(r"^-[a-zA-Z]*f[a-zA-Z]*$")

# git subcommand-shaped destructive actions reachable via -exec/-execdir/
# -ok/-okdir, not just the exact "-exec" token (HIGH 4).
_FIND_ACTION_FLAGS = ("-exec", "-execdir", "-ok", "-okdir")

# git global options that consume a following, separate token as their
# argument (as opposed to --git-dir=<path>-style assignment flags).
_GIT_ARG_FLAGS = {"-C", "-c"}

# A path COMPONENT made up entirely of `*` characters -- matches both a
# plain single-star glob (`*`) and a globstar (`**`, `***`, ...; bash's
# `shopt -s globstar` recurses through arbitrarily many directory levels).
#
# Deliberately excludes a bare-wildcard-only component from
# `_component_matches_critical_child()` below (rather than folding it into
# that fnmatch-based check too): fnmatch.fnmatch(child, "*") is trivially
# True for every CRITICAL_TOP_LEVEL_CHILDREN name, so treating a
# content-free `*`/`**` as "matches a critical child" at an arbitrary
# top-level/descendant position would make `rm -rf ./*/build-tmp` (a
# documented must-stay-allowed shape) resolve to "top-level component `*`
# matches `packages`" and get denied -- a pure "matches everything" pattern
# carries no positional specificity, so it is handled ONLY by the two
# narrower, deliberately-separate rules that already cover it: the
# trailing-bare-wildcard check (this component as `resolved`'s OWN final
# name -- see `_is_in_cwd_critical()`) and the wildcard-immediately-
# precedes-a-critical-name-or-glob adjacency check (see
# `_has_wildcard_adjacent_critical_child()`). Every OTHER component --
# whether fully literal (`packages`) or a genuine partial glob
# (`pack*ages`) -- is unambiguous and routed through
# `_component_matches_critical_child()` (REM-FIX round 2, Critical Issue 2:
# a partial-wildcard component like `pack*ages`, a real valid bash glob
# expanding to `packages`, was previously neither a bare wildcard nor an
# exact string match, so it evaded detection entirely).
_BARE_WILDCARD_COMPONENT_RE = re.compile(r"^\*+$")

# Any character that gives a path COMPONENT glob semantics under bash
# filename expansion -- `*` (any run), `?` (single char), and `[` (the
# opening bracket of a `[seq]`/`[!seq]`/POSIX-class bracket expression).
# This is deliberately the SAME vocabulary `fnmatch` itself recognizes (the
# module `_component_matches_critical_child()` already delegates to below)
# -- not a hand-picked subset of it.
#
# REM-FIX round 3 (3rd consecutive code-review-found bypass in this same
# adjacency check): `_has_wildcard_adjacent_critical_child()` previously
# gated its "is the PRECEDING component a wildcard filler" test on
# `_BARE_WILDCARD_COMPONENT_RE` -- a stars-only regex. That's narrower than
# the glob vocabulary the sibling `_component_matches_critical_child()`
# helper already recognizes for the FOLLOWING (critical-name) component via
# `fnmatch`. A filler expressed as `?`, `[a]`, `[!x]`, or a partial-star
# (`*a`, `a*`) was therefore invisible as a FILLER even though the exact
# same shapes are correctly recognized when they form the critical name's
# OWN component instead (`./?/.git`, `./[a]/.git`, `./[!x]/packages`,
# `./*a/tools`, `./a*/packages` were all live-confirmed bypassed before this
# fix; `./*/.git` -- the original bare-star filler -- was already correctly
# denied). Generalized here to ANY component containing at least one glob
# metacharacter, mirroring the critical-name side rather than patching one
# more named shape -- see `_is_wildcard_like_filler_component()` below.
_WILDCARD_LIKE_CHAR_RE = re.compile(r"[*?\[]")

# REM-FIX (CRITICAL, live-confirmed bypass): a bash brace-expansion group
# (`{alt1,alt2,...}`) -- UNCONDITIONALLY expanded by bash, no `shopt`
# needed, unlike extglob below. `split_subcommands()`'s shlex tokenizer
# never splits on `{`/`}`/`,`, so a `{a,b}`-shaped component previously
# reached every matching function (`_component_matches_critical_child`,
# `_is_wildcard_like_filler_component`) as ONE opaque literal string --
# `fnmatch`'s glob vocabulary is exactly `*`/`?`/`[`, which does not
# understand brace groups at all, so `rm -rf ./{a,.git}` was live-confirmed
# ALLOWED. A brace pair with NO comma inside (`{single}`) is NOT a real
# bash brace-expansion group (bash leaves it as a literal string) --
# deliberately excluded so a literal `{single}`-named directory isn't
# mistaken for one.
#
# REM-FIX round 8 (CRITICAL, live-confirmed bypass, doubt-verify): the
# original single-pass `\{([^{}]+)\}` regex this comment used to describe
# required NON-EMPTY content between a `{` and the very NEXT `}` -- when a
# bare `}` appears immediately after an unquoted `{` (via ANSI-C decode,
# `$'\x7d'`/`$'\175'`, or plain literal text: `./{}a,.git}`), the regex
# cannot match at that `{` at all (its character class excludes `}`
# entirely, so it can never skip past one to look for a LATER close for
# the SAME `{`), and `_component_has_brace_group()` silently returned
# False -- falling through to the literal whole-string fnmatch that can
# never match a critical name. Real bash instead BACKTRACKS: when the
# content between `{` and a candidate `}` has no top-level comma (empty or
# otherwise), that `}` is NOT treated as the real close -- bash keeps
# scanning for a LATER `}` that DOES yield a comma-bearing span. Ground
# truth: `bash -c 'echo ./{}a,.git}'` -> `./}a ./.git` (the empty `{}`
# candidate is skipped; the group closes at the FINAL `}`, giving content
# `}a,.git`, which does have a comma).
#
# Fixed by replacing the single regex with `_iter_brace_groups()` below, a
# depth-aware scan (same character-counting technique as
# `_scan_brace_depth()`/`_scan_paren_depth()` elsewhere in this module)
# that, for each `{`, keeps extending past an invalid (comma-less)
# candidate close instead of giving up, and reports a component as
# unresolved/malformed -- rather than silently "no group here" -- when a
# `{` never finds ANY balancing `}` at all (fail CLOSED per this module's
# existing parse-failure convention, not a silent fnmatch fallthrough).
_MAX_BRACE_SCAN_ITERATIONS = 4096

# REM-FIX (CRITICAL, algorithmic-complexity DoS, live-timed): `_MAX_BRACE_SCAN_ITERATIONS`
# above only bounds a SINGLE `_scan_one_brace_group()` attempt. It does
# nothing to bound how many such attempts `_iter_brace_groups()`'s outer
# loop makes across ONE call -- that loop advances by only +1 character
# after a failed/malformed/no-comma attempt, so a component with many
# nested or adjacent comma-less brace pairs triggers up to O(n) independent
# attempts, each itself re-scanning `_content_has_top_level_comma()` over a
# GROWING content span every time it rejects a candidate close. For `n`
# perfectly-nested, comma-less empty brace pairs (`"{" * n + "}" * n`) this
# compounds into cubic-class blowup -- live-timed against THIS module's own
# `_iter_brace_groups()`: n=100 pairs (200 chars) ~0.03s, n=300 (600 chars)
# ~0.7s, n=600 (1200 chars) ~5.9s. The registered PreToolUse hook timeout
# for this script (hooks/hooks.json) is 10s, and this module's own
# documented invariant is that an uncaught crash / non-zero, non-2 exit
# does NOT block the tool call -- a timeout-killed hook process is the
# SAME "no blocking decision produced" failure mode, so a ~2KB adversarial
# command argument can silently fail this guard open.
#
# Fixed by threading a single GLOBAL budget counter through the ENTIRE
# `_iter_brace_groups()` call -- shared across every `_scan_one_brace_group()`
# attempt it makes, not reset per attempt -- decremented for both the
# character-by-character scan AND the cost of every
# `_content_has_top_level_comma()` re-scan (the actual hidden quadratic
# cost). Once the global budget is exhausted, the scan fails CLOSED
# (`malformed=True`), the same existing convention already used elsewhere
# in this file for an unresolvable/ambiguous brace structure -- never
# silently truncated as "no group found here". Generous enough for any
# realistic legitimate command (a real command component is nowhere near
# this size) but far below what would risk the registered 10s hook
# timeout.
_MAX_BRACE_SCAN_TOTAL_BUDGET = 20000

# REM-FIX (CRITICAL, algorithmic-complexity DoS variant -- unbounded CALL
# COUNT, not just unbounded cost within one call): the fix above bounds the
# total work `_iter_brace_groups()` can do WITHIN a single call (one path
# COMPONENT's own brace-scan attempt), but does nothing to bound how MANY
# such calls happen across one guard invocation. `_has_wildcard_adjacent_
# critical_child()` below calls `_component_has_brace_group()` -- which,
# pre-fix, created a FRESH, fully-reset `_MAX_BRACE_SCAN_TOTAL_BUDGET`-sized
# budget every time -- once per path COMPONENT in `resolved.parts`, with NO
# cap on how many components a single destructive-command argument may
# contain. A target made of many small, individually-cheap-but-brace-
# bearing `/`-joined segments (each well under the per-call budget on its
# own, ~2ms/segment observed vs ~0.003ms/segment for a plain segment) pays
# that per-segment cost N times over with nothing bounding N -- cost is
# LINEAR in segment count. Router-confirmed timings (command =
# `rm -rf ./` + N segments of `"{"*30+"}"*30` joined by `/`): n=500
# segments (30KB command) 0.75s, n=1500 (91KB) 2.88s, n=3000 (183KB) 6.14s,
# n=6000 (~366KB) 13.4-15.0s -- exceeding the registered 10s PreToolUse
# hook timeout in hooks/hooks.json. A timeout-killed hook process is this
# module's own documented "no blocking decision produced" case (see
# `_destructive_targets()`'s docstring on HIGH 7): the destructive command
# proceeds UNBLOCKED -- the SAME fail-open risk class as the single-call
# DoS fixed directly above.
#
# Fixed by converting `_MAX_BRACE_SCAN_TOTAL_BUDGET` from a fresh
# PER-CALL allowance into a single, PROCESS-WIDE budget shared across
# EVERY `_iter_brace_groups()` call made during the CURRENT hook
# invocation -- a true global counter spanning ALL path components
# examined across the whole command, not reset per component and not
# reset per call. Once this shared budget is exhausted, every subsequent
# `_iter_brace_groups()` call (for any component, from any call site) fails
# CLOSED immediately (`malformed=True`, O(1) cost, no scanning attempted)
# instead of ever running a fresh scan -- bounding the TOTAL brace-scan
# work for the entire guard invocation to one fixed ceiling no matter how
# many brace-bearing path components the target contains. Reset exactly
# once per hook invocation, at the very top of `main()` -- see
# `_reset_global_brace_scan_budget()` below; a direct caller that never
# goes through `main()` (e.g. a white-box unit test) gets a lazily
# initialized fresh budget on first use instead of crashing, via
# `_global_brace_scan_budget_list()`.
_global_brace_scan_budget: "list | None" = None


def _reset_global_brace_scan_budget() -> None:
    """Reset the process-wide brace-scan budget shared by every
    `_iter_brace_groups()` call for the remainder of this hook invocation.
    MUST be called exactly once, at the very top of `main()`, before any
    subcommand or path-component parsing begins -- see the module-level
    docstring on `_MAX_BRACE_SCAN_TOTAL_BUDGET` above for the call-COUNT DoS
    this closes."""
    global _global_brace_scan_budget
    _global_brace_scan_budget = [_MAX_BRACE_SCAN_TOTAL_BUDGET]


def _global_brace_scan_budget_list() -> list:
    """Return the shared, process-wide budget list, lazily initializing it
    to a fresh full budget if `_reset_global_brace_scan_budget()` was never
    called first (e.g. a unit test invoking `_iter_brace_groups()` or a
    sibling helper directly, rather than through `main()`) -- never raises
    just because the reset step was skipped."""
    global _global_brace_scan_budget
    if _global_brace_scan_budget is None:
        _global_brace_scan_budget = [_MAX_BRACE_SCAN_TOTAL_BUDGET]
    return _global_brace_scan_budget


def _content_has_top_level_comma(content: str) -> bool:
    """True if `content` contains a `,` at brace-nesting depth 0 -- nested
    `{`/`}` pairs within `content` are depth-tracked (and CLAMPED at a
    minimum of 0, since `content` may itself carry a stray, unmatched `}`
    left over from a skipped invalid candidate close -- e.g. content
    `"}a,.git"` from the empty-pair backtrack above -- which must be
    treated as ordinary literal text, not as closing a nesting level that
    was never opened)."""
    depth = 0
    for ch in content:
        if ch == "{":
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
        elif ch == "," and depth == 0:
            return True
    return False


def _split_top_level_commas(content: str) -> list:
    """Split `content` on every `,` at brace-nesting depth 0 only -- a
    comma INSIDE a nested `{...}` group is left alone for that nested
    group's own later expansion round. Same depth-clamping as
    `_content_has_top_level_comma()` above, for the same reason."""
    parts = []
    depth = 0
    last = 0
    for idx, ch in enumerate(content):
        if ch == "{":
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
        elif ch == "," and depth == 0:
            parts.append(content[last:idx])
            last = idx + 1
    parts.append(content[last:])
    return parts


def _scan_one_brace_group(text: str, open_idx: int, budget: list) -> tuple:
    """Find the valid (comma-bearing) closing `}` for the `{` at
    `text[open_idx]`, backtracking past any invalid (empty or comma-less)
    candidate close exactly like real bash does. Returns
    (close_idx, content, malformed):

    - A candidate close is found the instant nesting depth returns to 0.
      If `text[open_idx + 1 : candidate_idx]` has no TOP-LEVEL comma, that
      close is rejected -- depth is reset to 1 (treating the rejected `}`
      as ordinary content, not a real terminator) and the scan keeps
      going, looking for a LATER `}` instead.
    - `close_idx=None, malformed=False` when depth returned to 0 at least
      once (a well-formed, but comma-less, pair like `{single}`) with no
      more `}` characters left to extend to -- NOT a real bash
      brace-expansion group; deliberately left as ordinary literal text
      (pre-existing, documented behavior).
    - `close_idx=None, malformed=True` when depth NEVER returns to 0 at
      all across the rest of `text` -- a genuinely unbalanced/ambiguous
      `{` with no matching `}` anywhere -- callers MUST fail CLOSED on
      this (Behavior Contract rule 9), never silently treat it as
      "no group here". Also `malformed=True` when the GLOBAL `budget`
      (shared across the WHOLE `_iter_brace_groups()` call this attempt
      belongs to -- see that function's docstring) runs out mid-scan --
      fail CLOSED rather than silently truncating the scan as
      "no group here" (REM-FIX, algorithmic-complexity DoS).

    `budget`: a single-element list `[remaining]`, decremented for every
    character examined by THIS attempt's own while loop AND for the full
    cost of every `_content_has_top_level_comma()` re-scan this attempt
    performs (the actual hidden quadratic cost -- each rejected candidate
    close re-scans a content span that only grows as the attempt
    continues). Mutated in place so the running total persists across
    every attempt `_iter_brace_groups()` makes, not just this one."""
    depth = 1
    ever_balanced = False
    idx = open_idx + 1
    n = len(text)
    iterations = 0
    while idx < n:
        iterations += 1
        budget[0] -= 1
        if budget[0] <= 0:
            return None, None, True
        if iterations > _MAX_BRACE_SCAN_ITERATIONS:
            return None, None, True
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                ever_balanced = True
                content = text[open_idx + 1 : idx]
                budget[0] -= len(content)
                if budget[0] <= 0:
                    return None, None, True
                if _content_has_top_level_comma(content):
                    return idx, content, False
                depth = 1
        idx += 1
    if ever_balanced:
        return None, None, False
    return None, None, True


def _iter_brace_groups(text: str) -> tuple:
    """Scan `text` left to right for every valid, non-overlapping,
    OUTERMOST brace-expansion group (using `_scan_one_brace_group()`'s own
    backtrack-past-invalid-candidate matching). Returns
    (groups, malformed) where `groups` is a list of
    `(start_idx, end_idx, content)` tuples (`end_idx` one past the closing
    `}`, matching `re.Match.start()`/`.end()` semantics so existing
    substitution call sites need no offset changes) in left-to-right
    order, and `malformed=True` if ANY `{` in `text` never found a
    balancing `}` at all (fail-CLOSED signal; see `_scan_one_brace_group()`
    docstring).

    REM-FIX (CRITICAL, algorithmic-complexity DoS): a GLOBAL budget counter
    is threaded through EVERY `_scan_one_brace_group()` attempt this call
    makes -- not reset per attempt. `_MAX_BRACE_SCAN_ITERATIONS` alone only
    bounds a single attempt; it does nothing to bound the total work across
    the many independent attempts this outer loop can trigger for a
    component with many nested/adjacent comma-less brace pairs (see that
    constant's own module-level docstring for the live-timed blowup this
    closes). Once the shared budget is exhausted mid-scan, this loop stops
    immediately (fails CLOSED, `malformed=True`) rather than continuing to
    burn through the rest of `text` one attempt at a time.

    REM-FIX (CRITICAL, algorithmic-complexity DoS variant -- unbounded CALL
    COUNT): the budget obtained below is the shared, PROCESS-WIDE budget
    (`_global_brace_scan_budget_list()`) -- NOT a fresh list created here --
    so it persists across every call this function receives during the
    whole hook invocation, not just across the attempts within ONE call.
    This is what bounds the total cost of scanning MANY brace-bearing path
    components (e.g. many `/`-joined segments in one destructive-command
    target), where a fresh per-call budget would let each component pay its
    own full scan cost independently, multiplying linearly with component
    count (see `_MAX_BRACE_SCAN_TOTAL_BUDGET`'s own module-level docstring
    for the live-timed blowup this closes)."""
    groups = []
    malformed = False
    idx = 0
    n = len(text)
    budget = _global_brace_scan_budget_list()
    while idx < n:
        if budget[0] <= 0:
            malformed = True
            break
        if text[idx] != "{":
            idx += 1
            continue
        close_idx, content, is_malformed = _scan_one_brace_group(text, idx, budget)
        if is_malformed:
            malformed = True
            idx += 1
            continue
        if close_idx is None:
            idx += 1
            continue
        groups.append((idx, close_idx + 1, content))
        idx = close_idx + 1
    return groups, malformed


def _component_has_brace_group(component: str) -> bool:
    """True if `component` contains at least one valid, comma-bearing
    `{alt1,alt2,...}` brace-expansion group -- found via `_iter_brace_groups()`'s
    depth-aware backtracking scan, not a single-pass regex (REM-FIX round
    8). Also True when `component` has an unbalanced/ambiguous `{`/`}`
    structure `_iter_brace_groups()` cannot fully resolve (`malformed`) --
    fail CLOSED (treated as a brace-bearing, potentially-dangerous
    component requiring full critical-child checking) rather than silently
    treating an unresolvable shape as "no brace group here"."""
    groups, malformed = _iter_brace_groups(component)
    return bool(groups) or malformed


# REM-FIX (composition-boundary bypass, follow-up to the round-4 brace-
# expansion hardening above): bound how many ROUNDS of nested-group
# expansion `_expand_brace_groups()` below will attempt, and how many total
# concrete alternatives one call may produce, before it gives up and fails
# CLOSED (treats the component as a match) instead of silently returning a
# partially-expanded, still-brace-containing set of "alternatives" as if
# expansion had converged. A real bash brace-expansion nesting depth this
# deep, or a fan-out this wide, is already deep into adversarial/DoS
# territory -- mirrors this module's existing `_scan_paren_depth()`/
# `_consume_git_flag_value()` "malformed span -> fail closed, never fail
# open" convention rather than open-ended recursion or an unbounded
# itertools.product cross product.
_MAX_BRACE_EXPANSION_ROUNDS = 6
_MAX_BRACE_EXPANSION_ALTERNATIVES = 512


def _expand_brace_groups(component: str) -> tuple:
    """Expand every `{alt1,alt2,...}` group in `component` into every
    concrete combination bash's own brace expansion would produce,
    including NESTED groups (`{a,{b,.git}}`) -- REM-FIX (CRITICAL,
    live-confirmed bypass): a nested shape like `rm -rf ./{a,{.git,c}}` was
    previously left with its OUTER braces as literal, unexpanded text (only
    the innermost group was found and expanded), so bash's real 3-way
    expansion (`./a ./.git ./c`) was never fully enumerated and the
    `.git`/`c` alternatives escaped detection.

    Fixed by RECURSING the same single-round match instead of running it
    once: each round finds every OUTERMOST valid group in the CURRENT
    candidate set (via `_iter_brace_groups()`'s depth-aware backtracking
    scan, REM-FIX round 8 -- replacing the prior single-pass `_BRACE_GROUP_RE`
    regex, which only ever matched a group with no braces INSIDE it and
    could never skip past an invalid empty/comma-less candidate close to
    find a later, valid one), splits each found group's content on its own
    TOP-LEVEL commas only (`_split_top_level_commas()` -- a comma inside a
    still-nested inner group is left alone for that inner group's own
    later round), then re-scans every produced alternative for further
    (now-unnested) groups on the NEXT round. A nested shape's inner group
    surfaces as an ordinary, no-longer-nested group once its enclosing
    outer group's own top-level-comma split isolates it into its own
    candidate string (e.g. `{a,{.git,c}}` -> round 1 finds the OUTER group
    (content `a,{.git,c}`, one top-level comma) -> alternatives `a` and
    `{.git,c}` -> round 2 expands the latter fully to `.git`/`c`). Cross
    product across multiple SIBLING groups within the same round-candidate
    (e.g. `{a,b}-{c,d}` -> 4 combinations) is preserved exactly as before,
    via itertools.product; substitution uses each group's ORIGINAL
    start/end offset against that round's OWN candidate string (not a
    running mutated copy), so multiple groups at different positions never
    drift out of alignment even when a chosen alternative's length differs
    from its group's own original span.

    Bounded by `_MAX_BRACE_EXPANSION_ROUNDS` (nesting depth) and
    `_MAX_BRACE_EXPANSION_ALTERNATIVES` (combinatorial fan-out) -- see their
    own module-level docstring above. Returns `(candidates, bound_exceeded)`:
    `bound_exceeded=True` signals the caller to treat the component as
    matching regardless of the (necessarily incomplete) candidate list,
    rather than silently treating the still-unresolved braces as inert
    literal text past either bound. Also `bound_exceeded=True` immediately,
    without even attempting a round, when `_iter_brace_groups()` reports a
    component as malformed (an unbalanced/ambiguous `{`/`}` structure it
    cannot fully resolve) -- fail CLOSED (Behavior Contract rule 9) rather
    than silently expanding only what little it COULD parse.

    Returns `([component], False)` unchanged when no comma-bearing brace
    group is present in `component` at all."""
    current = [component]
    for _ in range(_MAX_BRACE_EXPANSION_ROUNDS):
        next_round = []
        any_group_found = False
        for item in current:
            groups, malformed = _iter_brace_groups(item)
            if malformed:
                return [item], True
            if not groups:
                next_round.append(item)
                continue
            any_group_found = True
            alt_lists = [_split_top_level_commas(content) for (_start, _end, content) in groups]
            for combo in itertools.product(*alt_lists):
                pieces = []
                last_end = 0
                for (start, end, _content), alt in zip(groups, combo):
                    pieces.append(item[last_end:start])
                    pieces.append(alt)
                    last_end = end
                pieces.append(item[last_end:])
                next_round.append("".join(pieces))
                if len(next_round) > _MAX_BRACE_EXPANSION_ALTERNATIVES:
                    return next_round, True
        current = next_round
        if not any_group_found:
            return current, False
    # Depth bound hit -- fail CLOSED if any candidate still carries an
    # unresolved comma-bearing group, rather than treating the bound as
    # silent convergence.
    if any(_component_has_brace_group(item) for item in current):
        return current, True
    return current, False


# REM-FIX (CRITICAL, live-confirmed bypass, doubt-verify): bash's ANSI-C
# quoting (`$'...'`) decodes a bounded set of backslash escapes -- `\xHH`
# (hex), `\NNN` (1-3 digit octal), and the common single-character C
# escapes (`\n`, `\t`, `\\`, `\'`, ...) -- into literal bytes BEFORE the
# shell ever tokenizes the word. `$'\x2e\x67\x69\x74'` decodes to the
# literal string `.git` (ground truth: `bash -c "echo \$'\x2e\x67\x69\x74'"`
# -> `.git`).
#
# `split_subcommands()`'s shlex tokenizer (posix=True) strips the `$'...'`
# quote MARKERS via its own POSIX single-quote handling, but POSIX single
# quotes never process backslash escapes -- the resulting token still
# carries the RAW, undecoded escape text with a leading "$" (e.g.
# `"$\\x2e\\x67\\x69\\x74"`). `looks_dynamic()` ("$" in token) fires on
# that raw text, short-circuiting `_positional_targets()` to "unresolvable"
# BEFORE the decoded literal is ever matched against
# CRITICAL_TOP_LEVEL_CHILDREN -- and `command_has_traversal_or_wildcard()`
# has zero ANSI-C-quote awareness either, so no corroborating traversal/
# wildcard signal fires, landing the whole command in the non-denying
# `unverifiable` bucket in main() (live-confirmed: `rm -rf
# $'\x2e\x67\x69\x74'` and the brace-wrapped `rm -rf
# ./{$'\x2e\x67\x69\x74',a}` were both ALLOWED).
#
# Fixed by decoding every `$'...'` span in the RAW command text -- applied
# once in main(), before split_subcommands()'s shlex ever consumes the
# distinguishing quote markers -- substituting each span with its OWN
# single-quoted decoded literal (re-escaping any embedded single quote via
# the standard POSIX `'"'"'` trick), so downstream shlex tokenization still
# produces exactly one token for it, now carrying the real decoded text
# instead of the raw escape sequence. A decoded `.git` then flows through
# the EXACT SAME literal-matching path as a plain, unquoted `.git` argument
# -- including, for the brace-wrapped form, the ALREADY-EXISTING
# `_component_matches_critical_child()` brace-expansion handling -- no new
# matching logic needed once the text is decoded early enough. This also
# correctly handles bash's own word-concatenation of a quoted fragment
# adjacent to a literal or another quoted fragment with no whitespace
# between them (e.g. `.` + `$'\x67\x69\x74'`, or two adjacent `$'...'`
# spans) purely as a side effect of only replacing the `$'...'` SPAN itself
# and leaving surrounding text untouched -- shlex's own concatenation
# behavior does the rest, exactly as real bash would.
#
# Bounded, static, fully-resolvable-from-text -- no real shell/subprocess
# invoked, mirroring `_expand_brace_groups()`'s own text-level expansion
# approach. A malformed/never-closing `$'...'` span (no matching closing
# quote) simply doesn't match `_ANSI_C_QUOTE_RE` and is left as literal,
# undecoded text -- it still contains a bare "$" and therefore still trips
# the existing `looks_dynamic()` fail-toward-unresolvable path unchanged.
_ANSI_C_QUOTE_RE = re.compile(r"\$'((?:[^'\\]|\\.)*)'")

# One $'...'-content escape sequence at a time: `\xHH` (1-2 hex digits),
# `\NNN` (1-3 octal digits), or `\<any other char>` (a single-character
# escape, or an unrecognized escape that bash itself would emit as the
# literal character with the backslash dropped).
_ANSI_C_ESCAPE_RE = re.compile(r"\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|.)", re.DOTALL)

_ANSI_C_SINGLE_CHAR_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
}


def _decode_ansi_c_escapes(inner: str) -> str:
    """Decode the escape sequences inside one `$'...'` span's own content
    (the text already extracted BETWEEN the quote markers -- the markers
    themselves are not part of `inner`). Recognizes `\\xHH` (1-2 hex
    digits), `\\NNN` (1-3 octal digits), and the common single-character C
    escapes bash's own $'...' documents; any other backslash-escaped
    character passes through as the literal character itself, matching
    bash's own "unrecognized escape -> literal char, backslash dropped"
    behavior."""

    def _replace(match: "re.Match") -> str:
        esc = match.group(1)
        if esc[0] in "xX" and len(esc) > 1:
            return chr(int(esc[1:], 16))
        if esc[0] in "01234567":
            return chr(int(esc, 8) & 0xFF)
        return _ANSI_C_SINGLE_CHAR_ESCAPES.get(esc, esc)

    return _ANSI_C_ESCAPE_RE.sub(_replace, inner)


def _expand_ansi_c_quotes(command: str) -> str:
    """Replace every `$'...'` span in `command` with its own decoded
    literal, re-quoted (plain single quotes, with any embedded single quote
    re-escaped via the standard POSIX `'"'"'` trick) so downstream shlex
    tokenization still produces exactly one token for it. A no-op (returns
    `command` unchanged) when no `$'...'` span is present at all."""

    def _replace(match: "re.Match") -> str:
        decoded = _decode_ansi_c_escapes(match.group(1))
        escaped = decoded.replace("'", "'\"'\"'")
        return f"'{escaped}'"

    return _ANSI_C_QUOTE_RE.sub(_replace, command)


def _is_wildcard_like_filler_component(component: str) -> bool:
    """True if `component` contains at least one bash glob metacharacter
    (`*`, `?`, or the opening `[` of a bracket expression -- including a
    POSIX character class like `[[:alpha:]]`, which also starts with `[`),
    making it a candidate WILDCARD FILLER for
    `_has_wildcard_adjacent_critical_child()` below.

    Deliberately broader than `_BARE_WILDCARD_COMPONENT_RE` (which only
    matches a component made ENTIRELY of `*` characters): a filler doesn't
    need to be a bare/content-free wildcard to be dangerous here, because
    this function is only ever used to gate the PRECEDING component in an
    adjacency pair -- the FOLLOWING component still has to independently
    match a real `CRITICAL_TOP_LEVEL_CHILDREN` name via
    `_component_matches_critical_child()` before anything is denied. This
    is what keeps `rm -rf ./*/build-tmp`-style shapes correctly ALLOWED
    regardless of the filler's exact glob shape: `build-tmp` doesn't match
    any critical child, so the pair never fires no matter how the filler is
    spelled (`*`, `?`, `[a]`, ...).

    Also True for a component containing a comma-bearing brace-expansion
    group (`{a,b}`) -- REM-FIX (CRITICAL): `rm -rf ./{a,b}/packages` is the
    identical middle-segment bypass shape as `rm -rf ./*/packages`, just
    with a finite, explicit enumeration standing in for the open-ended `*`."""
    return bool(_WILDCARD_LIKE_CHAR_RE.search(component)) or _component_has_brace_group(component)


def _component_matches_critical_child(component: str) -> bool:
    """True if `component` -- a single literal path-component string that
    may itself contain shell glob syntax (`*`) -- would, under bash's own
    glob expansion (including a globstar under `shopt -s globstar`), match
    one of CRITICAL_TOP_LEVEL_CHILDREN. Generalizes the prior exact-string
    membership check (`component in CRITICAL_TOP_LEVEL_CHILDREN`) to ALSO
    recognize a partial-wildcard component like `pack*ages` -- a real,
    valid bash glob that expands to `packages` -- via `fnmatch.fnmatch()`,
    which reduces to plain exact-string equality automatically when
    `component` contains no glob metacharacters at all (REM-FIX round 2,
    Critical Issue 2).

    A content-free bare-wildcard-only component (`*`, `**`, ...) is
    deliberately excluded here and returns False unconditionally -- see the
    `_BARE_WILDCARD_COMPONENT_RE` docstring above for why folding it into
    this same fnmatch check would over-block a documented must-stay-allowed
    shape (`rm -rf ./*/build-tmp`).

    REM-FIX (CRITICAL, live-confirmed bypass): when `component` contains a
    comma-bearing brace-expansion group (`{a,.git}`, `{tools,packages}`,
    including a NESTED group like `{a,{.git,c}}`), every concrete
    alternative bash would actually expand it to is checked independently
    via `_expand_brace_groups()` -- each expanded alternative is itself
    routed through the SAME fnmatch check below (so a brace alternative
    that is ITSELF a partial wildcard, e.g. `{a,pack*ages}`, is also
    caught, not just an exact literal name). If `_expand_brace_groups()`
    hit its own recursion/fan-out bound before fully resolving the group
    (`bound_exceeded=True`), this returns True unconditionally -- fail
    CLOSED on an adversarially-deep or wide brace shape rather than
    matching only against its (necessarily incomplete) candidate list."""
    if _BARE_WILDCARD_COMPONENT_RE.match(component):
        return False
    if _component_has_brace_group(component):
        candidates, bound_exceeded = _expand_brace_groups(component)
        if bound_exceeded:
            return True
        return any(
            fnmatch.fnmatch(child, candidate)
            for candidate in candidates
            for child in CRITICAL_TOP_LEVEL_CHILDREN
        )
    return any(fnmatch.fnmatch(child, component) for child in CRITICAL_TOP_LEVEL_CHILDREN)


def _split_command_name(tokens: list) -> tuple:
    """Return (command_name, rest_tokens), skipping leading env assignments."""
    idx = 0
    while idx < len(tokens) and is_env_assignment(tokens[idx]):
        idx += 1
    if idx >= len(tokens):
        return None, []
    return os.path.basename(tokens[idx]), tokens[idx + 1 :]


# Extglob pattern-list group prefix characters -- see the matching
# duplicated-by-design constant/docstring in craftflow_hooklib.py's
# `command_has_traversal_or_wildcard()` for why this is duplicated rather
# than cross-imported (a private, underscore-prefixed name), matching this
# module's existing PROTECTED_MEMORY_FILES precedent.
_EXTGLOB_PREFIX_CHARS = ("!", "@", "?", "+", "*")


def _positional_targets(rest: list) -> tuple:
    """Return (path_tokens, has_unresolvable_token) using the generic
    positional-token model: skip flags, collect the remaining tokens as
    candidate path targets. `--target-directory=<dir>` (mv's long-option
    destination) is a disguised path-carrying flag -- captured explicitly
    instead of being silently skipped like a bare flag (HIGH 6).

    REM-FIX (MEDIUM, live-confirmed bypass): an extglob pattern-list group
    (`!(scratch)`, requires `shopt -s extglob`) tokenizes via shlex's
    punctuation_chars=True as a FRAGMENTED span -- a token ending in one of
    `!`/`@`/`?`/`+`/`*` immediately followed by a literal `"("` token (e.g.
    `["./!", "(", "scratch", ")"]` for `./!(scratch)`), never as one token
    containing the group verbatim. `!(pattern-list)` in particular matches
    EVERYTHING except the given pattern-list -- an unbounded, real-
    directory-content-dependent expansion this guard cannot enumerate ahead
    of time (unlike a `{a,b}` brace group, whose alternatives are fully
    spelled out in the command text itself). The whole fragmented span is
    treated as one opaque, unresolvable target via `_scan_paren_depth()`
    (already used for `$(...)` fragment scanning) -- the same fail-closed
    treatment as a dynamic `$()`/backtick substitution -- rather than
    silently reducing to unrelated-looking literal path tokens.

    REM-FIX (composition-boundary bypass, follow-up to the above):
    `rm -rf ./{$(echo a),.git}` nests a `$(...)` command substitution
    INSIDE a brace-expansion group -- shlex's punctuation_chars=True splits
    the substitution's `(`/`)` into their own tokens exactly as above, but
    now the split happens MID-brace-group (e.g.
    `["./{$", "(", "echo", "a", ")", ",.git}"]`), fragmenting the enclosing
    `{...,...}` syntax across tokens before either the brace-detection
    logic (`_component_matches_critical_child`) or this function's own
    per-token model ever sees one clean component -- the trailing
    alternative (`",.git}"`) was previously appended as an unrelated-
    looking literal path token that matches nothing. A token with more `{`
    than `}` characters is this fragmented-brace-span signature (an intact
    brace group, nested or not, always tokenizes as exactly one token with
    BALANCED `{`/`}` counts -- see `_tokens_contain_unbalanced_brace()`'s
    docstring in craftflow_hooklib.py for why). The whole span is scanned
    via `_scan_brace_depth()` (the same technique as `_scan_paren_depth()`
    just above) and treated as one opaque, unresolvable target -- not
    fully re-parsed into concrete alternatives (that would require
    resolving the nested `$(...)` value itself, which this guard never
    attempts for any dynamic substitution) -- so none of its fragments are
    added as literal path tokens. This alone doesn't have to carry the
    deny decision: `command_has_traversal_or_wildcard()` (hooklib) also
    recognizes the same fragmented-brace signature, which is what routes
    this into `denied_dynamic` rather than the non-denying `unverifiable`
    bucket in main() below."""
    paths = []
    unresolvable = False
    past_flag_terminator = False
    idx = 0
    while idx < len(rest):
        token = rest[idx]
        if token == "--" and not past_flag_terminator:
            past_flag_terminator = True
            idx += 1
            continue
        if not past_flag_terminator and token.startswith("-") and token != "-":
            match = _TARGET_DIRECTORY_RE.match(token) or _TARGET_DIRECTORY_SHORT_RE.match(token)
            if match:
                captured = match.group(1)
                if looks_dynamic(captured):
                    unresolvable = True
                else:
                    paths.append(captured)
            idx += 1
            continue
        if token and token[-1] in _EXTGLOB_PREFIX_CHARS and idx + 1 < len(rest) and rest[idx + 1] == "(":
            unresolvable = True
            end_idx = _scan_paren_depth(rest, idx + 1)
            idx = len(rest) if end_idx is None else end_idx + 1
            continue
        if token.count("{") > token.count("}"):
            unresolvable = True
            end_idx = _scan_brace_depth(rest, idx)
            idx = len(rest) if end_idx is None else end_idx + 1
            continue
        if looks_dynamic(token):
            unresolvable = True
            idx += 1
            continue
        paths.append(token)
        idx += 1
    return paths, unresolvable


def _scan_paren_depth(rest: list, start_idx: int) -> "int | None":
    """Scan tokens from start_idx (inclusive) counting `(`/`)` CHARACTERS
    within each token -- NOT exact-token equality against a bare `"("`/
    `")"` -- so a fused multi-char token like `"))"` (produced by shlex for
    a doubly-nested substitution, `$(echo $(echo $x))`) correctly closes
    TWO levels of depth within that ONE token, instead of never being
    recognized as a closing paren at all (REM-FIX doubt-verify cycle 2, Bug
    2: the old exact-token-equality check left depth permanently non-zero
    for any fused closing-paren token, so the "unterminated" fallback fired
    and silently swallowed the rest of the command's tokens -- including
    the real subcommand -- into the span).

    Returns the index of the token in which depth first returns to 0, or
    None if depth never returns to 0 across every remaining token (a
    malformed/unbalanced span -- callers MUST fail CLOSED on None, not
    treat it as "consume to the end, conservative")."""
    depth = 0
    for idx in range(start_idx, len(rest)):
        for ch in rest[idx]:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return idx
    return None


def _scan_brace_depth(rest: list, start_idx: int) -> "int | None":
    """Same technique as `_scan_paren_depth()` above, but tracking `{`/`}`
    CHARACTER depth instead of `(`/`)` -- used to find where a FRAGMENTED
    brace-expansion span (one whose opening `{` didn't get a matching `}`
    within its own token, because a `$(...)`/backtick command substitution
    nested inside it forced shlex's punctuation_chars=True to split the
    substitution's `(`/`)` into their own separate tokens) actually closes
    (REM-FIX, composition-boundary bypass: `rm -rf ./{$(echo a),.git}`).

    `rest[start_idx]` is expected to be the token that OPENS the imbalance
    (more `{` than `}` characters within it) -- depth starts at 0 and this
    token's own characters are scanned first, exactly like
    `_scan_paren_depth()` does for its own start token.

    Returns the index of the token in which brace depth first returns to
    0, or None if it never does across every remaining token (a
    malformed/unbalanced span -- callers MUST fail CLOSED on None, same
    contract as `_scan_paren_depth()`)."""
    depth = 0
    for idx in range(start_idx, len(rest)):
        for ch in rest[idx]:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return idx
    return None


_GIT_TOKEN_SHAPE_RE = re.compile(r"^[a-zA-Z][a-zA-Z-]*$")


def _looks_like_subcommand_or_flag(token: str) -> bool:
    """True for a token that could plausibly be the NEXT git global flag or
    the actual subcommand -- a bare alphabetic identifier (e.g. "reset",
    "push", "clean", "status") or anything starting with "-". Used ONLY to
    decide when to STOP folding tokens into a git global flag's value that
    is known to contain a dynamic ($/backtick) component (see
    `_consume_git_flag_value()`): a fused non-whitespace suffix left over
    from an under-consumed `$(...)`/backtick span (e.g. a bare "(" or
    "=bar") never has this shape, so it keeps getting folded into the same
    value instead of being misread as the subcommand."""
    return bool(token) and (token.startswith("-") or bool(_GIT_TOKEN_SHAPE_RE.match(token)))


def _consume_git_flag_value(rest: list, pos: int) -> tuple:
    """Consume the full span of tokens making up ONE git global flag's
    value, where rest[pos] is either the value's own (possibly fragmented)
    token in full -- separate-arg form: `-C <value>`, `-c <value>`,
    `--git-dir <value>`, `--work-tree <value>` -- or the flag+value token
    itself for the ASSIGNMENT form (`--git-dir=<value>`,
    `--work-tree=<value>`), where a dynamic fragment's start is fused onto
    the END of that same token (e.g. `"--work-tree=$"`). Both shapes
    reduce to the identical detection: does rest[pos] END in a bare "$"
    immediately followed by "(" in the NEXT token, or does it OPEN an
    unterminated backtick?

    ROUND 4 (bugs 1 & 2, live-verified full bypasses): `-c`'s value is
    itself a `key=value` shell word, so a dynamic fragment can begin AFTER
    a static "key=" prefix fused into the SAME token -- `"foo=$"` for
    `-c foo=$(echo $x)` -- rather than the token being exactly `"$"`. The
    prior `_dynamic_span_end()` only ever recognized a bare
    `"$"`/backtick-prefixed token, so this value was never routed through
    fragment detection at all: the literal `"("` token immediately after
    was then misread as the git subcommand itself, silently defeating
    destructive-command detection entirely (bug 1). Symmetrically, once a
    dynamic span DOES close, a fused non-whitespace suffix immediately
    after the closing paren/backtick (e.g. `"=bar"` in
    `-c $(echo foo)=bar`) is ALWAYS emitted by shlex as its own separate
    token, indistinguishable at the token level from a genuinely separate
    next shell word -- verified directly: `"$(echo foo)=bar"` and
    `"$(echo foo) =bar"` (real whitespace before `=bar`) tokenize
    IDENTICALLY, because `punctuation_chars=True` shlex always splits a
    punctuation character like `)` into its own token regardless of
    whether real whitespace follows it. Given that unavoidable token-level
    ambiguity, once a value is known to be dynamic, every token
    immediately following the fragment's close that does NOT look like a
    plausible next git flag/subcommand (`_looks_like_subcommand_or_flag`)
    is folded into the same value span instead of being risked as the
    real subcommand -- fail-closed toward "still part of the untrusted
    value" (bug 2 was exactly the fused `"=bar"` token being misread as
    the subcommand next).

    Returns (value_is_dynamic, span_end_idx, malformed). span_end_idx is
    the index of the LAST token belonging to this value (the caller
    resumes scanning at span_end_idx + 1). malformed=True when a fragment
    opens but never closes -- caller MUST fail CLOSED (Behavior Contract
    rule 9), never treat malformed as "value ends here."
    """
    token = rest[pos]
    is_dynamic = looks_dynamic(token)
    span_end = pos

    if token == "$" or token.endswith("=$"):
        if pos + 1 < len(rest) and rest[pos + 1] == "(":
            found = _scan_paren_depth(rest, pos + 1)
            if found is None:
                return True, None, True
            span_end = found
        # else: a bare trailing "$"/"=$" with no following "(" -- dynamic
        # (e.g. a plain $VAR) but not a $(...) fragment; nothing more to
        # consume structurally.
    elif token.count("`") % 2 == 1:
        # An odd number of backticks means THIS token OPENS a backtick
        # substitution it does not itself close (e.g. "foo=`echo", or a
        # bare "`echo" for -C's own value) -- scan forward for the token
        # that closes it.
        scan_idx = pos + 1
        closed = False
        while scan_idx < len(rest):
            if "`" in rest[scan_idx]:
                span_end = scan_idx
                closed = True
                break
            scan_idx += 1
        if not closed:
            return True, None, True

    if is_dynamic:
        while span_end + 1 < len(rest) and not _looks_like_subcommand_or_flag(rest[span_end + 1]):
            span_end += 1

    return is_dynamic, span_end, False


def _find_git_subcommand(rest: list) -> tuple:
    """Scan past git's global options (anything starting with `-` before the
    real subcommand) to find the actual subcommand token, instead of
    assuming `rest[0]` is it -- `git -C /tmp reset --hard`, `git --no-pager
    clean -fdx`, `git -c foo=bar reset --hard` all put a global flag first
    (CRITICAL 1). Handles -C <dir>/-c <k=v> (separate-arg flags) and
    --git-dir=<path>/--work-tree=<path> (assignment-style) or
    --git-dir <path>/--work-tree <path> (separate-arg form). Returns
    (subcommand_or_none, later_tokens, dir_override_or_none, malformed,
    dir_override_dynamic) -- dir_override is the -C/--git-dir/--work-tree
    directory the destructive target should resolve against, if the LAST
    such flag's value was static; malformed is True when a fragmented
    dynamic span (either form) never closed within the remaining tokens.

    Every occurrence of a value-taking global flag (-C/-c/--git-dir/
    --work-tree, either separate-arg or assignment form) is routed through
    the single shared `_consume_git_flag_value()` (ROUND 4 consolidation --
    covers both plain single-token values and fragmented `$(...)`/backtick
    substitutions, including a value fragment beginning mid-token after a
    static `key=` prefix, and a fused non-whitespace suffix immediately
    after the fragment's close).

    dir_override_dynamic is an ACCUMULATOR, not a last-write-wins scalar
    (ROUND 4, bug 3): True if ANY occurrence of -C/--git-dir/--work-tree
    across the WHOLE command had a dynamic/unresolvable value, even if a
    LATER occurrence of the same or a different one of these flags looks
    fully static -- it never resets back to False once set, so an earlier
    dynamic flag's taint cannot be silently overwritten by a later static
    one (live-verified pre-fix bypass: `git -C $(dynamic) -C docs reset
    --hard` lost the first flag's taint entirely once the second, static-
    looking `-C docs` overwrote `dir_override`).

    A fragmented span that never closes (`malformed=True`) is NOT treated
    as "no subcommand found = non-destructive" -- callers must fail CLOSED
    (Behavior Contract rule 9; see `_match_destructive_shape()`'s git
    branch)."""
    dir_override = None
    dir_override_dynamic = False
    idx = 0
    while idx < len(rest):
        token = rest[idx]
        if not token.startswith("-"):
            return token, rest[idx + 1 :], dir_override, False, dir_override_dynamic
        if token in _GIT_ARG_FLAGS:
            if idx + 1 < len(rest):
                value_idx = idx + 1
                is_dynamic, span_end, malformed = _consume_git_flag_value(rest, value_idx)
                if malformed:
                    return None, [], dir_override, True, dir_override_dynamic
                if token == "-C":
                    if is_dynamic:
                        dir_override_dynamic = True
                        dir_override = None
                    else:
                        dir_override = rest[value_idx]
                idx = span_end + 1
            else:
                idx += 1
            continue
        if token.startswith("--git-dir=") or token.startswith("--work-tree="):
            value = token.split("=", 1)[1]
            is_dynamic, span_end, malformed = _consume_git_flag_value(rest, idx)
            if malformed:
                return None, [], dir_override, True, dir_override_dynamic
            if is_dynamic:
                dir_override_dynamic = True
                dir_override = None
            else:
                dir_override = value
            idx = span_end + 1
            continue
        if token in ("--git-dir", "--work-tree") and idx + 1 < len(rest):
            value_idx = idx + 1
            is_dynamic, span_end, malformed = _consume_git_flag_value(rest, value_idx)
            if malformed:
                return None, [], dir_override, True, dir_override_dynamic
            if is_dynamic:
                dir_override_dynamic = True
                dir_override = None
            else:
                dir_override = rest[value_idx]
            idx = span_end + 1
            continue
        idx += 1
    return None, [], dir_override, False, dir_override_dynamic


def _has_force_flag(tokens: list) -> bool:
    """True if any token is exactly -f/--force, or a bundled short-option
    token (single leading -, no --) containing an `f` anywhere -- e.g.
    -xdf, -df, not just tokens where `f` happens to be first (CRITICAL 2)."""
    for token in tokens:
        if token in ("-f", "--force"):
            return True
        if _BUNDLED_SHORT_FORCE_RE.fullmatch(token):
            return True
    return False


def _is_destructive_git(rest: list) -> tuple:
    """git clean -f*/--force, git reset --hard, git push --force (literal
    flag only -- -f/--force-with-lease are a disclosed, deliberate scope
    boundary, not covered here). Returns (is_destructive, dir_override,
    malformed, dir_override_dynamic) -- malformed=True forces
    is_destructive=True regardless of which subcommand (if any) was found:
    an unterminated/malformed fragmented dynamic span must not silently
    un-recognize an otherwise-destructive git invocation (REM-FIX
    doubt-verify cycle 2, Bug 2 continuation; Behavior Contract rule 9).
    dir_override_dynamic is threaded straight through from
    `_find_git_subcommand()`'s accumulator (ROUND 4, bug 3)."""
    subcommand, later, dir_override, malformed, dir_override_dynamic = _find_git_subcommand(rest)
    if malformed:
        return True, dir_override, True, dir_override_dynamic
    if subcommand is None:
        return False, dir_override, False, dir_override_dynamic
    if subcommand == "clean":
        return _has_force_flag(later), dir_override, False, dir_override_dynamic
    if subcommand == "reset":
        return "--hard" in later, dir_override, False, dir_override_dynamic
    if subcommand == "push":
        return "--force" in later, dir_override, False, dir_override_dynamic
    return False, dir_override, False, dir_override_dynamic


def _dd_target(tokens: list) -> tuple:
    """Scan tokens for an `of=<path>` argument and return
    (path_tokens, has_unresolvable_token) -- dd's overwrite target is
    key=value, not a positional token, so the generic positional-token
    extractor cannot see it. When no `of=` token is present (e.g. a bare
    `dd if=... > file` stdout redirect with no `of=` at all), fall back to
    this dd invocation's own >/>> redirect target via
    hooklib.extract_redirect_targets() -- otherwise the whole subcommand is
    invisible to this guard (CRITICAL 3, Phase 2).

    A dynamic ($/backtick) captured `of=` value is excluded from the
    returned path tokens and flags has_unresolvable=True, exactly like the
    generic positional-target path (`_positional_targets`) already does for
    every other command shape (CRITICAL 2, REM-FIX Phase 3 review+hunt):
    this branch previously hardcoded has_unresolvable=False unconditionally,
    never calling looks_dynamic() on the captured value, so
    `dd if=/dev/zero of=$(echo ../../etc/passwd) bs=1 count=1` silently
    resolved the still-unexpanded substitution text as a harmless-looking
    in-cwd path instead of being flagged as an opaque dynamic target subject
    to the traversal-fail-closed logic in main()."""
    of_values = [match.group(1) for token in tokens for match in [_DD_OF_RE.match(token)] if match]
    if of_values:
        paths = []
        unresolvable = False
        for value in of_values:
            if looks_dynamic(value):
                unresolvable = True
            else:
                paths.append(value)
        return paths, unresolvable

    # No `of=` token present (a bare `dd ... > file` stdout redirect) --
    # fall back to this dd invocation's own >/>> redirect target. A dynamic
    # ($/backtick) redirect target is excluded from the returned path
    # tokens and flags has_unresolvable=True, exactly like the `of=` branch
    # immediately above already does (doubt-verify generalization gap: this
    # fallback previously hardcoded has_unresolvable=False unconditionally,
    # never calling looks_dynamic() on the extracted redirect target, so a
    # dynamic bare-redirect target combined with a traversal literal
    # elsewhere in the command was silently allowed).
    redirect_paths = []
    redirect_unresolvable = False
    for value in extract_redirect_targets(" ".join(tokens)):
        if looks_dynamic(value):
            redirect_unresolvable = True
        else:
            redirect_paths.append(value)
    return redirect_paths, redirect_unresolvable


def _is_destructive_find(rest: list) -> bool:
    """find is destructive if `-delete` is present, or any of
    -exec/-execdir/-ok/-okdir (HIGH 4 -- not just the exact `-exec` token)
    is followed by an `rm` token before the next `;`/`+` terminator (the
    terminator is typically already consumed as a subcommand separator by
    split_subcommands, so scanning to the end of `rest` is equivalent)."""
    if "-delete" in rest:
        return True
    for flag in _FIND_ACTION_FLAGS:
        if flag in rest:
            exec_idx = rest.index(flag)
            for token in rest[exec_idx + 1 :]:
                if token in (";", "+"):
                    break
                if os.path.basename(token) == "rm":
                    return True
    return False


def _find_search_paths(rest: list) -> tuple:
    """find's own leading positional (non-flag) arguments are its search
    path(s); the first flag-like token starts the expression, not a
    target -- same escape/in-cwd logic as rm's own target.

    A dynamic ($/backtick) search-path token is excluded from the returned
    path tokens and flags has_unresolvable=True, exactly like
    `_positional_targets()` already does for every other command shape and
    `_dd_target()` does for dd's `of=` value -- this generalizes the same
    fix to find's own captured tokens (doubt-verify generalization gap:
    this branch previously hardcoded has_unresolvable=False unconditionally,
    never calling looks_dynamic() on the captured search path, so a dynamic
    search path combined with a traversal literal elsewhere in the command
    was silently allowed instead of being flagged as an opaque dynamic
    target subject to the traversal-fail-closed logic in main())."""
    paths = []
    unresolvable = False
    for token in rest:
        if token.startswith("-"):
            break
        if looks_dynamic(token):
            unresolvable = True
        else:
            paths.append(token)
    return paths, unresolvable


def _destructive_targets(tokens: list) -> tuple:
    """Return (command_name, path_tokens, has_unresolvable_token) for one
    subcommand if it matches a destructive-command shape, else
    (None, [], False). Any internal parsing exception in the newer
    command-shape logic (git/dd/find/chmod's positional matching) falls
    back to a hardcoded conservative target, "." (cwd itself), instead of
    silently treating it as non-destructive/allowed (HIGH 7 -- Behavior
    Contract rule 9).

    The fallback deliberately does NOT re-call any of the shape-specific
    functions it is guarding against (_positional_targets, _is_destructive_git,
    _dd_target, etc.) -- doing so for non-structural commands (rm/mv/shred/
    truncate/chmod) previously re-invoked `_positional_targets` itself, the
    exact same function whose earlier call may have raised the exception in
    the first place. If `_positional_targets` was the failure source, that
    fallback call re-raised the identical uncaught exception, which
    propagated all the way through main() and crashed the hook process -- an
    uncaught crash (non-zero, non-2 exit) does not block the tool call, so
    this was a silent fail-open ALLOW of a genuinely destructive command
    (doubt-verify cycle 2, blocking finding). Routing every command family
    uniformly to "." makes ALL destructive-command shapes fail toward the
    same in-cwd-critical deny path when their shape-specific parsing raises,
    regardless of which specific function was the source of the exception."""
    command_name, rest = _split_command_name(tokens)
    if command_name is None:
        return None, [], False

    try:
        return _match_destructive_shape(command_name, rest)
    except Exception as exc:
        log_event(
            "plugin_pretooluse_bash_guard",
            {
                "event": "pretool_guard_parse_error",
                "command_name": command_name,
                "error": repr(exc),
                "reason": "fell_back_to_conservative_cwd_target",
            },
        )
        return command_name, ["."], False


def _match_destructive_shape(command_name: str, rest: list) -> tuple:
    """The actual per-command-shape matching `_destructive_targets` wraps
    in a try/except -- kept separate so the exception boundary is explicit
    about exactly what it's guarding."""
    if command_name in SIMPLE_DESTRUCTIVE or command_name == "chmod":
        paths, unresolvable = _positional_targets(rest)
        return command_name, paths, unresolvable

    if command_name == "git":
        is_destructive, dir_override, malformed, dir_override_dynamic = _is_destructive_git(rest)
        if malformed:
            # Fail CLOSED (Behavior Contract rule 9; REM-FIX doubt-verify
            # cycle 2, Bug 2 continuation): an unterminated/malformed
            # fragmented dynamic span (assignment-style
            # --git-dir=/--work-tree= or separate-arg -C/-c/--git-dir/
            # --work-tree) must not silently un-recognize an otherwise-
            # destructive git invocation just because span-detection itself
            # failed to parse it -- force the same conservative in-cwd-
            # critical "." target every other parse failure in this module
            # already falls back to (see `_destructive_targets()`'s own
            # except-Exception fallback), rather than treating "couldn't
            # find the subcommand" as "not destructive."
            return command_name, ["."], False
        if is_destructive:
            # git clean/reset --hard/push --force act on the repository at
            # cwd by default, but -C <dir>/--work-tree=<dir> retargets the
            # whole invocation -- resolve against that directory instead of
            # assuming "." (CRITICAL 1).
            #
            # ROUND 4 (bug 3): dir_override_dynamic is an ACCUMULATOR from
            # `_find_git_subcommand()` -- True if ANY occurrence of
            # -C/--git-dir/--work-tree anywhere in the command had a
            # dynamic value, regardless of what a LATER occurrence's value
            # looked like. Checking this accumulator (rather than
            # re-deriving dynamic-ness from the final `dir_override` value
            # alone, which is always None whenever the accumulator is set)
            # is what keeps an earlier dynamic flag's taint from being
            # silently overwritten by a later static-looking one.
            if dir_override_dynamic:
                return command_name, [], True
            target = dir_override if dir_override else "."
            return command_name, [target], False
        return None, [], False

    if command_name == "dd":
        paths, unresolvable = _dd_target(rest)
        if paths or unresolvable:
            return command_name, paths, unresolvable
        return None, [], False

    if command_name == "find":
        if _is_destructive_find(rest):
            paths, unresolvable = _find_search_paths(rest)
            return command_name, paths, unresolvable
        return None, [], False

    return None, [], False


def _protected_redirect_paths(project_root: "Path | None" = None) -> set:
    """Return the redirect/tee-target protected-path set: the 3 memory .md
    files (under state_root(), project_state_dir(), and every
    workflows/*/), .memory-finalize, and every workflow JSON artifact
    (workflows_dir().glob('*.json')). This is the SAME protected-path
    membership Phase 4's pretooluse_guard.py independently defines for its
    own Bash-write-inspection layer (Task 3.2 step 2) -- kept as an
    independent, duplicated-by-design check here since bash_guard.py and
    pretooluse_guard.py are separate scripts with no import dependency
    between them.

    `project_root`, when given, anchors every protected path to that SPECIFIC
    project identity instead of this process's environment-derived one. A
    confinement-sensitive caller MUST pass the trusted PreToolUse payload `cwd`
    -- otherwise this set names an UNRELATED project's memory files and the
    caller's OWN memory files/workflow JSON are left unprotected
    (live-reproduced)."""
    paths: set = set()
    root_state = None
    # [CHECKPOINT-1 sibling] (live-reproduced CRITICAL): this used to be an
    # all-or-nothing set comprehension inside ONE try -- a single
    # unresolvable member (e.g. a self-referential symlink planted at
    # activeContext.md) aborted the whole comprehension and dropped ALL
    # THREE memory files from the protected set, silently un-protecting
    # patterns.md and progress.md for Bash redirects. Same bug, same fix
    # shape as `_protected_memory_paths()` in craftflow_pretooluse_guard.py
    # (CHECKPOINT-1) -- duplicated independently here since the two guard
    # scripts share no import dependency. Per-file now: one bad member
    # costs only that member.
    try:
        root_state = state_root(project_root)
    except Exception:
        root_state = None
    if root_state is not None:
        for name in PROTECTED_MEMORY_FILES:
            try:
                paths.add((root_state / name).resolve())
            except Exception as exc:
                log_event(
                    "plugin_pretooluse_bash_guard",
                    {
                        "event": "pretool_bash_guard_parse_error",
                        "command_name": "protected_redirect_path_resolve",
                        "error": repr(exc),
                        "reason": "skipped_one_unresolvable_redirect_path_only",
                    },
                )
    try:
        # REM-FIX (Phase 5 review, MEDIUM): compute project_tier independently
        # from project_root, not from root_state -- root_state is set inside a
        # SEPARATE try/except (BC-5), so if state_root(project_root) ever
        # raised there, root_state would still be None here even though a
        # real project_root WAS supplied, silently falling back to
        # project_state_dir()'s env-derived root instead of failing on this
        # block's own identity input.
        project_tier = (
            (project_root / ".craftflow" / "state" / "project")
            if project_root is not None
            else project_state_dir()
        )
    except Exception:
        project_tier = None
    # [CHECKPOINT-1 sibling] fix: same all-or-nothing bug, same per-file cure.
    if project_tier is not None:
        for name in PROTECTED_MEMORY_FILES:
            try:
                paths.add((project_tier / name).resolve())
            except Exception as exc:
                log_event(
                    "plugin_pretooluse_bash_guard",
                    {
                        "event": "pretool_bash_guard_parse_error",
                        "command_name": "protected_redirect_path_resolve",
                        "error": repr(exc),
                        "reason": "skipped_one_unresolvable_redirect_path_only",
                    },
                )
    # REM-FIX (silent-failure-hunter MEDIUM, defense-in-depth; independently
    # duplicated sibling of the identical guard.py fix): same all-or-nothing-
    # loop SHAPE as the workflow-JSON glob fix below, applied here for
    # consistency even though a live bypass could NOT be reproduced at this
    # specific call site: `glob(f"*/{name}")`'s trailing segment is LITERAL
    # (not a wildcard), and a broken symlink at that literal path is
    # silently omitted by glob() itself (existence-checked via stat, which
    # fails closed for a broken symlink) before this loop's own
    # `.resolve()` is ever reached -- unlike the wildcard-trailing-segment
    # `glob("*.json")` case below. Per-file now, for defense-in-depth
    # against a future refactor of this call shape, not because a live
    # bypass was demonstrated here.
    try:
        wf_dir = workflows_dir(project_root)
    except Exception:
        wf_dir = None
    if wf_dir is not None:
        for name in PROTECTED_MEMORY_FILES:
            try:
                candidates = list(wf_dir.glob(f"*/{name}"))
            except Exception:
                candidates = []
            for candidate in candidates:
                try:
                    paths.add(candidate.resolve())
                except Exception as exc:
                    log_event(
                        "plugin_pretooluse_bash_guard",
                        {
                            "event": "pretool_bash_guard_parse_error",
                            "command_name": "protected_redirect_workflow_memory_path_resolve",
                            "error": repr(exc),
                            "reason": "skipped_one_unresolvable_workflow_memory_path_only",
                        },
                    )
    try:
        paths.add(memory_finalize_permit_path(project_root).resolve())
    except Exception:
        pass
    # REM-FIX (silent-failure-hunter, live-reproduced CRITICAL, independently
    # duplicated sibling of the identical bug fixed in
    # craftflow_pretooluse_guard.py's `_protected_bash_write_paths()`): this
    # used to wrap the ENTIRE `for candidate in ... glob("*.json")` loop in
    # ONE try, so a single unresolvable candidate (e.g. a self-referential
    # symlink at any one workflows/*.json file) aborted the whole loop and
    # dropped every OTHER workflow's JSON enumerated at or after it from the
    # protected set at once. Unlike a literal-trailing-segment glob, this
    # wildcard trailing segment DOES yield an unresolvable symlink candidate
    # before `.resolve()` is ever called on it, so this is live-reproducible.
    # Per-file now: one bad member costs only that member.
    try:
        candidates = list(workflows_dir(project_root).glob("*.json"))
    except Exception:
        candidates = []
    for candidate in candidates:
        try:
            paths.add(candidate.resolve())
        except Exception as exc:
            log_event(
                "plugin_pretooluse_bash_guard",
                {
                    "event": "pretool_bash_guard_parse_error",
                    "command_name": "protected_redirect_workflow_json_resolve",
                    "error": repr(exc),
                    "reason": "skipped_one_unresolvable_workflow_json_only",
                },
            )
    return paths


_REDIRECT_PATHS_CACHE: dict = {}
_MAX_REDIRECT_TARGETS = 2000  # redirect targets examined per run; more are denied (fail closed)


def _is_protected_redirect_target(resolved: Path, project_root: "Path | None" = None) -> bool:
    """True only when a redirect/tee target resolves to one of this plan's
    protected paths. Ordinary, benign redirects (`> /dev/null`,
    `2>/dev/null`) are common, legitimate shell idioms already present in
    this plugin's own documented flows and must never be denied just
    because they resolve outside {cwd} u {worktree_path} -- this predicate
    is the gate that keeps the redirect-confinement check (Task 3.2 step 2)
    from ever running against them at all."""
    key = str(project_root)
    if key not in _REDIRECT_PATHS_CACHE:  # once per hook run: the set re-reads every workflow artifact
        _REDIRECT_PATHS_CACHE[key] = _protected_redirect_paths(project_root)
    return resolved in _REDIRECT_PATHS_CACHE[key]


def _redirect_targets_in_tokens(tokens: list) -> list:
    """Same target-extraction logic as hooklib.extract_redirect_targets(),
    but operating directly on an already-split subcommand's own token list
    instead of re-parsing joined token text -- keeps the subcommand's
    tokens available for matches_memory_finalize_permit_shape() shape-
    matching (CRITICAL 1, REM-FIX Phase 3 review+hunt)."""
    targets = []
    for idx, token in enumerate(tokens):
        if token in (">", ">>") and idx + 1 < len(tokens):
            targets.append(tokens[idx + 1])
        elif token == "tee":
            for t in tokens[idx + 1 :]:
                if not t.startswith("-"):
                    targets.append(t)
    return targets


def _has_wildcard_adjacent_critical_child(resolved: Path) -> bool:
    """True if any component of `resolved` is a wildcard-LIKE filler
    (contains `*`, `?`, or `[` -- see `_is_wildcard_like_filler_component()`)
    immediately followed by one of CRITICAL_TOP_LEVEL_CHILDREN as the VERY
    NEXT component -- catches a wildcard used as a MIDDLE path segment (e.g.
    `./*/.git`, `./*/packages`, `*/tools`, `./*/*/packages`, `./**/.git`,
    `./?/.git`, `./[a]/.git`, `./[!x]/packages`, `./*a/tools`,
    `./a*/packages`), not just a trailing/final wildcard or an
    exact/descendant match against a critical path (residual gap found in
    post-BUILD verification of
    wf-build-craftflow-guardrail-harden-20260728-093811-2c402af7, commit
    54f6756).

    pathlib.Path never glob-expands `*`/`?`/`[...]` -- each stays a literal,
    opaque path component all the way through `.resolve()`. That means
    `./*/.git` resolves to a literal `<cwd>/*/.git`: neither equal to nor a
    descendant of `<cwd>/.git`, so it was previously invisible to both the
    exact-match and descendant-of checks below. This generalizes to ANY
    depth (a filler-then-critical-child ADJACENT pair anywhere in the
    resolved path's components, not only the first segment after cwd), to
    consecutive/non-adjacent filler segments (the pair check only needs the
    LAST filler immediately before the critical name to fire), and to a
    globstar component (self-caught during the original fix's own
    adversarial verification pass: a single `*` check alone missed
    `./**/.git`).

    The component immediately AFTER the filler is matched via
    `_component_matches_critical_child()` rather than exact
    `in CRITICAL_TOP_LEVEL_CHILDREN` membership (REM-FIX round 2, Critical
    Issue 2), so a partial-glob critical name attached directly after a
    wildcard middle segment (`./*/pack*ages`) -- the exact middle-segment
    bug class this whole fix targets, defeated by attaching characters to
    the critical name -- is also caught, not just an exact literal name.

    The FILLER side of the pair is matched via
    `_is_wildcard_like_filler_component()` rather than the narrower,
    stars-only `_BARE_WILDCARD_COMPONENT_RE` (REM-FIX round 3: the round-2
    fnmatch unification only reached the critical-name side of this pair,
    leaving `?`/`[a]`/`[!x]`/partial-star fillers invisible as FILLERS even
    though the identical shapes were already correctly recognized as
    critical-NAME components elsewhere in this module)."""
    parts = resolved.parts
    for idx in range(len(parts) - 1):
        if _is_wildcard_like_filler_component(parts[idx]) and _component_matches_critical_child(parts[idx + 1]):
            return True
    return False


def _is_in_cwd_critical(resolved: Path, cwd: Path) -> bool:
    """True if a within-cwd destructive target is cwd itself, a literal
    `*`/globstar `**`/`.` as `resolved`'s OWN final component (checked via
    the resolved name, since resolving away the literal token is exactly
    what makes these dangerous), a TOP-LEVEL child of cwd that matches
    (exactly, or via a partial-wildcard glob) one of
    CRITICAL_TOP_LEVEL_CHILDREN, a DESCENDANT of one of them (HIGH 5 --
    `rm -rf packages/agent-cli` is a real, previously-invisible bypass of
    the exact-equality-only check), or a wildcard component immediately
    followed by a critical-matching name anywhere in the path (residual
    gap, post-BUILD verification -- see
    `_has_wildcard_adjacent_critical_child`).

    REM-FIX round 2 (2 CRITICAL sibling bypasses found by code-reviewer):

    1. The trailing bare-wildcard check below now uses
       `_BARE_WILDCARD_COMPONENT_RE` (recognizes `*` AND globstar `**`)
       instead of a hardcoded `resolved.name == "*"` literal -- that
       hardcoded literal was the ONE place in this module `_BARE_WILDCARD_
       COMPONENT_RE` was NOT wired into, despite being semantically
       identical to the check it replaces here, so `rm -rf **`/
       `rm -rf ./**` (the identical blast radius as `rm -rf *` under
       `shopt -s globstar`) were live-confirmed ALLOWED before this fix.
    2. The exact top-level-child-of-cwd check (previously
       `resolved in {cwd / child for child in CRITICAL_TOP_LEVEL_CHILDREN}`
       plus a separate `any(... in resolved.parents ...)` descendant check,
       both exact-string-only) is now ONE unified check via
       `_component_matches_critical_child()` on `resolved`'s own top-level
       component relative to cwd -- generalizing BOTH the exact-identity
       case and the arbitrary-depth descendant case to also recognize a
       partial-wildcard component like `pack*ages` (a real, valid bash glob
       expanding to `packages`), which was previously neither a bare
       wildcard nor an exact match and evaded detection entirely."""
    if resolved == cwd:
        return True
    if resolved.name == "." or _BARE_WILDCARD_COMPONENT_RE.match(resolved.name):
        return True
    if cwd in resolved.parents:
        top_level_component = resolved.relative_to(cwd).parts[0]
        if _component_matches_critical_child(top_level_component):
            return True
    return _has_wildcard_adjacent_critical_child(resolved)


# --------------------------------------------------------------------------------------------------------------------
# Policy guards (ADR-0073, router context cut r2 P5): `plan_commit` (BC-3) and the worktree-merge clean tree (BC-5).
# Claude Code only (DD-12). Scoped to craftflow-managed projects, including their linked worktrees (A6). Always fail open on
# an I/O or parse error: that is today's behavior, never a new deny.
# --------------------------------------------------------------------------------------------------------------------

_WF_JSON_RE = re.compile(r"(^|/)\.craftflow/state/workflows/[^/]+\.json$")
_PLAN_DIR = "docs/plans"
_WF_DIR = ".craftflow/state/workflows"
_GLOB_CHARS = "*?["
_PROBE_TIMEOUT_SECONDS = 2
_PROBE_BUDGET_SECONDS = 5  # shared by every probe of one hook run, so chained commands cannot outlive the 10 s hook timeout
_PROBE_DEADLINE = [None]
_PROBE_STATE = {"reason": "error"}
_MAX_UNWRAP_DEPTH = 3
_COMMIT_VALUE_SHORT_CHARS = "mFCct"
_MERGE_VALUE_FLAGS = {"-m", "-F", "-s", "-X", "--into-name", "--strategy", "--strategy-option", "--message", "--file"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
_WRAPPER_VALUE_OPTS = {
    "command": set(), "builtin": set(), "exec": {"-a"}, "nohup": set(), "time": {"-f", "-o", "--format", "--output"},
    "nice": {"-n", "--adjustment"}, "ionice": {"-c", "-n", "-p"}, "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-R", "-T", "-c"}, "doas": {"-u", "-C"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"}, "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "setsid": set(), "xargs": {"-I", "-n", "-P", "-L", "-s", "-d", "-E", "-a", "-l"},
}
_CHDIR_OPTS = {"env": ("-C", "--chdir"), "sudo": ("-D",)}
_GROUP_TOKENS = ("(", "{", "!", "then", "do", "else", "if", "elif", "while", "until")
_WATCHED_SUBCOMMANDS = ("add", "stage", "commit", "merge", "pull", "update-index")


def resolve_main_root(start) -> tuple:
    """BC-3 steps 2-6, file reads only (no subprocess). Returns (top, main_root, managed). `top` is the working-tree top D
    (first directory at or above `start` holding a `.git` entry); `main_root` is the main checkout, found through a linked
    worktree's `.git` file -> `gitdir` -> `commondir`. managed iff `.craftflow/state/` exists in main_root or on the walk from
    `start` to `top`. Any I/O or parse error, a garbage `.git` file, or an unusual layout gives (None, None, False)."""
    try:
        origin = Path(os.path.realpath(str(start)))
        top = next((cand for cand in (origin, *origin.parents) if os.path.lexists(cand / ".git")), None)
        if top is None:
            return None, None, False
        git_entry = top / ".git"
        if git_entry.is_dir():
            main_root = top
        else:
            first = git_entry.read_text(encoding="utf-8").splitlines()[0]
            if not first.startswith("gitdir:"):
                return None, None, False
            gitdir = Path(first[len("gitdir:"):].strip())
            if not gitdir.is_absolute():
                gitdir = top / gitdir
            commondir = gitdir / "commondir"
            if commondir.is_file():
                common = (gitdir / commondir.read_text(encoding="utf-8").strip()).resolve()
            else:
                common = gitdir.resolve()
            if common.name != ".git":
                return None, None, False
            main_root = common.parent
        walk = [origin, *origin.parents]
        walk = walk[: walk.index(top) + 1]
        managed = any((cand / ".craftflow" / "state").is_dir() for cand in (main_root, *walk))
        return top, main_root, managed
    except (OSError, ValueError, IndexError, RuntimeError):  # RuntimeError: symlink loop on Python < 3.13
        return None, None, False


def _pathspec_rel(token: str, cwd: str, top: str):
    """(top-relative posix path, is_glob) for one git pathspec token, or None when it is outside the tree or an exclude.
    Parses the `:(magic,list)` form (top, exclude, literal; icase is moot because comparison is always case-folded) and the
    short `:/` `:!` `:^` forms. is_glob is judged on the NORMALIZED path, so a glob that collapses (`*/..`) is not a glob."""
    base = cwd
    literal = False
    if token.startswith(":("):
        close = token.find(")")
        if close < 0:
            return None
        magic = [part.strip() for part in token[2:close].split(",")]
        token = token[close + 1:]
        if "exclude" in magic:
            return None
        if "top" in magic:
            base = top
        literal = "literal" in magic
    elif token.startswith(":") and len(token) > 1:
        end = 1
        while end < len(token) and token[end] in "/!^":
            end += 1
        short = token[1:end]
        if "!" in short or "^" in short:
            return None
        if "/" in short:
            base = top
        token = token[end:]
        if end > 1 and token.startswith(":"):
            token = token[1:]
    joined = os.path.normpath(os.path.join(base, token))
    rel = os.path.relpath(joined, top).replace(os.sep, "/")
    if rel == ".." or rel.startswith("../"):
        return None
    return rel, (not literal) and any(ch in rel for ch in _GLOB_CHARS)


def _rel_protected(rel: str, is_glob: bool, force: bool, extra) -> bool:
    """True when a top-relative pathspec names (or, with force, would reach) a protected plan artifact. Comparison is
    case-folded always (a case-insensitive filesystem reaches `DOCS/Plans`; the false positive on a case-sensitive one is
    a path nobody has)."""
    low = rel.casefold()
    extra_cf = {item.casefold() for item in extra}
    roots = [_PLAN_DIR, _WF_DIR, *sorted(extra_cf)]
    cuts = [low.index(ch) for ch in _GLOB_CHARS if ch in low]
    if is_glob and cuts:
        prefix = low[: min(cuts)]
        if prefix.startswith(_PLAN_DIR + "/") or prefix.startswith(_WF_DIR + "/"):
            return True
        return force and any((root + "/").startswith(prefix) for root in roots)
    if low in extra_cf or _WF_JSON_RE.search(low):
        return True
    if low == _PLAN_DIR or low.startswith(_PLAN_DIR + "/"):
        return posixpath.basename(low) != ".gitkeep"
    return force and (low == "." or any(root.startswith(low + "/") for root in roots))


def plan_pathspec_violations(subcommand: str, args: list, cwd: str, top: str, extra=frozenset()) -> tuple:
    """Pure. (violations, dynamic, has_pathspecs, all_flag, dry_run) for `git add|stage|commit` args: the top-relative
    protected paths the explicit pathspecs name (`.gitkeep` exempt), whether any pathspec was dynamic (`$VAR`, `$(...)`:
    allowed here, the staged probe catches it at commit), whether any pathspec was given (a `--pathspec-from-file` counts),
    whether `-a|--all|-A` was, and whether the run is a dry run. `add -f|--force` also denies an ancestor pathspec (`.`,
    `docs`, `:/`), `-A -f` and a forced `--pathspec-from-file` (the list is not read).

    Options are parsed, never matched as raw tokens: value-taking options consume their value (`commit -m --dry-run` is a
    message), long options may be git's unambiguous prefixes (`--fo`), and `--no-dry-run` / `--no-force` / `--no-all` win
    when they come last. `commit --short|--porcelain|--long|--null|-z` print status and imply `--dry-run` in git, even
    after `--no-dry-run`, so they count as a dry run."""
    commit = subcommand == "commit"
    known, valued = (_COMMIT_LONG, _COMMIT_VALUE) if commit else (_ADD_LONG, _ADD_VALUE)
    pathspecs, force, all_flag, from_file, dry, implied, after = [], False, False, False, False, False, False
    idx = 0
    while idx < len(args):
        tok = args[idx]
        idx += 1
        if after:
            pathspecs.append(tok)
        elif tok == "--":
            after = True
        elif tok.startswith("--"):
            raw, eq, _value = tok.partition("=")
            name = _canon_long(raw, known)
            if name == "--force":
                force = True
            elif name == "--no-force":
                force = False
            elif name in ("--all", "--no-ignore-removal"):
                all_flag = True
            elif name in ("--no-all", "--ignore-removal"):
                all_flag = False
            elif name == "--dry-run":
                dry = True
            elif name == "--no-dry-run":
                dry = False
            elif commit and name in ("--short", "--porcelain", "--long", "--null"):
                implied = True
            elif name == "--pathspec-from-file":
                from_file = True
            elif name == "--no-pathspec-from-file":
                from_file = False
            if name in valued and not eq:
                idx += 1
        elif tok.startswith("-") and len(tok) > 1:
            cluster = tok[1:]
            for pos, ch in enumerate(cluster):
                if commit:
                    if ch == "a":
                        all_flag = True
                    elif ch in "uS":
                        break
                    elif ch == "z":
                        implied = True
                    elif ch in _COMMIT_VALUE_SHORT_CHARS:
                        idx += 0 if cluster[pos + 1:] else 1
                        break
                elif ch == "f":
                    force = True
                elif ch == "A":
                    all_flag = True
                elif ch == "n":
                    dry = True
                elif ch == "U":
                    idx += 0 if cluster[pos + 1:] else 1
                    break
        else:
            pathspecs.append(tok)
    violations = []
    dynamic = False
    for spec in pathspecs:
        if looks_dynamic(spec):
            dynamic = True
            continue
        parsed = _pathspec_rel(spec, cwd, top)
        if parsed is not None and _rel_protected(parsed[0], parsed[1], force and not commit, extra):
            violations.append(parsed[0])
    if force and (all_flag or from_file) and not commit:
        violations.append("." if all_flag else "<pathspec-from-file>")
    return violations, dynamic, bool(pathspecs) or from_file, all_flag, dry or implied


def update_index_violations(args: list, cwd: str, top: str, extra=frozenset()) -> tuple:
    """Pure. (violations, dynamic) for `git update-index`: only `--add` / `--cacheinfo` can put a new path into the index, so
    only those are treated like a forced `git add` of the literal paths they name (`--cacheinfo mode,sha,path` and the
    three-argument form). `--index-info` reads stdin and is an accepted gap."""
    paths, adds, idx = [], False, 0
    while idx < len(args):
        tok = args[idx]
        idx += 1
        if tok == "--":
            paths.extend(args[idx:])
            break
        if tok == "--add":
            adds = True
        elif tok == "--cacheinfo":
            adds = True
            if idx < len(args) and "," in args[idx]:
                paths.append(args[idx].split(",", 2)[-1])
                idx += 1
            elif idx + 2 < len(args):
                paths.append(args[idx + 2])
                idx += 3
        elif not tok.startswith("-"):
            paths.append(tok)
    if not adds:
        return [], False
    violations, dynamic = [], False
    for spec in paths:
        if looks_dynamic(spec):
            dynamic = True
            continue
        parsed = _pathspec_rel(spec, cwd, top)
        if parsed is not None and _rel_protected(parsed[0], False, False, extra):
            violations.append(parsed[0])
    return violations, dynamic


def _merge_ref_name(token: str) -> str:
    """A merge/pull ref token reduced to a branch name: `+src:dst` -> src, `refs/heads/b` and `heads/b` -> b, and the revision
    suffixes `~N`, `^`, `^N`, `^{...}` (peels) and `@{...}` stripped from the end. Tokens over _MAX_REF_TOKEN_CHARS are not
    branch names: they return "" before any scanning, so a 30 KB `^^^^` token costs nothing."""
    if len(token) > _MAX_REF_TOKEN_CHARS:
        return ""
    name = token.lstrip("+").split(":", 1)[0]
    while True:
        if name.endswith("}"):
            for opener in ("^{", "@{"):
                pos = name.rfind(opener)
                if pos > 0 and "}" not in name[pos + 2:-1]:
                    name = name[:pos]
                    break
            else:
                break
            continue
        stripped = name.rstrip("0123456789")
        if stripped and stripped[-1] in "^~":
            name = stripped[:-1]
            continue
        break
    for prefix in ("refs/heads/", "heads/"):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def is_wf_branch_merge(args: list, wf_branches, pull: bool = False) -> str:
    """Pure. The workflow branch a `git merge` (or `git pull .`) names (any flags and value options, any revision suffix), or ""."""
    positional, skip = [], False
    for tok in args:
        if skip:
            skip = False
        elif len(tok) > _MAX_REF_TOKEN_CHARS:
            positional.append("")
        elif _is_merge_value_flag(tok, pull):
            skip = True
        elif not tok.startswith("-"):
            positional.append(tok)
    if pull:
        if not positional or positional[0] != ".":
            return ""
        positional = positional[1:]
    for tok in positional:
        name = _merge_ref_name(tok)
        if name in wf_branches:
            return name
    return ""


def _git_lines(top: str, *args, reserve: float = 0.0, counted: bool = True):
    """Output lines of a bounded git probe, or None when it errored, timed out, git is missing, or the shared per-run probe
    budget (minus `reserve`) or the per-run probe count is spent (`_PROBE_STATE["reason"]` then says `budget` instead of
    `error`). `counted=False` (the merge status probe, which has its own deadline) skips the count."""
    limit = _PROBE_TIMEOUT_SECONDS
    if counted:
        _PASS_STATE["probes"] += 1
        if _PASS_STATE["probes"] > _MAX_PROBES:
            _PROBE_STATE["reason"] = "budget"
            return None
    if _PROBE_DEADLINE[0] is not None:
        limit = min(limit, _PROBE_DEADLINE[0] - time.monotonic() - reserve)
        if limit <= 0:
            _PROBE_STATE["reason"] = "budget"
            return None
    _PROBE_STATE["reason"] = "error"
    try:
        result = subprocess.run(["git", "-C", top, *args], capture_output=True, timeout=limit)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return [part.decode("utf-8", "surrogateescape") for part in result.stdout.split(b"\0") if part]


def _skip_options(rest: list, value_opts) -> tuple:
    """(rest after leading options, [(option, value)] for the value-taking ones seen). `--` ends options."""
    seen = []
    while rest:
        tok = rest[0]
        if tok == "--":
            return rest[1:], seen
        if not tok.startswith("-") or len(tok) == 1:
            break
        if tok in value_opts and len(rest) > 1:
            seen.append((tok, rest[1]))
            rest = rest[2:]
        else:
            rest = rest[1:]
    return rest, seen


def _resolve_unit(tokens: list) -> tuple:
    """Strip group tokens (`( { ! then do else if elif while until`), env assignments and transparent wrappers (`command env
    time nice exec sudo timeout stdbuf setsid xargs ...`) from one subcommand. `tokens` are MASKED (see `_split_units`); the
    result is unmasked. Returns (name, rest, env, chdir, notes). For a shell (`bash -c STR`), `eval` or `env -S STR`, name is
    `__shell__` and rest is [script]. notes may hold `xargs` and `gave-up:<reason>`. Every strip is index-based, so a thousand
    leading `(` cost one slice."""
    env: dict = {}
    notes: list = []
    chdir = None
    tokens = list(tokens)
    for _ in range(8):
        start, end = 0, len(tokens)
        while start < end and tokens[start] in _GROUP_TOKENS:
            start += 1
        while end > start and tokens[end - 1] in (")", "}"):
            end -= 1
        tokens = tokens[start:end]
        idx = 0
        while idx < len(tokens) and is_env_assignment(tokens[idx]):
            key, _sep, value = tokens[idx].partition("=")
            env[_um(key)] = _um(value)
            idx += 1
        tokens = tokens[idx:]
        if not tokens:
            return None, [], env, chdir, notes
        name, rest = _um(os.path.basename(tokens[0])), tokens[1:]
        if name in _WRAPPER_VALUE_OPTS:
            tokens, seen = _skip_options(rest, _WRAPPER_VALUE_OPTS[name])
            tokens = tokens[_WRAPPER_POSITIONAL.get(name, 0):]
            if name == "xargs":
                notes.append("xargs")
            for opt, value in seen:
                if opt in _CHDIR_OPTS.get(name, ()):
                    chdir = _um(value)
                if name == "env" and opt in ("-S", "--split-string"):
                    return "__shell__", [_um(" ".join([value] + tokens))], env, chdir, notes
            continue
        if name in _SHELLS:
            for pos, tok in enumerate(rest):
                if tok.startswith("-") and not tok.startswith("--") and "c" in tok[1:] and pos + 1 < len(rest):
                    return "__shell__", [_um(rest[pos + 1])], env, chdir, notes
            return name, [_um(t) for t in rest], env, chdir, notes
        if name == "eval":
            return "__shell__", [_um(" ".join(rest))], env, chdir, notes
        return name, [_um(t) for t in rest], env, chdir, notes
    notes.append("gave-up:wrapper iteration cap")
    return None, [], env, chdir, notes


def _git_invocations(command: str, cwd: str, depth: int = 0, dynamic_in: bool = False, shell_env_in=None) -> list:
    """[{sub, later, eff, dyn, git_dir, work_tree, reason}] for every `git` subcommand. Follows `cd` / `pushd <static dir>`
    with shell scoping (a `cd` inside `( ... )`, a pipeline or a background segment does not persist; a `cd` in an `if` /
    `while` head does), exported static `GIT_DIR` / `GIT_WORK_TREE`, transparent wrappers, subshell groups, `sh|bash|zsh -c` /
    `eval` / `env -S` strings (depth-limited) and `find -exec`. Anything it cannot follow yields a `?dynamic` marker (logged,
    fail open). It is bounded: past the unit cap, the cwd length cap or the probe deadline it stops, marks the pass
    exhausted (`_PASS_STATE`), and the top-level call appends a `?skipped` marker."""
    found: list = []
    here = cwd
    dynamic_cwd = dynamic_in
    shell_env = dict(shell_env_in or {})
    stack: list = []
    for tokens, before, after in _split_units(command):
        _PASS_STATE["units"] += 1
        if _PASS_STATE["units"] > _MAX_UNITS:
            _PASS_STATE["exhausted"] = _PASS_STATE["exhausted"] or "units"
            break
        if _over_deadline():
            _PASS_STATE["exhausted"] = _PASS_STATE["exhausted"] or "time"
            break
        opens = 0
        while opens < len(tokens) and tokens[opens] == "(":
            opens += 1
        closes = 0
        while closes < len(tokens) - opens and tokens[len(tokens) - 1 - closes] == ")":
            closes += 1
        stack.extend([(here, dynamic_cwd, dict(shell_env))] * opens)
        isolated = before == "|" or after in ("|", "&")
        name, rest, env, chdir, notes = _resolve_unit(tokens)
        for note in notes:
            if note.startswith("gave-up:"):
                found.append(_marker(note[len("gave-up:"):], here))
        unit_dir, unit_dyn = here, dynamic_cwd
        if chdir is not None:
            if looks_dynamic(chdir):
                unit_dyn = True
            else:
                unit_dir = os.path.normpath(os.path.join(here, chdir))
        if name is None:
            if ("GIT_DIR" in env or "GIT_WORK_TREE" in env) and not isolated:
                dynamic_cwd = True
                found.append(_marker("GIT_DIR/GIT_WORK_TREE assignment statement", here))
        elif name in ("export", "declare", "typeset") and _exported_git_vars(name, rest):
            if not isolated:
                for key, value in _exported_git_vars(name, rest):
                    if value is None or looks_dynamic(value):
                        dynamic_cwd = True
                        found.append(_marker("dynamic exported GIT_DIR/GIT_WORK_TREE", here))
                    else:
                        shell_env[key] = value
        elif name == "unset" or (name == "export" and any(tok.startswith("-") and "n" in tok[1:] for tok in rest)):
            if not isolated:
                for tok in rest:
                    shell_env.pop(tok.partition("=")[0], None)
        elif name in ("cd", "pushd", "popd"):
            targets = [tok for tok in rest if tok == "-" or not tok.startswith("-")]
            if isolated:
                pass
            elif name == "popd" or not targets or looks_dynamic(targets[0]) or targets[0] == "-":
                dynamic_cwd = True
            else:
                here = os.path.normpath(os.path.join(here, targets[0]))
                if len(here) > _MAX_CWD_CHARS:
                    _PASS_STATE["exhausted"] = _PASS_STATE["exhausted"] or "path"
                    break
        else:
            merged_env = dict(shell_env)
            merged_env.update(env)
            _dispatch_unit(found, name, rest, merged_env, notes, unit_dir, unit_dyn, depth)
        for _ in range(closes):
            if stack:
                here, dynamic_cwd, shell_env = stack.pop()
    if depth == 0 and _PASS_STATE["exhausted"]:
        found.append(_marker(_PASS_STATE["exhausted"], here, sub="?skipped"))
    return found




def _live_artifact_paths(data: dict, main_root) -> set:
    """Top-relative `plan_file` / `design_file` of the live workflow artifact (anchored to main_root, never bare). Cached per run."""
    key = ("artifact", str(main_root))
    if key in _RUN_CACHE:
        return _RUN_CACHE[key]
    try:
        payload = latest_live_workflow_payload(data.get("session_id"), project_root=main_root)
    except Exception as exc:  # unreadable artifacts must not break the guard; log and treat as none
        log_event("plugin_pretooluse_bash_guard", {"event": "pretool_guard_parse_error", "command_name": "plan_commit_artifact_lookup", "error": repr(exc)})
        payload = {}
    paths = set()
    for field in ("plan_file", "design_file"):
        value = payload.get(field)
        if isinstance(value, str) and value:
            rel = os.path.relpath(value, str(main_root)) if os.path.isabs(value) else os.path.normpath(value)
            if not (rel == ".." or rel.startswith("../")):
                paths.add(rel.replace(os.sep, "/"))
    _RUN_CACHE[key] = paths
    return paths


def _wf_branches(main_root) -> set:
    """`worktree_branch` of every workflow artifact under main_root. The scan runs once per hook run."""
    key = ("branches", str(main_root))
    if key in _RUN_CACHE:
        return _RUN_CACHE[key]
    branches = set()
    for artifact in sorted((Path(main_root) / ".craftflow" / "state" / "workflows").glob("*.json")):
        try:
            branch = json.loads(artifact.read_text(encoding="utf-8")).get("worktree_branch")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(branch, str) and branch:
            branches.add(branch)
    _RUN_CACHE[key] = branches
    return branches




_POLICY_MAX_COMMAND_CHARS = 16384


_LOG_COMMAND_CHARS = 300


_ADD_BOOL = ("dry-run", "verbose", "force", "interactive", "patch", "edit", "update", "renormalize", "intent-to-add", "all", "refresh",
             "ignore-errors", "ignore-missing", "sparse", "pathspec-file-nul", "warn-embedded-repo", "auto-advance")
# Every git option is negatable (`--[no-]x`); the lists below are checked against the installed git by test_policy_guards.py.
_ADD_BASE = tuple(["--" + n for n in _ADD_BOOL] + ["--ignore-removal", "--chmod", "--pathspec-from-file", "--unified", "--inter-hunk-context"])
_ADD_LONG = _ADD_BASE + tuple("--no-" + n[2:] for n in _ADD_BASE)


_ADD_VALUE = {"--chmod", "--pathspec-from-file", "--unified", "--inter-hunk-context"}


_COMMIT_BOOL = ("all", "patch", "reset-author", "short", "branch", "porcelain", "long", "null", "signoff", "verify", "allow-empty",
                "allow-empty-message", "edit", "amend", "post-rewrite", "include", "interactive", "only", "verbose", "quiet", "dry-run",
                "status", "ahead-behind", "pathspec-file-nul")


_COMMIT_BASE = tuple(["--" + n for n in _COMMIT_BOOL]
                     + ["--reuse-message", "--reedit-message", "--fixup", "--squash", "--file", "--author", "--date", "--message",
                        "--template", "--trailer", "--cleanup", "--pathspec-from-file", "--unified", "--inter-hunk-context",
                        "--gpg-sign", "--untracked-files"])
_COMMIT_LONG = _COMMIT_BASE + tuple("--no-" + n[2:] for n in _COMMIT_BASE)


_COMMIT_VALUE = {"--reuse-message", "--reedit-message", "--fixup", "--squash", "--file", "--author", "--date", "--message", "--template",
                 "--trailer", "--cleanup", "--pathspec-from-file", "--unified", "--inter-hunk-context"}


_PULL_VALUE_FLAGS = {"-j", "-o", "-S"}


_MERGE_PULL_VALUE_LONG = ("--strategy", "--strategy-option", "--message", "--file", "--into-name", "--jobs", "--depth", "--deepen",
                          "--shallow-since", "--shallow-exclude", "--server-option", "--upload-pack", "--negotiation-tip", "--refmap",
                          "--cleanup")


_WRAPPER_POSITIONAL = {"timeout": 1}


def _canon_long(name: str, known) -> str:
    """The canonical long option `name` stands for, accepting git's unambiguous prefixes (`--fo` is `--force`); "" when it is
    unknown or ambiguous (git then rejects the command, so nothing is added)."""
    if name in known:
        return name
    hits = [item for item in known if item.startswith(name)]
    return hits[0] if len(hits) == 1 else ""


def _is_merge_value_flag(tok: str, pull: bool) -> bool:
    if tok in _MERGE_VALUE_FLAGS or (pull and tok in _PULL_VALUE_FLAGS):
        return True
    if tok.startswith("--") and "=" not in tok and len(tok) > 3:
        return len([item for item in _MERGE_PULL_VALUE_LONG if item.startswith(tok)]) == 1
    return False


def _over_deadline() -> bool:
    return _PROBE_DEADLINE[0] is not None and time.monotonic() >= _PROBE_DEADLINE[0]


_PUNCT_CHARS = frozenset("();<>|&\n")
_PUNCT_OPS = ("<<<", "&>>", "&&", "||", "|&", ";;", "<<", ">>", ">&", "<&", "&>", ">|")


def _explode_punct(token: str) -> list:
    """shlex glues a run of punctuation into one token (`);` `)&&` `|&`), which would hide the `;` or `&&` that ends a
    subshell. Split such a run into its known operators, then single characters; `|&` counts as a pipe."""
    if len(token) < 2 or any(ch not in _PUNCT_CHARS for ch in token):
        return [token]
    out, pos = [], 0
    while pos < len(token):
        for op in _PUNCT_OPS:
            if token.startswith(op, pos):
                out.append("|" if op == "|&" else op)
                pos += len(op)
                break
        else:
            out.append(token[pos])
            pos += 1
    return out


def _split_units(command: str) -> list:
    """[(tokens, operator_before, operator_after)] like `split_subcommands`, but keeping the control operators so a `cd`
    inside a pipeline or background segment (a subshell) can be told apart from one that persists. Tokens come back MASKED
    (see `_scan_shell`); only `_resolve_unit` unmasks them. Stops at the probe deadline and marks the pass exhausted. When the
    lexing pre-pass reports a problem, an unbalanced quote, or no units at all, the pass is marked exhausted (`heredoc`, `time`,
    `unparseable`) and the caller fails closed on the RAW text if it names a git write."""
    lex, problem = _scan_shell(command)
    if problem:
        _PASS_STATE["exhausted"] = _PASS_STATE["exhausted"] or problem
    try:
        lexer = shlex.shlex(lex, posix=True, punctuation_chars="();<>|&\n")
        lexer.whitespace_split = True
        lexer.whitespace = lexer.whitespace.replace("\n", "")
        lexer.commenters = ""  # comments were already removed by _scan_shell; shlex must not drop a mid-word `#`
        tokens = list(lexer)
    except ValueError:
        if _git_write_words(command):
            _PASS_STATE["exhausted"] = _PASS_STATE["exhausted"] or "unparseable"
        return []
    units, current, before = [], [], None
    for token in [piece for raw in tokens for piece in _explode_punct(raw)]:
        if _over_deadline():
            _PASS_STATE["exhausted"] = _PASS_STATE["exhausted"] or "time"
            return units
        if token in CONTROL_OPERATORS:
            if current:
                units.append((current, before, token))
            current, before = [], token
        else:
            current.append(token)
    if current:
        units.append((current, before, None))
    if not units and _git_write_words(command):
        _PASS_STATE["exhausted"] = _PASS_STATE["exhausted"] or "unparseable"
    return units


def _marker(reason: str, eff: str, sub: str = "?dynamic") -> dict:
    return {"sub": sub, "later": [], "eff": eff, "dyn": True, "git_dir": None, "work_tree": None, "reason": reason}


def _dispatch_unit(found: list, name: str, rest: list, env: dict, notes: list, unit_dir: str, unit_dyn: bool, depth: int) -> None:
    """Append the git invocations (and logged-dynamic markers) one resolved command unit stands for."""
    if name == "__shell__":
        script = rest[0]
        if looks_dynamic(script):
            if "git" in script:
                found.append(_marker("dynamic shell string", unit_dir))
        elif depth < _MAX_UNWRAP_DEPTH:
            found.extend(_git_invocations(script, unit_dir, depth + 1, unit_dyn, env))
        elif "git" in script:
            found.append(_marker("unwrap depth exceeded", unit_dir))
    elif name == "git":
        sub, later, _override, malformed, dyn_dir = _find_git_subcommand(rest)
        if sub is None or malformed:
            return
        prefix = rest[: len(rest) - len(later) - 1]
        eff, git_dir, work_tree = unit_dir, env.get("GIT_DIR"), env.get("GIT_WORK_TREE")
        pos = 0
        while pos < len(prefix):
            tok = prefix[pos]
            if tok == "-C" and pos + 1 < len(prefix):
                eff = os.path.normpath(os.path.join(eff, prefix[pos + 1]))
                pos += 2
            elif tok == "-c":
                pos += 2
            elif tok in ("--git-dir", "--work-tree") and pos + 1 < len(prefix):
                if tok == "--git-dir":
                    git_dir = prefix[pos + 1]
                else:
                    work_tree = prefix[pos + 1]
                pos += 2
            elif tok.startswith("--git-dir="):
                git_dir, pos = tok.split("=", 1)[1], pos + 1
            elif tok.startswith("--work-tree="):
                work_tree, pos = tok.split("=", 1)[1], pos + 1
            else:
                pos += 1
        dyn = dyn_dir or unit_dyn or any(looks_dynamic(v) for v in (git_dir, work_tree) if v)
        found.append({"sub": sub, "later": later, "eff": eff, "dyn": dyn, "git_dir": git_dir, "work_tree": work_tree, "reason": ""})
        if "xargs" in notes and sub in _WATCHED_SUBCOMMANDS:
            found.append(_marker("xargs supplies pathspecs on stdin", unit_dir))
    elif name == "find":
        for pos, tok in enumerate(rest):
            if tok in ("-exec", "-execdir", "-ok", "-okdir"):
                sub_tokens = []
                for item in rest[pos + 1:]:
                    if item in (";", "+"):
                        break
                    sub_tokens.append(item)
                n2, r2, e2, _c2, notes2 = _resolve_unit(sub_tokens)
                if n2 is not None:
                    _dispatch_unit(found, n2, r2, e2, notes2, unit_dir, unit_dyn or tok.endswith("dir"), depth)
                    if n2 == "git" and any(t in _WATCHED_SUBCOMMANDS for t in r2):
                        found.append(_marker("find supplies pathspecs", unit_dir))
    elif looks_dynamic(name) and any(tok in _WATCHED_SUBCOMMANDS for tok in rest):
        found.append(_marker("dynamic command name", unit_dir))


def _repo_starts(inv: dict) -> list:
    """Directories whose repository the command may touch. The git dir owns the index, so a `--git-dir` / `GIT_DIR` repo comes
    first (a `.git` basename -> its parent; a linked-worktree admin dir -> the main checkout through `commondir`), then the
    `--work-tree` one. Callers check every candidate. Without either, the effective directory."""
    eff, starts = inv["eff"], []
    if inv["git_dir"]:
        git_dir = os.path.normpath(os.path.join(eff, inv["git_dir"]))
        if os.path.basename(git_dir) == ".git":
            starts.append(os.path.dirname(git_dir))
        else:
            try:
                common = (Path(git_dir) / (Path(git_dir) / "commondir").read_text(encoding="utf-8").strip()).resolve()
                if common.name == ".git":
                    starts.append(str(common.parent))
            except (OSError, ValueError, RuntimeError):
                pass
    if inv["work_tree"]:
        starts.append(os.path.normpath(os.path.join(eff, inv["work_tree"])))
    return starts or [eff]


def _plan_commit_one(inv, resolved, command, data) -> bool:
    """True when a plan_commit deny was emitted for this git invocation against one candidate repository."""
    sub, later, eff = inv["sub"], inv["later"], inv["eff"]
    top, main_root, _managed = resolved
    extra = _live_artifact_paths(data, main_root)
    top_s, eff_real = str(top), os.path.realpath(eff)
    base = eff_real if (eff_real == top_s or eff_real.startswith(top_s + os.sep)) else top_s
    dry = False
    if sub == "update-index":
        violations, dynamic = update_index_violations(later, base, top_s, extra)
        explicit = all_flag = False
    else:
        violations, dynamic, explicit, all_flag, dry = plan_pathspec_violations(sub, later, base, top_s, extra)
    if dry:
        return False
    if dynamic:
        log_event("plan_commit_dynamic_allowed", {"command": command[:_LOG_COMMAND_CHARS], "reason": "dynamic pathspec"})
    probe_paths = []
    budget_spent = False
    if not violations and sub == "commit":
        for args in ([("--cached",)] + ([()] if (all_flag or explicit) else [])):
            listed = _git_lines(top_s, "diff", "--name-only", "-z", "--no-renames", *args)
            if listed is None:
                log_event("plan_commit_probe_error", {"command": command[:_LOG_COMMAND_CHARS], "probe": " ".join(args) or "worktree",
                                                      "reason": _PROBE_STATE["reason"]})
                budget_spent = budget_spent or _PROBE_STATE["reason"] == "budget"
                continue
            probe_paths.extend(rel for rel in listed if _rel_protected(rel, False, False, extra))
    hits = violations + probe_paths
    if not hits:
        # A commit probe that could not run because the time/count budget was spent cannot be verified: fail closed. An ordinary
        # probe error (git missing, not a repo, exit 128) keeps failing open with its log line.
        return _unverifiable_deny(command, "probe", True) if budget_spent else False
    policy, status = _policy_cached()
    value = policy_value(policy, "plan_commit")
    if value == "allow" and status != "invalid":
        return False
    paths = sorted(set(hits))
    log_event("plan_commit_denied", {"policy_key": "plan_commit", "policy_value": value, "policy_status": status, "paths": paths,
                                     "command": command[:_LOG_COMMAND_CHARS]})
    pretool_deny(_policy_reason(
        "plan_commit", value, status,
        f"{', '.join(paths)} is a plan artifact; keep plans local (docs/plans is gitignored), run "
        "`git restore --staged <path>` if it is already staged, or set plan_commit to allow in config/policy.json via a PR",
    ))
    return True


def _merge_one(inv, resolved, command) -> bool:
    top, main_root, _managed = resolved
    branch = is_wf_branch_merge(inv["later"], _wf_branches(main_root), pull=inv["sub"] == "pull")
    if not branch:
        return False
    policy, status = _policy_cached()
    if policy_value(policy, "worktree_merge.require_clean_tree") is not True:
        return False
    # ONE status-probe budget (its own 2 s deadline, separate from the parse and commit-probe budget) and one result per
    # repository for the whole run. A genuine git error, or a spent merge budget, denies.
    key = ("dirty", str(top))
    if key not in _RUN_CACHE:
        if "merge_deadline" not in _RUN_CACHE:
            _RUN_CACHE["merge_deadline"] = time.monotonic() + _PROBE_TIMEOUT_SECONDS
        saved_deadline = _PROBE_DEADLINE[0]
        _PROBE_DEADLINE[0] = _RUN_CACHE["merge_deadline"]
        try:
            _RUN_CACHE[key] = _git_lines(str(top), "status", "--porcelain", "-z", counted=False)
        finally:
            _PROBE_DEADLINE[0] = saved_deadline
    dirty = _RUN_CACHE[key]
    if dirty is not None and not dirty:
        return False
    log_event("worktree_merge_dirty_denied", {"policy_key": "worktree_merge.require_clean_tree", "policy_status": status,
                                              "branch": branch, "status_error": dirty is None, "command": command[:_LOG_COMMAND_CHARS]})
    pretool_deny(_policy_reason(
        "worktree_merge.require_clean_tree", True, status,
        f"worktree_dirty_main_tree: the main tree has uncommitted changes (or `git status` failed), so `git {inv['sub']}` of {branch} is "
        "blocked. Commit, stash, or otherwise resolve them, then merge",
    ))
    return True


def _opaque_reason(command: str, parsed_watched: bool) -> str:
    """Why this command may run git add/commit/merge through a construct the guard does not follow, or ""."""
    if not (re.search(r"\bgit\b", command) and re.search(r"\b(add|stage|commit|merge|pull|update-index)\b", command)):
        return ""
    if "<<" in command:
        return "here-document or here-string"
    for tokens, _before, _after in _split_units(command):
        name, rest, _env, _chdir, _notes = _resolve_unit(tokens)
        if name in _SHELLS:
            return "pipe to a shell"
        if name and re.match(r"(python|perl|ruby|node|php)[0-9.]*$", name) and "git" in " ".join(rest):
            return "interpreter string"
    if not parsed_watched and re.search(r"\$\(|`", command):
        return "command substitution"
    return ""


_MAX_UNITS = 2000  # command units one policy pass will walk; more is "exhausted" (fail closed when the text names git writes)


_MAX_CWD_CHARS = 4096


_MAX_REF_TOKEN_CHARS = 256  # a branch name is never longer; longer tokens are not workflow branches (and are not regex-scanned)


_PASS_STATE = {"exhausted": "", "units": 0, "probes": 0, "mask": True}


_MASKED_CHARS = "();<>|&\n"


_MASK_TABLE = {ord(ch): chr(0xE000 + pos) for pos, ch in enumerate(_MASKED_CHARS)}


_UNMASK_TABLE = {ord(masked): ch for ch, masked in ((ch, chr(0xE000 + pos)) for pos, ch in enumerate(_MASKED_CHARS))}


_FAIL_CLOSED_PLAN_WORDS = frozenset(("add", "stage", "commit", "update-index"))


_FAIL_CLOSED_MERGE_WORDS = frozenset(("merge", "pull"))


def _um(text: str) -> str:
    """Restore the operator characters `_scan_shell` hid inside quotes (a no-op when masking was off for this run)."""
    return text.translate(_UNMASK_TABLE) if _PASS_STATE["mask"] else text




def _exported_git_vars(name: str, rest: list) -> list:
    """[(KEY, value or None)] for the GIT_DIR / GIT_WORK_TREE words of `export ...` / `declare -x ...` / `typeset -x ...`
    (None: no value given). `declare` / `typeset` without -x do not export, and `export -n` un-exports: both yield nothing."""
    flags = [tok for tok in rest if tok.startswith("-") and "=" not in tok]
    if name != "export" and not any("x" in tok[1:] for tok in flags):
        return []
    if name == "export" and any("n" in tok[1:] for tok in flags):
        return []
    out = []
    for tok in rest:
        key, eq, value = tok.partition("=")
        if key in ("GIT_DIR", "GIT_WORK_TREE"):
            out.append((key, value if eq else None))
    return out


def _fail_closed(command: str, cwd: str, reason: str, data: dict) -> bool:
    """The policy pass was skipped or exhausted (`size`, `units`, `path`, `time`, `invocations`, `unparseable`, `heredoc`,
    `unmaskable`). In a managed project, a command that has `git` at a COMMAND position (judged on the RAW text, never on
    lexer output) followed by add/stage/commit/update-index (merge/pull only together with a workflow branch name in the
    text) cannot be verified, so it is DENIED (`plan_commit` allow turns this off). For `size` alone, a command whose only
    git write is `commit` (and that is at most 256 KB) is verified by two bounded probes: `git diff --cached` and the
    worktree `git diff` (covering `-a`, `--only`, `-i` and explicit pathspecs); it is denied only when a protected path
    shows up in either, or a probe fails. Always logs `policy_guard_skipped` in a managed project. True when a deny was emitted."""
    top, main_root, managed = resolve_main_root(cwd)
    if not managed:
        return False
    if reason in ("unparseable", "unmaskable", "heredoc"):
        log_event("plan_commit_dynamic_allowed", {"command": command[:_LOG_COMMAND_CHARS], "reason": f"{reason} command"})
    words = _git_write_words(command)
    plan_words = words & _FAIL_CLOSED_PLAN_WORDS
    hit = bool(plan_words)
    if not hit and words & _FAIL_CLOSED_MERGE_WORDS:
        hit = any(branch in command for branch in _wf_branches(main_root))
    if hit and reason == "size" and plan_words == {"commit"} and len(command) <= _MAX_RAW_COMMAND_CHARS:
        saved_deadline = _PROBE_DEADLINE[0]
        _PROBE_DEADLINE[0] = time.monotonic() + 2 * _PROBE_TIMEOUT_SECONDS
        try:
            staged = _git_lines(str(top), "diff", "--cached", "--name-only", "-z", "--no-renames", counted=False)
            worktree = _git_lines(str(top), "diff", "--name-only", "-z", "--no-renames", counted=False)
        finally:
            _PROBE_DEADLINE[0] = saved_deadline
        if staged is not None and worktree is not None:
            extra = _live_artifact_paths(data, main_root)
            hit = any(_rel_protected(rel, False, False, extra) for rel in staged + worktree)
    return _unverifiable_deny(command, reason, hit)


_MAX_WRITE_INVOCATIONS = 50  # distinct git-write invocations one run will process; more is "exhausted" (fail closed)


_MAX_PROBES = 20  # git probes (commit diff probes) one run may start


_RUN_CACHE: dict = {}  # per hook run: policy, workflow branches, live artifact paths, merge probe deadline and results


def _scan_shell(command: str) -> tuple:
    """One linear pass over the raw command text. Returns (lex_text, problem); the result is memoised per command.

    lex_text feeds the tokenizer: shell operator characters inside quotes or behind a backslash are masked with private-use
    characters (`_um` undoes it), comments (an unquoted `#` at a word start, to end of line) are dropped, `\\<newline>` joins
    lines, and heredoc redirects are removed. A heredoc body is removed too (blanked) only when it is inert: the line that opens
    it does not feed a shell or interpreter (`sh bash zsh dash ksh eval source . xargs python node perl ruby php`). A body that
    IS executed stays in lex_text and is lexed like any other lines (its terminator line is dropped). `<<` is not a heredoc
    inside `((...))`, `[[...]]` or a `let` line, or when the delimiter is all digits.

    problem is "" or the reason the pass cannot be trusted and the caller must fail closed on RAW text: `heredoc` (an
    unterminated heredoc, more than _MAX_PENDING_HEREDOCS unresolved ones, or an unquoted-delimiter body containing `$(` or a
    backtick, which the shell expands) or `time` (the pre-pass exceeded _SCAN_SECONDS)."""
    mask = _PASS_STATE["mask"]
    if _SCAN_MEMO["cmd"] == command and _SCAN_MEMO["mask"] == mask:
        return _SCAN_MEMO["res"]
    lex: list = []
    size, pos, quote, word_start = len(command), 0, "", True
    pending: list = []
    live_terms: list = []
    consumer_lines: dict = {}
    problem, line_start, seg_start, arith, test, let_line, steps = "", 0, 0, 0, 0, False, 0
    started = time.monotonic()

    def hide(ch: str) -> str:
        return ch.translate(_MASK_TABLE) if mask else ch

    while pos < size:
        steps += 1
        if steps & 2047 == 0 and time.monotonic() - started > _SCAN_SECONDS:
            problem = problem or "time"
            break
        ch = command[pos]
        if quote:
            if ch == "\\" and quote == '"' and pos + 1 < size:
                lex.append(ch)
                lex.append(hide(command[pos + 1]))
                pos += 2
                continue
            if ch == quote:
                quote = ""
                lex.append(ch)
            else:
                lex.append(hide(ch))
            pos += 1
            word_start = False
            continue
        if ch == "\\" and pos + 1 < size:
            if command[pos + 1] != "\n":
                lex.append(ch)
                lex.append(hide(command[pos + 1]))
            pos += 2
            word_start = False
            continue
        if ch in "'\"":
            quote = ch
            lex.append(ch)
            pos += 1
            word_start = False
            continue
        if ch == "#" and word_start:
            while pos < size and command[pos] != "\n":
                pos += 1
            continue
        if ch == "<" and command.startswith("<<<", pos):  # here-string: no body
            lex.append("<<<")
            pos += 3
            word_start = True
            continue
        if ch == "<" and command.startswith("<<", pos) and not (arith or test or let_line):
            probe, tabs, quoted = pos + 2, False, False
            if probe < size and command[probe] == "-":
                tabs, probe = True, probe + 1
            while probe < size and command[probe] in " \t":
                probe += 1
            if probe < size and command[probe] in "'\"":
                quoted = True
                close = command.find(command[probe], probe + 1)
                close = size if close < 0 else close
                delim, probe = command[probe + 1:close], min(close + 1, size)
            else:
                close = probe
                while close < size and command[close] not in " \t\n;&|()<>":
                    close += 1
                delim, probe = command[probe:close].replace("\\", ""), close
            if delim and not delim.isdigit():
                if len(pending) >= _MAX_PENDING_HEREDOCS:
                    problem = problem or "heredoc"
                else:
                    if seg_start not in consumer_lines:  # the heredoc's own command and its pipeline, not the whole line
                        eol = command.find("\n", pos)
                        consumer_lines[seg_start] = bool(_HEREDOC_CONSUMER.search(command[seg_start: size if eol < 0 else eol]))
                    pending.append((delim, tabs, quoted, consumer_lines[seg_start]))
                    pos, word_start = probe, True
                    continue
        if ch == "\n":
            lex.append(ch)
            pos += 1
            line_start, seg_start, let_line = pos, pos, False
            if live_terms and pos < size:
                end = command.find("\n", pos)
                line = command[pos: size if end < 0 else end]
                if (line.lstrip("\t") if live_terms[0][1] else line) == live_terms[0][0]:
                    live_terms.pop(0)
                    pos = size if end < 0 else end + 1
                    line_start = seg_start = pos
            if pending and any(item[3] for item in pending):
                live_terms.extend((item[0], item[1]) for item in pending)  # executed bodies stay in the lexed text
                pending.clear()
            while pending:
                delim, tabs, quoted, _consumer = pending.pop(0)
                scan_pos, body, after = pos, None, pos
                while scan_pos < size:
                    end = command.find("\n", scan_pos)
                    nxt = size if end < 0 else end + 1
                    line = command[scan_pos: size if end < 0 else end]
                    if (line.lstrip("\t") if tabs else line) == delim:
                        body, after = command[pos:scan_pos], nxt
                        break
                    scan_pos = nxt
                if body is None:
                    problem = problem or "heredoc"
                    pending.clear()
                    break
                if not quoted and ("$(" in body or "`" in body):
                    problem = problem or "heredoc"
                pos = line_start = seg_start = after
            word_start = True
            continue
        if word_start and ch == "l" and command.startswith("let", pos) and (pos + 3 >= size or command[pos + 3] in " \t"):
            let_line = True
        elif ch == "(" and command.startswith("((", pos):
            arith += 1
        elif ch == ")" and arith and command.startswith("))", pos):
            arith -= 1
        elif ch == "[" and word_start and command.startswith("[[", pos):
            test += 1
        elif ch == "]" and test and command.startswith("]]", pos):
            test -= 1
        lex.append(ch)
        pos, seg_start = pos + 1, (pos + 1 if ch == ";" or (ch == "&" and command[pos - 1: pos] not in "<>" and command[pos + 1: pos + 2] != ">") or (ch == "|" and "|" in command[max(pos - 1, 0): pos] + command[pos + 1: pos + 2]) else seg_start)
        word_start = ch.isspace() or ch in ";&|(<>"
    if pending:
        problem = problem or "heredoc"  # a heredoc opened on the last line: unterminated
    result = ("".join(lex), problem)
    _SCAN_MEMO.update({"cmd": command, "mask": mask, "res": result})
    return result


def _git_write_words(command: str) -> set:
    """Pure, linear, on the RAW text (quotes, comments and heredoc bodies included: when the lexer cannot be sure, the
    fail-closed rule must not depend on it). The watched subcommand words (add stage commit merge pull update-index) that
    follow a `git` standing at a COMMAND position (start of a segment, after `; & | ( ) { } newline`, a group word, or a
    wrapper such as env/sudo/time). Prose that merely mentions `git commit` after another word yields nothing."""
    found: set = set()
    for segment in re.split(r"[;&|\n(){}`]+", command):
        words = segment.split()
        start = 0
        while start < len(words) and words[start] in _GROUP_TOKENS:
            start += 1
        words = words[start:]
        if not words:
            continue
        first = os.path.basename(words[0])
        if first == "git":
            git_at = 0
        elif first in _WRAPPER_VALUE_OPTS or "=" in words[0]:
            git_at = next((pos for pos, word in enumerate(words[:12]) if os.path.basename(word) == "git"), -1)
            if git_at < 0:
                continue
        else:
            continue
        found.update(word for word in words[git_at + 1:] if word in _WATCHED_SUBCOMMANDS)
    return found


def _policy_cached() -> tuple:
    """(policy, status), loaded once per hook run."""
    if "policy" not in _RUN_CACHE:
        policy, status, _errors = load_policy()
        _RUN_CACHE["policy"] = (policy, status)
    return _RUN_CACHE["policy"]


def _unverifiable_deny(command: str, reason: str, hit: bool) -> bool:
    """Log `policy_guard_skipped` and, when `hit`, DENY (`plan_commit` allow turns the deny off; an invalid policy keeps it).
    True when a deny was emitted."""
    policy, status = _policy_cached()
    denied = hit and not (policy_value(policy, "plan_commit") == "allow" and status != "invalid")
    log_event("policy_guard_skipped", {"reason": reason, "denied": denied, "chars": len(command), "command": command[:_LOG_COMMAND_CHARS]})
    if denied:
        prefix = "craftflow-policy: plan_commit —" if status != "invalid" else "craftflow-policy: policy-invalid —"
        if reason == "invocations":
            detail = "too many distinct git writes in one command; split it"
        elif reason in ("unparseable", "heredoc", "unmaskable", "time"):
            detail = f"unverifiable quoting or structure ({reason}); use `git commit -F file` or split it into smaller commands"
        else:
            detail = f"this command is too large or complex for the plan-commit guard to verify ({reason}); split it into smaller commands"
        pretool_deny(f"{prefix} {detail}; or set plan_commit to allow in config/policy.json via a PR")
    return denied


_MAX_PENDING_HEREDOCS = 16  # more unresolved heredocs than this: the lexer gives up (fail closed on raw text)


_MAX_RAW_COMMAND_CHARS = 262144  # above this a size-exhausted commit is denied on raw text alone, with no probes


_SCAN_SECONDS = 1.5  # wall-clock cap for one lexing pre-pass


_SCAN_MEMO: dict = {"cmd": None, "mask": None, "res": None}


_HEREDOC_CONSUMER = re.compile(
    r"(?:^|[\s|;&(`])(?:sh|bash|zsh|dash|ksh|eval|source|xargs|python[0-9.]*|node|perl|ruby|php)(?=$|[\s|;&)`])|(?:^|\s)\.(?=\s)")


def _policy_reason(key: str, value, status: str, remediation: str) -> str:
    """`craftflow-policy: <key>=<value> — <remediation>`; an invalid policy reports `policy-invalid` (it never widens)."""
    if status == "invalid":
        return f"craftflow-policy: policy-invalid — {remediation}"
    return f"craftflow-policy: {key}={json.dumps(value).strip(chr(34))} — {remediation}"


def _resolve_cached(cache: dict, start: str) -> tuple:
    if start not in cache:
        cache[start] = resolve_main_root(start)
    return cache[start]


def _plan_commit_check(inv, command, data, cache) -> bool:
    """True when a plan_commit deny was emitted. Every candidate repository (git dir and work tree) that is managed is checked."""
    managed_repos = [res for res in (_resolve_cached(cache, start) for start in _repo_starts(inv)) if res[2]]
    if not managed_repos:
        return False
    if inv["dyn"]:
        log_event("plan_commit_dynamic_allowed", {"command": command[:_LOG_COMMAND_CHARS],
                                                  "reason": "dynamic -C, cd, --git-dir or --work-tree target"})
        return False
    return any(_plan_commit_one(inv, res, command, data) for res in managed_repos)


def _merge_check(inv, command, cache) -> bool:
    """True when a dirty-main-tree merge deny was emitted for `git merge <workflow branch>` or `git pull . <branch>`."""
    managed_repos = [res for res in (_resolve_cached(cache, start) for start in _repo_starts(inv)) if res[2]]
    return any(_merge_one(inv, res, command) for res in managed_repos)


def _policy_guards(command: str, cwd: str, data: dict) -> bool:
    """True when a policy deny was emitted. Claude Code only: Cursor payloads return at once (DD-12). Above the size cap, past
    the unit / invocation / path / time limits, or when the text cannot be parsed or masked, the pass is exhausted and fails
    CLOSED for commands that name a git write at a command position (`_fail_closed`); constructs it merely cannot follow fail
    open with a log line. Per-run work is bounded: distinct git-write invocations, probes, and the shared deadline."""
    if is_cursor_host():
        return False
    _PASS_STATE.update({"exhausted": "", "units": 0, "probes": 0, "mask": True})
    _RUN_CACHE.clear()
    if len(command) > _POLICY_MAX_COMMAND_CHARS:
        return _fail_closed(command, cwd, "size", data)
    if any(0xE000 <= ord(ch) <= 0xE000 + len(_MASKED_CHARS) for ch in command):
        _PASS_STATE["mask"] = False
        return _fail_closed(command, cwd, "unmaskable", data)
    if not ("git" in command or "$" in command or "`" in command):
        return False
    _PROBE_DEADLINE[0] = time.monotonic() + _PROBE_BUDGET_SECONDS
    cache: dict = {}
    parsed_watched = False
    seen: set = set()
    for inv in _git_invocations(command, cwd):
        sub = inv["sub"]
        if sub == "?skipped":
            continue
        if _over_deadline():
            _PASS_STATE["exhausted"] = _PASS_STATE["exhausted"] or "time"
            break
        if sub == "?dynamic":
            if _resolve_cached(cache, inv["eff"])[2]:
                log_event("plan_commit_dynamic_allowed", {"command": command[:_LOG_COMMAND_CHARS], "reason": inv["reason"]})
            continue
        if sub not in ("add", "stage", "commit", "update-index", "merge", "pull"):
            continue
        parsed_watched = True
        key = (sub, tuple(inv["later"]), inv["eff"], inv["git_dir"], inv["work_tree"], inv["dyn"])
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > _MAX_WRITE_INVOCATIONS:
            _PASS_STATE["exhausted"] = _PASS_STATE["exhausted"] or "invocations"
            break
        if sub in ("merge", "pull"):
            if not inv["dyn"] and _merge_check(inv, command, cache):
                return True
        elif _plan_commit_check(inv, command, data, cache):
            return True
    if _PASS_STATE["exhausted"]:
        return _fail_closed(command, cwd, _PASS_STATE["exhausted"], data)
    reason = _opaque_reason(command, parsed_watched)
    if reason and _resolve_cached(cache, cwd)[2]:
        log_event("plan_commit_dynamic_allowed", {"command": command[:_LOG_COMMAND_CHARS], "reason": reason})
    return False


def main() -> int:
    # REM-FIX (CRITICAL, algorithmic-complexity DoS variant -- unbounded
    # call COUNT): reset the process-wide brace-scan budget exactly once,
    # at the very top of this function, before any subcommand or
    # path-component parsing begins -- see `_MAX_BRACE_SCAN_TOTAL_BUDGET`'s
    # own module-level docstring for the call-count DoS this closes. Every
    # `_iter_brace_groups()` call made anywhere below (across every
    # subcommand and every path component) shares this SAME budget for the
    # remainder of this invocation.
    _reset_global_brace_scan_budget()

    data = load_input()
    if data.get("tool_name") != "Bash":
        return 0

    # REM-FIX cycle 4 (silent-failure-hunter, live-reproduced CRITICAL): `or {}` only
    # substitutes on a FALSY value (None, [], "", 0) -- a truthy non-dict like `["a"]`
    # survives untouched and crashes on the `.get("command")` call below. Explicit
    # isinstance check coerces any non-dict value to {}, not just falsy ones.
    raw_tool_input = data.get("tool_input")
    tool_input = raw_tool_input if isinstance(raw_tool_input, dict) else {}
    command = tool_input.get("command")
    if not command or not isinstance(command, str):
        return 0

    # REM-FIX (ANSI-C quoting bypass, doubt-verify): decode every `$'...'`
    # span BEFORE anything else touches `command` -- both split_subcommands()
    # (used for destructive-target extraction and the redirect-confinement
    # check below) and command_has_traversal_or_wildcard() must see the
    # decoded literal, not the raw, undecoded escape text. A no-op when no
    # `$'...'` span is present. See `_expand_ansi_c_quotes()`'s own
    # docstring above for the full bypass mechanics.
    command = _expand_ansi_c_quotes(command)

    cwd_raw = data.get("cwd")
    if not cwd_raw:
        return 0
    # ADR 0035 deferred crash bug, site 3 (live-reproduced): this `.resolve()`
    # was unguarded -- a symlink-loop cwd raised RuntimeError out of main()
    # and out of the whole process (exit 1, no deny JSON), which Claude Code
    # treats as NON-BLOCKING: fail-open for every check below.
    #
    # Unlike the sibling `_handle_bash` in craftflow_pretooluse_guard.py
    # (where all five violation lanes are cwd-anchored and the correct shape
    # is a write-target-gated deny), THIS function genuinely has
    # cwd-INDEPENDENT lanes: `denied_dynamic` and `unverifiable` are fed only
    # by `_destructive_targets()` (pure token parsing) and
    # `command_has_traversal_or_wildcard()` (pure text). Live-proven: with a
    # symlink-loop cwd, `rm -rf $TARGET/../x` lost its
    # `dynamic-target-with-traversal` deny purely to the crash. So here,
    # degrading beats blanket-denying: it RECOVERS real protection.
    #
    # `if not cwd_raw: return 0` above is unchanged (DD-4).
    cwd_unresolved = False
    try:
        cwd = Path(cwd_raw).resolve()
    except Exception as exc:
        log_event(
            "plugin_pretooluse_bash_guard",
            {
                "event": "pretool_guard_parse_error",
                "command_name": "cwd_resolve",
                "error": repr(exc),
                "reason": "cwd_unresolved_static_destructive_targets_fail_closed_as_escapes",
            },
        )
        cwd = None
        cwd_unresolved = True

    if cwd is not None:
        try:
            if _policy_guards(command, str(cwd), data):
                return 0
        except Exception as exc:  # a policy-guard bug must never skip the destructive-command guards below (fall through)
            log_event("policy_guard_error", {"error": repr(exc), "command": command[:300]})
            sys.stderr.write(f"craftflow: policy guard error ({type(exc).__name__}); plan_commit / merge checks skipped for this command\n")

    # PH1 (DD-1/DD-2/D-8): identity lookups (workflow, permit path, protected
    # redirect set) use the anchored project root so a cwd drifted into
    # <root>/.craftflow/state/** protects the same real files as a root
    # session. The destructive lane's resolve_confinement()/_is_in_cwd_critical()
    # stay cwd-relative on purpose: widening only the boundary would let
    # `rm -rf ../../../.git` from a drifted cwd pass as confined-not-critical.
    anchor = _project_root_from_cwd(cwd) if cwd is not None else None

    mode = load_mode()
    # REM-FIX (HIGH, doubt-verify cycle 2): the identical unvalidated
    # `mode.get(...) == "block"` pattern already fixed for `memoryWrites`/
    # `protectedWrites` in the sibling craftflow_pretooluse_guard.py gated
    # this script's ENTIRE core destructive-command detection -- a typo'd
    # value (e.g. "Block" capital-B) silently ALLOWED every destructive
    # command this hook exists to block, with zero distinguishing signal.
    #
    # DESIGN DECISION: `fail_closed_on_unrecognized=True` here is a
    # deliberate DIVERGENCE from memoryWrites/protectedWrites (which pass
    # the default False and audit-degrade on an unrecognized value). This
    # toggle's own MISSING-key behavior already fail-closes -- the
    # `mode.get("bashDestructiveTraversal", "block")` default below is
    # "block", not "audit". An unrecognized-but-PRESENT value (a typo) is
    # the same kind of "config didn't give a clear answer" as a missing
    # key, so it should fail the SAME way (closed/deny), not flip to the
    # OPPOSITE, more permissive posture just because a key happened to be
    # present with a bad value. See resolve_toggle_decision()'s own
    # docstring in craftflow_hooklib.py for the shared enum-validation
    # logic (now used by three callers across two guard scripts).
    block_mode, bash_destructive_traversal_decision = resolve_toggle_decision(
        mode.get("bashDestructiveTraversal", "block"), fail_closed_on_unrecognized=True
    )

    # Worktree confinement (Task 3.2 step 2): read worktree_path from the
    # active workflow JSON via the shared hooklib helper, never raising --
    # absence of a workflow JSON, or worktree_path: null, degrades every
    # confinement check below to cwd-only (Behavior Contract rule 8).
    if cwd_unresolved:
        # Never fall back to project_root=None here: that is the
        # ADR-0033/0035 foreign-identity bug (an UNRELATED project's live
        # workflow would supply this session's worktree_path grant). Skip
        # entirely -- the lanes that consume worktree_path are themselves
        # skipped or fail-closed below.
        worktree_path = None
    else:
        try:
            # Item A fix (cross-session workflow-identity leak): thread the
            # PreToolUse payload's own "session_id" through so this call site
            # gets the same session-scoped / non-terminal-only selection as
            # the sibling craftflow_pretooluse_guard.py (see
            # latest_live_workflow_file()'s docstring in craftflow_hooklib.py).
            # Write-confinement-sensitive call site (Finding 1, REM-FIX cycle
            # 1) -- uses the *_live_* variant, not the plain newest-by-mtime
            # latest_workflow_payload().
            #
            # ADR 0033 deferred-sibling fix: anchor the worktree_path lookup to the
            # trusted PreToolUse payload `cwd`, mirroring the sibling
            # craftflow_pretooluse_guard.py call sites.
            worktree_path = latest_live_workflow_payload(
                data.get("session_id"), project_root=anchor
            ).get("worktree_path")
        except Exception as exc:
            # REM-FIX cycle 4 (consistency, MEDIUM): mirrors the equivalent
            # latest_live_workflow_payload() except blocks in the sibling
            # craftflow_pretooluse_guard.py -- this block was silently swallowing the
            # exception with no log_event() call, unlike every other parse-error
            # fallback in this file.
            log_event(
                "plugin_pretooluse_bash_guard",
                {
                    "event": "pretool_guard_parse_error",
                    "command_name": "latest_live_workflow_payload",
                    "error": repr(exc),
                    "reason": "skipped_worktree_lookup",
                },
            )
            worktree_path = None

    # CRITICAL 3 (REM-FIX Phase 3 review+hunt): worktree_path is an untyped
    # read from JSON -- coerce any value that isn't str/None to None
    # immediately, so a malformed shape (e.g. an int) can never reach
    # resolve_confinement() at all (Path(<int>) raises TypeError). This is
    # in addition to, not instead of, wrapping the resolve_confinement()
    # call sites themselves below.
    if worktree_path is not None and not isinstance(worktree_path, str):
        worktree_path = None

    # Dynamic-target traversal fail-closed (Task 3.2 step 1): a dynamic
    # ($/backtick) destructive target is denied only when a traversal
    # literal or wildcard ALSO appears anywhere in the command's
    # construction (including inside $(...)); a bare dynamic target with
    # neither stays allowed (regression flow 1). Any internal parsing
    # exception here falls back to the conservative "traversal present"
    # verdict -- fail-closed for dynamic targets, not a blanket allow
    # (Behavior Contract rule 9) -- and does not re-invoke
    # command_has_traversal_or_wildcard itself.
    try:
        has_traversal_or_wildcard = command_has_traversal_or_wildcard(command)
    except Exception as exc:
        log_event(
            "plugin_pretooluse_bash_guard",
            {
                "event": "pretool_guard_parse_error",
                "command_name": "command_has_traversal_or_wildcard",
                "error": repr(exc),
                "reason": "fell_back_to_conservative_traversal_present",
            },
        )
        has_traversal_or_wildcard = True

    escapes = []
    in_cwd_critical = []
    unverifiable = []
    denied_dynamic = []
    for tokens in split_subcommands(command):
        command_name, path_tokens, has_unresolvable = _destructive_targets(tokens)
        if command_name is None:
            continue
        if has_unresolvable:
            if has_traversal_or_wildcard:
                denied_dynamic.append(command_name)
            else:
                unverifiable.append(command_name)
        for path_token in path_tokens:
            if cwd_unresolved:
                # Identical fail-CLOSED shape to this same loop's existing
                # resolve_confinement() except branch immediately below
                # (which also appends the RAW path_token, not a resolved
                # path) -- reused deliberately rather than invented. Still
                # subject to the pre-existing `block_mode`
                # (bashDestructiveTraversal) gate, so an operator who chose
                # "audit" still gets audit: no new over-restriction.
                escapes.append(str(path_token))
                continue
            # CRITICAL 3 (REM-FIX Phase 3 review+hunt): this call site had no
            # try/except, unlike its sibling in the redirect-confinement
            # block below -- an uncaught exception here (e.g. a malformed
            # path_token) would crash main() entirely, which fails OPEN (a
            # non-zero/non-JSON-deny exit doesn't block the tool call). Fall
            # back to a fail-CLOSED "not confined" verdict so the escape/
            # critical checks below still apply, instead of propagating.
            try:
                confined, resolved = resolve_confinement(path_token, cwd, worktree_path)
            except Exception as exc:
                log_event(
                    "plugin_pretooluse_bash_guard",
                    {
                        "event": "pretool_guard_parse_error",
                        "command_name": "resolve_confinement",
                        "error": repr(exc),
                        "reason": "fell_back_to_not_confined",
                    },
                )
                escapes.append(str(path_token))
                continue
            if not confined:
                escapes.append(str(resolved))
            elif _is_in_cwd_critical(resolved, cwd):
                in_cwd_critical.append(str(resolved))

    # Redirect/tee-target confinement (Task 3.2 step 2), scoped ONLY to
    # targets that also resolve to a protected path -- ordinary benign
    # redirects (`> /dev/null`, `2>/dev/null`) are common, legitimate shell
    # idioms already present in this plugin's own documented flows and must
    # never be denied just because they resolve outside
    # {cwd} u {worktree_path}. Any internal parsing exception here skips
    # only this newly-added check (Behavior Contract rule 9), leaving the
    # destructive-target checks above unaffected.
    #
    # CRITICAL 1 (REM-FIX Phase 3 review+hunt): protected-path-ness and
    # confinement are two SEPARATE reasons to deny, not one subordinate to
    # the other. The previous `not confined and _is_protected_redirect_target`
    # gate meant the protected-path check never even ran whenever the target
    # was confined to cwd -- which is always true when cwd is the project
    # root (the common case), since .craftflow/state/... lives inside it.
    # Now checked unconditionally, with the one documented, load-bearing
    # exception: the router's own memory-finalize permit-write shape must
    # stay allowed even though it targets a protected path.
    protected_redirect_escapes = []
    if cwd_unresolved:
        # Both `_is_protected_redirect_target(..., project_root=cwd)` and
        # `memory_finalize_permit_path(cwd)` require a resolved identity;
        # passing None would substitute an UNRELATED project's protected-path
        # set (ADR 0033/0035). Skipping is the correct, disclosed degradation
        # -- and the sibling `_handle_bash` in craftflow_pretooluse_guard.py
        # runs on the SAME Bash tool call and denies any write under an
        # unresolvable cwd, so the composite posture still fails closed.
        log_event(
            "plugin_pretooluse_bash_guard",
            {
                "event": "pretool_guard_parse_error",
                "command_name": "redirect_confinement_check",
                "error": "cwd_unresolved",
                "reason": "skipped_redirect_confinement_check_cwd_unresolved",
            },
        )
    else:
        # REM-FIX (live-reproduced CRITICAL, ADR 0036 site 18): this used to
        # call `memory_finalize_permit_path(cwd).resolve()` fresh on EVERY
        # loop iteration below, unguarded -- neither the per-target
        # `try/except` around `resolve_confinement()` nor the accumulator's
        # own `.append()` call covered it, so it was invisible to the
        # structural AST detector hardened for site 16 (built to recognize
        # accumulator-call shapes, not arbitrary risky calls elsewhere in the
        # loop body). A self-referential symlink planted AT the permit-path
        # location itself raised `RuntimeError: Symlink loop` out of this
        # entire double for-loop, up to the function-level `except` below,
        # abandoning every remaining target for every other subcommand --
        # the same all-or-nothing-loop bug class this whole ADR closes.
        # Mirrors the identical hoist-and-guard pattern already established
        # in the sibling `craftflow_pretooluse_guard.py`'s `_handle_bash`:
        # compute once, degrade to `None` on failure, and guard the
        # comparison below with `permit_path is not None`.
        try:
            permit_path = memory_finalize_permit_path(anchor).resolve()
        except Exception:
            permit_path = None
        redirect_seen = 0
        try:
            for tokens in split_subcommands(command):
                for target in _redirect_targets_in_tokens(tokens):
                    redirect_seen += 1
                    if redirect_seen > _MAX_REDIRECT_TARGETS:
                        if redirect_seen == _MAX_REDIRECT_TARGETS + 1:
                            log_event("plugin_pretooluse_bash_guard", {"event": "pretool_guard_parse_error", "command_name": "redirect_confinement_check",
                                                                      "reason": "too_many_redirect_targets_fail_closed"})
                        protected_redirect_escapes.append(str(target))
                        continue
                    # REM-FIX (live-reproduced CRITICAL, re-reviewer, order-
                    # dependent partial variant of the same bug class fixed
                    # in the sibling `_handle_bash` above): this call had no
                    # per-target try/except, so an earlier unrelated
                    # unresolvable redirect target (e.g. a self-referential
                    # symlink) raised out of this ENTIRE nested loop before a
                    # LATER genuinely protected redirect target was ever even
                    # reached -- no explicit `= []` reset exists here, but
                    # the abandoned mid-loop iteration silently drops any
                    # violation found at or after the exception point all
                    # the same. Per-target now, same fail-closed shape
                    # already established by this exact file's own
                    # `escapes.append(str(path_token))` precedent above.
                    try:
                        _confined, resolved = resolve_confinement(target, cwd, worktree_path)
                    except Exception as exc:
                        log_event(
                            "plugin_pretooluse_bash_guard",
                            {
                                "event": "pretool_guard_parse_error",
                                "command_name": "redirect_confinement_check",
                                "error": repr(exc),
                                "reason": "fail_closed_unresolvable_protected_redirect_target",
                            },
                        )
                        protected_redirect_escapes.append(str(target))
                        continue
                    if not _is_protected_redirect_target(resolved, project_root=anchor):
                        continue
                    if (
                        permit_path is not None
                        and resolved == permit_path
                        and matches_memory_finalize_permit_shape(tokens)
                    ):
                        continue
                    protected_redirect_escapes.append(str(resolved))
        except Exception as exc:
            log_event(
                "plugin_pretooluse_bash_guard",
                {
                    "event": "pretool_guard_parse_error",
                    "command_name": "redirect_confinement_check",
                    "error": repr(exc),
                    "reason": "skipped_redirect_confinement_check",
                },
            )

    if not (
        escapes
        or in_cwd_critical
        or unverifiable
        or denied_dynamic
        or protected_redirect_escapes
    ):
        return 0

    deny_now = bool(
        escapes or in_cwd_critical or denied_dynamic or protected_redirect_escapes
    ) and block_mode

    # HIGH (REM-FIX Phase 3 review+hunt): every triggered category names its
    # own reason -- previously only the highest-priority reason string was
    # logged/returned when multiple categories fired for different targets
    # in the same command, silently dropping the other rule(s)' detail. This
    # doesn't change the allow/deny outcome (still gated by deny_now above),
    # only what's disclosed in the log/denial message (Observability
    # requirement: each denial reason should name every rule that fired).
    # `unverifiable-path` is intentionally exclusive to the other four --
    # it is itself never a deny reason (see deny_now above), only ever
    # relevant when nothing else triggered.
    reason_parts = []
    if denied_dynamic:
        reason_parts.append(f"dynamic-target-with-traversal:{','.join(denied_dynamic)}")
    if escapes:
        reason_parts.append(
            f"worktree-confinement:{','.join(escapes)}"
            if worktree_path
            else f"escapes-cwd:{','.join(escapes)}"
        )
    if protected_redirect_escapes:
        reason_parts.append(f"worktree-confinement:{','.join(protected_redirect_escapes)}")
    if in_cwd_critical:
        reason_parts.append(f"in-cwd-critical:{','.join(in_cwd_critical)}")
    if not reason_parts and unverifiable:
        reason_parts.append(f"unverifiable-path:{','.join(unverifiable)}")
    reason = "; ".join(reason_parts)

    # REM-FIX (HIGH, doubt-verify cycle 2): logs the SAME distinguishing
    # decision string resolve_toggle_decision() computed above (plain
    # "deny" for a recognized "block" value, "block-unrecognized-config-
    # value" for a typo) instead of a hardcoded "deny" literal -- a
    # misconfigured bashDestructiveTraversal value must be greppable in
    # craftflow-hook-events.log, distinct from an intentional, recognized
    # "block" choice.
    log_event(
        "plugin_pretooluse_bash_guard",
        {
            "event": "pretool_guard",
            "tool_name": "Bash",
            "cwd": str(cwd) if cwd is not None else f"<unresolvable:{cwd_raw!r}>",
            "command": command,
            "decision": bash_destructive_traversal_decision if deny_now else "audit",
            "reason": reason,
        },
    )

    if deny_now:
        pretool_deny(
            f"CRAFTFLOW plugin hook blocked a Bash command (reason: {reason}). "
            "If this is intentional, run it manually outside the agent "
            "session."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
