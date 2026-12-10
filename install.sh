#!/usr/bin/env bash
# Craftflow one-line install for Claude Code and Grok Build (macOS, Linux, Git Bash on Windows). No clone needed:
#
#   curl -fsSL https://raw.githubusercontent.com/aicraft-sdk/craftflow/main/install.sh | bash
#
# It fetches install.py next to this file (or from GitHub when piped) and runs it with Python 3.9+, which Craftflow's
# hooks need anyway. Arguments pass through, e.g. `| bash -s -- --dry-run` or `--hosts grok`. See install.py --help.
#
# Pre-release (dev) channel: `curl -fsSL .../install.sh | CRAFTFLOW_CHANNEL=dev bash`; CRAFTFLOW_CHANNEL=stable switches back.
#
# Environment: CRAFTFLOW_REF=<tag or branch> fetches install.py from that ref (default main, or dev on the dev channel).
# The other options (CRAFTFLOW_CHANNEL, CRAFTFLOW_HOSTS, CRAFTFLOW_DRY_RUN=1, CRAFTFLOW_KEEP_CURSOR=1, CRAFTFLOW_NO_ROUTER_BLOCK=1) are read by install.py.
set -euo pipefail
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8

channel="$(printf '%s' "${CRAFTFLOW_CHANNEL:-stable}" | tr '[:upper:]' '[:lower:]')"
default_ref=main
[ "$channel" = "dev" ] && default_ref=dev
ref="${CRAFTFLOW_REF:-$default_ref}"
url="https://raw.githubusercontent.com/aicraft-sdk/craftflow/${ref}/install.py"

py=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1 &&
     "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    py="$cand"; break
  fi
done
if [ -z "$py" ]; then
  echo "Craftflow needs Python 3.9 or newer on PATH (as python3). Install it, then run this again." >&2
  exit 2
fi

here=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [ -n "$here" ] && [ -f "$here/install.py" ]; then
  exec "$py" "$here/install.py" "$@"
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
if ! curl -fsSL "$url" -o "$tmp/install.py"; then
  echo "Could not download $url" >&2
  exit 1
fi
"$py" "$tmp/install.py" "$@"
