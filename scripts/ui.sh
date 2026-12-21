#!/usr/bin/env bash
# Run only the local UI. No automatic installs, downloads or pipeline launches.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
ui="$UV_PROJECT_ENVIRONMENT/bin/streamlit"
if [[ ! -x "$ui" ]]; then
    echo "Панель не установлена. Откройте раздел «Установка в Ubuntu» в README.md."
    exit 1
fi
if [[ ${1:-} == --check ]]; then
    "$ui" version
    test -r scripts/app.py && test -r M4-results/pilot/report.render.json
    exit $?
fi
echo "Когда появится адрес, откройте его в браузере. Оставьте это окно открытым."
echo "Для остановки панели нажмите Ctrl+C."
exec "$ui" run scripts/app.py --server.address 127.0.0.1 --server.headless true \
    --server.port 8501 --browser.gatherUsageStats false
