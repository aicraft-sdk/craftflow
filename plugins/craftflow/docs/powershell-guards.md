# PowerShell and the command guards

Claude Code on Windows can offer a `PowerShell` tool instead of `Bash`. Craftflow's command guards were written for Bash,
so a PowerShell call is checked by translating it to the POSIX shape those guards already read, then running their normal
checks on the translation. Every rule, and every rule added later, covers both shells without a second rule set.

## How it works

- `scripts/craftflow_powershell.py` (with `craftflow_powershell_lex.py`) is pure and stdlib-only. `translate(command)` returns
  the POSIX-shaped command, or `None` when the PowerShell text cannot be parsed.
- `craftflow_host_payload.normalize()` calls it only for a `PowerShell` payload, so the safe-shell guard, the Bash guard
  (traversal, `plan_commit`, clean-tree merge), the main pretooluse guard's Bash branch (protected writes, big output), the
  QA guard, the triage guard and the Jev risk gate all see a `Bash` payload. `host_tool_name` keeps `PowerShell`, and a deny
  reason ends with a note that the call was a PowerShell command checked as its translation. A Bash call never imports the
  translator, and `craftflow_host_payload` still imports only `json`, `os` and `sys`.
- `hooks/hooks.json` lists `PowerShell` in the matchers of those guards. Cursor has no `PowerShell` tool, so its
  `hooks.json` is unchanged.

## What it translates

| PowerShell | Becomes |
|---|---|
| `Remove-Item` / `rm` / `del` / `rd` ... with `-Recurse` `-Force` | `rm -r -f <paths>` (`rd /s /q` too) |
| `Copy-Item`, `Move-Item`, `Rename-Item`, `New-Item`, `md` | `cp`, `mv`, `mv`, `touch` or `mkdir -p` |
| `Set-Content`, `Add-Content`, `Out-File`, `Clear-Content` | `: <value> > path` (`>>` to append) |
| `Get-Content`, `Get-ChildItem`, `Select-String`, `Write-Output`, `Set-Location` | `cat`/`head`/`tail`, `ls`, `grep`, `echo`, `cd` |
| `$x = value`, `$env:N = value`, `& 'exe' args` | `x=value`, `N=value`, `exe args` |
| `git`, `npm`, `node`, `python`... | unchanged (`.exe` and directories dropped) |
| any other Verb-Noun with a write verb (Set, New, Remove, Install, Invoke, ...) | `touch <targets>`, so the read-only phases deny it |
| `iex`, `& $x`, `-EncodedCommand`, `[scriptblock]::Create`, `Start-Process` with arguments, unsafe `[Type]::Method()` | `"$PS_DYNAMIC"` plus `touch "$PS_DYNAMIC"`: the safe-shell guard refuses a command it cannot name, and QA/triage refuse the write |
| text that does not parse (unbalanced quote or bracket) | `ps-unparseable '`, which no Bash guard can parse either, so each applies its own policy for unparseable input |

Windows paths become POSIX ones: `C:\` is `/`, `\` between path characters is `/`, `$HOME` and `$env:USERPROFILE` are `~`.
`(..)`, `$(..)` and `{..}` groups are translated and kept as `$(..)`, so commands inside a `ForEach-Object { ... }` are checked.

## Known gaps

- It reads commands, not intent: only the verbs, aliases and parameters in the table are modelled. Any other cmdlet is checked
  by its verb alone (write verbs deny in read-only phases; the rest pass), and its arguments are not read as paths.
- Data flow is not followed: `$p = 'C:\'; Remove-Item -Recurse -Force $p` stays a variable target, as `p=/; rm -rf $p` does in Bash.
- Nothing inside a `.ps1` script, a downloaded script, a module, a .NET method body or `Add-Type` source is read. `pwsh -File x.ps1`
  passes like `bash x.sh`.
- Only `.Invoke(`, `.Delete(`, `.Create*(`, `.Start(`, `.Run(`, `.Kill(`, `.Save(` and similar method calls, and static calls on types outside a
  small safe list, count as dynamic; a false deny is possible for a collection's `.Remove(...)`-style methods that look like them.
  Text inside `'..'` strings, `@'..'@` here-strings and `".."` strings without `$(..)` is data, so Python such as
  `subprocess.run(` passed to `python -c` does not count. Comments, here-strings and their quotes inside a `{ }` block are
  skipped when the block is matched. `foreach(`, `if(` and `function f($a){` need no space before the bracket.
- `[IO.File]::` (or `[System.IO.File]::`) `ReadAll*`, `WriteAll*`, `AppendAll*`, `Delete`, `Copy` and `Move` are read as
  `cat`, `: > path`, `: >> path`, `rm`, `cp` and `mv` on their path arguments; other `[IO.File]` methods stay dynamic.
- Rules that exist only for Bash do not exist here: the Bash guard does not deny a redirect that leaves the project, so
  `Out-File ..\..\x` is allowed too. `rm -rf ~` is denied by the traversal guard, not by safe-shell (which denies only the
  filesystem root); `$HOME` is translated to `~` so it is treated alike.
- Windows-only things with no POSIX twin pass as unknown commands: registry (`HKLM:`), services, `wsl ...`, `sc.exe`, `reg`, `schtasks`,
  `Stop-Computer` (a write verb, so QA/triage deny it, but safe-shell does not).
- `cmd /c` is read only for the commands above (`rd`, `del`, `copy`...); cmd syntax such as `&`, `^` and `%VAR%` is not.
- Aliases are matched by name, not by what the host resolves: a user-defined alias or function that shadows `rm` is read as `rm`.

Tests: `tests/fixtures/test_craftflow_powershell.py` (the translator) and `tests/fixtures/test_craftflow_powershell_guards.py`
(each guard, a false-deny set of real Windows commands, the hooks.json matchers).
