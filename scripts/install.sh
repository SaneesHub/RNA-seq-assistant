#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
if [[ $(uname -sm) != "Linux x86_64" ]]; then
    echo "Use Ubuntu x86_64 or WSL2 Ubuntu." >&2
    exit 2
fi
python3 -c 'import sys; sys.exit(0 if sys.version.split()[0]==open(".python-version").read().strip() else "Expected Python from .python-version. See README.md.")'
mkdir -p "$RNA_HOME/bin"
if [[ ! -x "$RNA_HOME/bin/uv" ]] || [[ $("$RNA_HOME/bin/uv" --version) != "uv 0.8.22"* ]]; then
    python3 scripts/bootstrap_uv.py "$RNA_HOME/bin/uv"
fi
if [[ ${1:-} == --bootstrap-only ]]; then exit 0; fi
if [[ $# == 0 ]]; then set -- --all-groups; fi
uv sync --locked --python "$(cat .python-version)" --group agents --group analysis "$@"
rnaseq --help >/dev/null
echo "Ready. Run: source scripts/env.sh && rnaseq doctor"
