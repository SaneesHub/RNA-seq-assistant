#!/usr/bin/env bash
# From the checkout root. Use --install for the first download, then run offline.
set -euo pipefail
source scripts/env.sh
case "${1:-}" in
    "") mode=(--offline) ;;
    --install) mode=() ;;
    *) echo 'Usage: bash tests/ui1/run.sh [--install]' >&2; exit 2 ;;
esac
uv lock --check --offline
python - <<'PY'
import json
import os
from pathlib import Path
from rnaseq_assistant.doctor import inventory

checks = inventory(Path.cwd(), Path(os.environ["RNA_HOME"]), Path.home() / "pet-test-m0",
                   json.loads(Path("locks/pilot.json").read_text()), 500_000_000, True)
for check in checks:
    print(check.name, check.observed)
if not all(check.ok for check in checks):
    raise SystemExit("Insufficient or unknown storage for UI-1")
PY
overlay="$RNA_HOME/ui1-probe"
uv pip install "${mode[@]}" --target "$overlay" --require-hashes --no-deps \
    --only-binary=:all: -r tests/ui1/requirements.txt
PYTHONPATH="$overlay" python tests/ui1/export_probe.py
