#!/usr/bin/env bash
# Verify one healthy pilot and four controlled preflight failures.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
mkdir -p .runtime/cases
rnaseq doctor --deep --json > .runtime/cases/healthy.json
expect_block() {
    local expected=$1
    shift
    local output=".runtime/cases/$expected.json"
    local status=0
    "$@" > "$output" || status=$?
    test "$status" -eq 1
    python - "$expected" "$output" <<'PY'
import json
import sys
with open(sys.argv[2]) as stream:
    report = json.load(stream)
assert not report["ok"]
assert any(c["name"] == sys.argv[1] and not c["ok"] and c["remedy"]
           for c in report["checks"])
print("Expected failure confirmed:", sys.argv[1])
PY
}
quota=$(python -c 'from rnaseq_assistant.doctor import project_quota; print(project_quota())')
expect_block quota rnaseq doctor --extra-bytes "$quota" --json
expect_block docker env -u DOCKER_CONTEXT DOCKER_HOST=unix:///nonexistent-m2.sock rnaseq doctor --json
expect_block nf-schema-2.7.3 rnaseq doctor --pilot .runtime/cases/missing-pilot --json
mock=$(mktemp -d "$RNA_HOME/mock-version-XXXXXX")
printf '%s\n' '#!/bin/sh' 'echo "prefetch : 0.0.0"' > "$mock/prefetch"
chmod 700 "$mock/prefetch"
expect_block prefetch env PATH="$mock:$PATH" rnaseq doctor --json
