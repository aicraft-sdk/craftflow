### DIRECT lane

The DIRECT lane runs a small, clear BUILD or DEBUG request inline, the way a plain session would, and keeps only the checks that catch real defects: fresh test evidence and the staged-files check. It creates no workflow artifact, no `TaskCreate`, no phase graph, no agents and no Memory Update.

### DIRECT entry (all must hold)

1. Routing chose BUILD or DEBUG, and the fast-path risk-keyword scan matched nothing.
2. The request names one behavior to add or one defect to fix, and the change fits in about three source files plus their tests. Not DIRECT: a request that lists several features, flags or commands, adds a new mode, parser, REPL, module or file layout, rewrites, splits or restructures existing code, or changes several layers (for example core, facade and CLI) at once. Resume test: someone could pick the work up from the request plus `git diff` alone, with no plan or notes.
3. No plan, design, review, research or full chain is asked for, and no live workflow is being resumed.
4. The change does not touch dependencies, CI, build or deploy config, migrations, or shared state files.

Any doubt: take the normal BUILD or DEBUG route.

### DIRECT procedure

1. Announce `-> DIRECT lane ({BUILD|DEBUG}, no risk signals)` and log it: `python3 {plugin_root}/scripts/craftflow_direct_lane.py log --workflow {BUILD|DEBUG} --outcome start`.
2. Read only the code the change needs. Write the failing test first: for DEBUG a test that reproduces the defect, for BUILD a test of the new behavior. Run it and see it fail for the right reason.
3. Make the smallest change that passes. Follow the repo's conventions; take test and build commands from the repo, never guess them.
4. Run the project's own test command and read the result. That fresh run is the completion evidence; never claim done without it.
5. Scope check: `python3 {plugin_root}/scripts/craftflow_direct_lane.py scope`. Exit 1 means the change outgrew the lane or touched a high-risk item (data, security, dependencies, delivery): escalate.
6. When the request or the repo's conventions call for a commit: stage the exact paths you changed (never `git add -A` or `.`), run `python3 {plugin_root}/scripts/craftflow_staged_files_check.py --planned <paths> --include-untracked`, unstage anything it reports, then commit.
7. Log the end: `craftflow_direct_lane.py log --workflow {BUILD|DEBUG} --outcome done`. Report what changed and the test evidence in a few lines.

### DIRECT escalation

Leave the lane for the normal route when the scope check fails, a risk keyword shows up in the code you touch, the tests still fail after two fix attempts, or the user asks for review or more rigor. Log it with `--outcome escalated --reason "<one line>"`, announce `-> {BUILD|DEBUG} workflow (escalated from DIRECT: <reason>)`, and start that workflow from its preparation step, keeping the work done so far.
