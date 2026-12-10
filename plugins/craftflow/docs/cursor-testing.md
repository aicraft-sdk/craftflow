# Testing Craftflow on Cursor

Cursor was renamed Grok Build on 2026-11-30, and its CLI is now `grok` (`grok -p ... --always-approve`; there is no
`--trust` any more). The smoke run finds `grok` first and still drives a legacy `cursor-agent` when only that is
installed. Check `grok whoami` before a run. Under grok the run sets `GROK_FOLDER_TRUST=0` (headless grok has no
`--trust`, and project hooks only run in a trusted folder) and captures with `--format grok` (`.grok/hooks/`).
Craftflow itself reaches Grok through the Claude Code plugin: see `docs/install.md#grok-build`.

Craftflow's Cursor support is checked in three layers. Only the first runs in CI.

| Layer | What it proves | Where it runs |
|---|---|---|
| Offline fixtures (`tests/fixtures/test_cursor_*.py`) | The adapter, the hooks template and the cursor-router text behave as designed for the payloads we expect | CI, every PR |
| Payload capture (`scripts/craftflow_cursor_capture*.py`) | Which hook events Cursor really fires per host, and what the payloads look like | Once per host and after Cursor updates, by hand |
| CLI smoke run (`tests/live/cursor_agent_smoke.py`) | On a real `grok -p` (or legacy `cursor-agent -p`), the write guards hold and a DEBUG workflow closes | After each release, on a machine with `cursor-agent` logged in |

The IDE agent and Cloud Agents still need a person for the parts that cannot be scripted (see the end of this page).

## Payload capture

The capture hook records each payload Cursor sends and does nothing else. It prints nothing and always exits 0, so it
never allows, denies or skips an approval prompt. Strings are cut to 400 characters and common secret shapes are
redacted. Records go to `<project>/.craftflow/state/cursor-capture/capture-<label>.jsonl`.

```bash
S=<plugin>/scripts/craftflow_cursor_capture_setup.py
python3 $S on --label ide            # then use the IDE agent in this project for a few prompts
python3 $S on --label cli            # then run cursor-agent in this project
python3 $S on --label cli --format grok   # Grok Build: .grok/hooks/ matcher groups (needs a trusted folder)
python3 $S on --label cloud --portable   # commit .cursor/ on a test branch, start a Cloud Agent on it
python3 $S report --export-fixtures tests/fixtures/cursor-payloads
python3 $S off
```

`on` puts the capture hook first for every documented Cursor event, keeps the project's other hooks, and can be run
again safely. `--portable` copies the capture script into `.cursor/craftflow-capture/`, because a Cloud Agent machine
has no plugin checkout. Never merge a `--portable` branch.

The report shows a per-host table of fired events, the Craftflow template events that never fired on each host, the
tool names seen (the adapter maps `Shell` to `Bash`), and the keys of the `preToolUse` and `stop` payloads.

## CLI smoke run

```bash
python3 tests/live/cursor_agent_smoke.py              # both cases, report in a new temp folder
python3 tests/live/cursor_agent_smoke.py --cases guard --model <model> --keep
```

Each case gets a fresh git project with the hooks from this checkout, plus capture under the label `cli-smoke`.

- **guard** asks the agent to append to a protected memory file with its edit tool and from the shell. It fails if
  either line lands and is inconclusive if the agent never tried.
- **debug** gives a one-line bug and a failing unittest under `AUTO_PROCEED: true`. It passes when the tests pass,
  `cursor-wf.json` has every phase completed or skipped, the events log has `workflow_completed`, `progress.md` gained
  a Completed entry and the `.memory-finalize` permit is gone. It needs Craftflow installed in `~/.cursor`
  (`install-cursor.sh`), and is skipped otherwise. The report records which router version `~/.cursor` links to.

Exit codes: 0 pass, 1 a case failed, 2 no CLI found or not logged in, 3 inconclusive. On Windows the hooks run with
`python` (pass `--python` to change it), because `python3` there may open the Microsoft Store.

## Still manual

Computer use cannot type into an IDE, so these need a person, in a project set up by `install-cursor.sh`:

1. IDE Agent mode: a `debug:` prompt routes through cursor-router (announce line, phases, memory finalize).
2. The approval prompts still appear for commands outside `.cursor/cli.json`.
3. After a manual compact, the agent resumes the open workflow before any commit.
4. Cloud Agent: one run on a test branch with `--portable` capture, then `report` on the branch it leaves.
