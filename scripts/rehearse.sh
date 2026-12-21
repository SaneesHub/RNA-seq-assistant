#!/usr/bin/env bash
# Verify an isolated lock change and restore the previous environment.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
base=$(git rev-parse HEAD)
before=$(sha256sum uv.lock)
parent=$RNA_HOME
trial=$(mktemp -d "$parent/review-XXXXXXXX")
git clone --quiet --no-hardlinks . "$trial/repo"
export RNA_HOME="$trial/environment"
mkdir -p "$RNA_HOME"
ln -s "$parent/bin" "$RNA_HOME/bin"
ln -s "$parent/cache" "$RNA_HOME/cache"
cp "$parent/mermaid-11.17.2.tgz" "$RNA_HOME/"
(
    cd "$trial/repo"
    git switch --detach "$base"
    git switch -c review/m2-lock-test
    source scripts/env.sh
    uv sync --locked --group dev --group agents --group analysis
    uv pip freeze --python "$UV_PROJECT_ENVIRONMENT/bin/python" > "$trial/baseline.txt"
    grep '^iniconfig==' "$trial/baseline.txt"
    uv lock --upgrade-package iniconfig==2.1.0
    git diff --stat -- uv.lock
    test "$(sha256sum uv.lock)" != "$before"
    git add uv.lock
    git -c user.name=Codex -c user.email=codex@localhost commit -m "Exercise a test-only dependency change"
    uv sync --locked --group dev --group agents --group analysis
    uv pip freeze --python "$UV_PROJECT_ENVIRONMENT/bin/python" > "$trial/candidate.txt"
    grep '^iniconfig==2.1.0' "$trial/candidate.txt"
    bash scripts/check.sh
    git switch --detach "$base"
    uv sync --offline --locked --group dev --group agents --group analysis
    uv pip freeze --python "$UV_PROJECT_ENVIRONMENT/bin/python" > "$trial/restored.txt"
    cmp "$trial/baseline.txt" "$trial/restored.txt"
    test "$(sha256sum uv.lock)" = "$before"
    bash scripts/check.sh
)
test "$(git rev-parse HEAD)" = "$base"
test "$(sha256sum uv.lock)" = "$before"
echo "Rollback passed. Baseline $base unchanged. Evidence in $trial."
