#!/usr/bin/env bash
# Start a single short-lived loopback server using only the verified project weights.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
image=$(python -c 'import json; print(next(x["ref"] for x in json.load(open("locks/pilot.json"))["images"] if x["tag"].startswith("ollama/")))')
volume=pet-test-m0-qwen-models-01
docker volume inspect "$volume" >/dev/null
cid=$(docker run --rm -d --pull never --cpus=4 --memory=4g -p 127.0.0.1::11434 \
    -e OLLAMA_MODELS=/weights/models -e OLLAMA_NOPRUNE=1 -e OLLAMA_NO_CLOUD=1 \
    -v "$volume:/weights:ro" "$image")
trap 'docker stop "$cid" >/dev/null' EXIT
RNA_OLLAMA_PORT=$(docker port "$cid" 11434/tcp | head -1 | cut -d: -f2)
export RNA_OLLAMA_PORT
for attempt in {1..20}; do
    if curl --silent --fail --noproxy '*' "http://127.0.0.1:$RNA_OLLAMA_PORT/api/tags" >/dev/null; then
        "$@"
        exit 0
    fi
    sleep 1
done
echo 'Loopback Ollama unavailable' >&2
exit 1
