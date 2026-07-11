#!/usr/bin/env bash
#
# Запуск бота с автоматическим созданием/активацией venv и установкой
# зависимостей. Использование:
#
#   ./run.sh
#
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

VENV_DIR=".venv"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if [ ! -d "$VENV_DIR" ]; then
    echo "[run.sh] Создаю виртуальное окружение в $VENV_DIR..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

REQS_HASH_FILE="$VENV_DIR/.requirements.sha256"
CURRENT_HASH="$(sha256sum requirements.txt | awk '{print $1}')"

if [ ! -f "$REQS_HASH_FILE" ] || [ "$(cat "$REQS_HASH_FILE")" != "$CURRENT_HASH" ]; then
    echo "[run.sh] Устанавливаю зависимости..."
    pip install --upgrade pip -q
    pip install -r requirements.txt -q
    echo "$CURRENT_HASH" > "$REQS_HASH_FILE"
fi

if [ ! -f ".env" ]; then
    echo "[run.sh] Не найден .env — копирую .env.example."
    echo "[run.sh] Заполни .env (TG_API_ID, TG_API_HASH, TG_PHONE, OPENROUTER_API_KEY) и запусти снова."
    cp .env.example .env
    exit 1
fi

echo "[run.sh] Запуск бота..."
exec python -m bot.main
