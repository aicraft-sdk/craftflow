# Router rationale

Non-normative explanatory prose relocated out of the runtime router files by the context cut (SPEC-0034).
This file is not loaded at runtime. Each unit below is verbatim from `BASELINE_SHA` and has a row in
`router-policy-map.md` under Rationale. Normative text is never moved here.

## Future Third Router (Note, Not a Current Abstraction)

[NOTE — documentation only, no code implied by this section]: today there are exactly 2
routers (`craftflow-router/SKILL.md` for Claude Code, `cursor-router/SKILL.md` for Cursor),
and this file plus each binding doc's own host-specific sections already avoid scattering
per-host conditionals across call sites. Building a shared "runtime-adapter factory"
abstraction now would be speculative — there is no third runtime to abstract for. If a third
runtime/router is ever added, the recommended shape is a single factory function that picks
the correct tool name/example syntax per runtime (one function, one switch point) rather than
`if (runtime === ...)` conditionals scattered across binding docs — see
`docs/research/2026-08-29-agent-teams-ai-borrowable-ideas.md` idea #5 (pattern source:
agent-teams-ai's `memberMessagingProtocol.js`) for the full rationale. Revisit this note, not
the router split itself, when that day comes.

## skills/_shared/router-protocol.md#Explicit Dispatcher (Phase-to-Agent Table)

(Host-specific: this table states WHICH agent role handles each phase — the routing intent
itself, shared across hosts. HOW each host turns an agent role into something invocable is
host-specific and stays in each binding doc: Claude Code resolves these via `Task()`/
`TaskCreate()` against registered subagent types using the `craftflow:` name directly;
Cursor's `Task` tool cannot select custom subagent types by name at all, so
`cursor-router/SKILL.md`'s `## Agent File Paths` maps each role to a literal
`.md` file path instead. See each binding doc's own section for its resolution mechanics.
`craftflow-router/SKILL.md` also keeps its own short trailing note on `skill-author` not
being a `kind:remfix` origin inline, since it cross-references that file's own `## 6.`
section numbering.)


## Cursor router preamble history (moved from cursor-router/SKILL.md)

**Why this changed:** Cursor 2.4 (Jan 22, 2026) introduced a real `Task` tool for
subagent dispatch. A CLI-specific bug meant it was not actually usable in headless
`cursor-agent -p` mode (the exact invocation craftflow uses) until Cursor's own fix
landed (~March 2026). This session verified, live, against the real `cursor-agent -p
--mode plan --trust` invocation craftflow uses, that `Task` now works correctly: it is
present in the tool list, two ad-hoc `Task` calls in the same message produced two
independent, correctly-isolated results with no cross-visibility between their prompts,
and `generalPurpose` is the only dispatchable ad-hoc `subagent_type` (custom names under
`.cursor/agents/*.md` are not selectable via `Task`, even though they work for the
interactive `/name` chat shortcut). A future reader should not assume this section is
speculative and revert the file to inline role-play — it is based on live, corroborated
verification, not documentation alone.

**Hook-based write-guard enforcement is separate from this router file, and is per-project.**
This file drives Cursor's *agent-behavior/routing* side (the always-on MDC rule dispatching
here) — it does not by itself make Cursor *enforce* `craftflow_pretooluse_guard.py` /
`craftflow_pretooluse_bash_guard.py` / `craftflow_safe_shell_guard.py` the way Claude Code's own
`hooks/hooks.json` does. That enforcement requires `../../install-cursor.sh` to have generated a
resolved `.cursor/hooks.json` **inside the specific project** you're working in (confirmed live:
Cursor merges `~/.cursor/hooks.json` with each open workspace folder's own `.cursor/hooks.json`
additively — it never lets one source override another — so this coexists safely with any other
tool already using the global file). Before `install-cursor.sh` gained this step
(2026-08-18), the shipped `../hooks.json` template was never actually installed anywhere Cursor
reads, AND its commands referenced a `${CURSOR_PLUGIN_ROOT}` shell variable that Cursor only
resolves for hooks loaded via its own native "claude-plugin" source (auto-imported Claude Code
plugin manifests, gated behind `thirdPartyExtensibilityEnabled`) — NOT for a project-local
`.cursor/hooks.json` like the one `install-cursor.sh` writes, which gets no placeholder
substitution at all. Both bugs together meant Cursor sessions got craftflow's routing but never
its write-guard enforcement via this path, silently. (Open question, not yet confirmed either
way: whether `thirdPartyExtensibilityEnabled`'s native import already covers craftflow without
any per-project step — if you have that setting on and want to check, look for craftflow's
scripts appearing as `"claude-plugin"`-sourced hooks in Cursor's own hooks debug view before
assuming this project-local step is redundant.) If a Cursor session in a given project reports
allowing a write this router's own BUILD worktree/confinement rules should have denied, check
whether `.cursor/hooks.json` exists in that project's root and contains
`craftflow_cursor_adapter.py` entries — if not, re-run `install-cursor.sh` from a local checkout
with that project as the current directory.
