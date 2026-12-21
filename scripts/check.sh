#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
mkdir -p .runtime
uv lock --check --offline
uv pip check --python "$UV_PROJECT_ENVIRONMENT/bin/python"
ruff format --check src scripts tests
ruff check src scripts tests
mypy src scripts
pytest -q -m 'not heavy' --junitxml=.runtime/fast.xml \
    --cov --cov-report=term-missing --cov-report=json:.runtime/coverage.json
python scripts/check_coverage.py
python scripts/manual.py
mkdocs build --strict
test -s site/mermaid.min.js
test "$(grep -c 'language-mermaid' site/docs/architecture/routes.html)" -eq 3
