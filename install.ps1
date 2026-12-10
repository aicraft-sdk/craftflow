# Craftflow one-line install for Claude Code and Grok Build on Windows PowerShell. No clone needed:
#
#   irm https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.ps1 | iex
#
# It downloads install.py and runs it with Python 3.9+, which Craftflow's hooks need anyway. To pass options, set
# them first, e.g. $env:CRAFTFLOW_DRY_RUN = "1" or $env:CRAFTFLOW_HOSTS = "grok". CRAFTFLOW_REF picks the tag or branch.
# Pre-release (dev) channel: $env:CRAFTFLOW_CHANNEL = "dev" first; set it to "stable" and run again to switch back.
$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$ref = if ($env:CRAFTFLOW_REF) { $env:CRAFTFLOW_REF } elseif ("$env:CRAFTFLOW_CHANNEL".Trim().ToLower() -eq "dev") { "dev" } else { "main" }
$url = "https://raw.githubusercontent.com/aicraft-sdk/craftflow/$ref/install.py"

# `python3` and `python` can be the Microsoft Store stub, which opens the Store instead of running: test each one.
$py = $null
foreach ($cand in @(@("py", "-3"), @("python"), @("python3"))) {
    $exe = $cand[0]
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    $rest = @($cand | Select-Object -Skip 1)
    try {
        & $exe @rest -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $py = $cand; break }
    } catch { }
}
if (-not $py) {
    Write-Error "Craftflow needs Python 3.9 or newer (install it from python.org and tick 'Add to PATH'), then run this again."
    exit 2
}

$local = if ($PSScriptRoot) { Join-Path $PSScriptRoot "install.py" } else { $null }
if ($local -and (Test-Path $local)) {
    $script = $local
} else {
    $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("craftflow-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $tmp | Out-Null
    $script = Join-Path $tmp "install.py"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $script
}
$exe = $py[0]
$rest = @($py | Select-Object -Skip 1)
& $exe @rest $script @args
exit $LASTEXITCODE
