#!/usr/bin/env bash
# ================================================================
# Radar Informacji
# Uruchomienie aplikacji Flask
# ================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# --- Wymagane zmienne środowiskowe (opcjonalne) ---
export PORT="${PORT:-5006}"
export FLASK_DEBUG="${FLASK_DEBUG:-0}"
export CONFIG_PATH="${CONFIG_PATH:-${SCRIPT_DIR}/config/config.json}"

# --- Cache wydań (app.py) ---
# Wydanie dnia jest niezmienne (poza wczoraj/dziś), więc cache'ujemy je,
# żeby nie odpytywać backendu przy każdej wizycie.
export RADAR_CACHE_DIR="${RADAR_CACHE_DIR:-${SCRIPT_DIR}/cache}"
export RADAR_CACHE_TTL_DAYS="${RADAR_CACHE_TTL_DAYS:-7}"      # wydania archiwalne
export RADAR_CACHE_FRESH_TTL="${RADAR_CACHE_FRESH_TTL:-900}"  # wczoraj/dziś (sek)
export RADAR_CACHE_EMPTY_TTL="${RADAR_CACHE_EMPTY_TTL:-600}"  # dzień bez wydania (sek)

# --- Sprawdź czy Flask jest zainstalowane ---
if ! python3 -m flask --version &>/dev/null; then
    echo "[INFO] Instalowanie zależności..."
    pip3 install --user -q flask requests
fi

# --- Wyświetl informację ---
echo "================================================="
echo " Radar Informacji"
echo "================================================="
echo " Port:       ${PORT}"
echo " Debug:      ${FLASK_DEBUG}"
echo " Config:     ${CONFIG_PATH}"
echo " Cache:      ${RADAR_CACHE_DIR}"
echo " URL:        http://localhost:${PORT}"
echo "================================================="
echo " Naciśnij Ctrl+C aby zakończyć"
echo "================================================="
echo ""

# --- Uruchom serwer ---
cd "$SCRIPT_DIR"
if [ "${FLASK_DEBUG}" = "1" ]; then
    # Tryb developerski: pojedynczy proces, auto-reload.
    exec python3 -m flask --app app run --host 0.0.0.0 --port "$PORT" --debug
else
    # Tryb produkcyjny.
    # - gthread: proxy głównie czeka na backend, więc wątki dają większą
    #   współbieżność niż same procesy.
    # - --timeout musi być większy niż RADAR_READ_TIMEOUT, inaczej gunicorn
    #   zabije workera, który jeszcze legalnie czeka na odpowiedź backendu.
    exec gunicorn -k gthread \
        -w "${GUNICORN_WORKERS:-4}" \
        --threads "${GUNICORN_THREADS:-8}" \
        --timeout "${GUNICORN_TIMEOUT:-120}" \
        --graceful-timeout 30 \
        --keep-alive 5 \
        -b "0.0.0.0:${PORT}" \
        app:app
fi
