#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
mkdir -p .runtime
pytest -q -m heavy --junitxml=.runtime/heavy.xml
image=$(python -c 'import json; print(next(i["ref"] for i in json.load(open("locks/pilot.json"))["images"] if "/r-base_" in i["ref"]))')
docker run --rm --pull never --network none --read-only --tmpfs /tmp -i \
    --entrypoint Rscript "$image" - < scripts/snapshot.R > .runtime/r-observed.json
python -c 'import json; assert json.load(open(".runtime/r-observed.json")) == json.load(open("renv.lock")), "R environment drift"'
echo "R snapshot matches renv.lock."
python -c 'import langgraph.graph, chromadb, ollama, pandas, matplotlib, gseapy, seaborn, streamlit; print("Optional imports OK")'
