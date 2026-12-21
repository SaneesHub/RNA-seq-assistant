#!/usr/bin/env bash
# Keep study history separate, but include the whole installation in shared usage.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export RNA_HOME="$RNA_HOME/ui8-stand"
export RNA_UI8_STAND=1
if [[ -L "$RNA_HOME" ]]; then exit 1; fi
mkdir -p -m 700 "$RNA_HOME"
python scripts/ui8_seed.py
echo 'Стенд UI-8 · http://127.0.0.1:8518 · отдельная история. Для остановки нажмите Ctrl+C.'
exec streamlit run scripts/app.py --server.address 127.0.0.1 --server.headless true \
    --server.port 8518 --server.fileWatcherType none --browser.gatherUsageStats false
