#!/usr/bin/env bash
#
# Скрипт автоматического деплоя и запуска бота.
# Настраивает окружение, проверяет обновления зависимостей по хэшу и стартует проект.
#
#   ./run.sh
#
set -euo pipefail

# Переходим в директорию скрипта, чтобы пути не ломались при запуске из других папок
cd "$(dirname "${BASH_SOURCE[0]}")"

VENV_DIR=".venv"
PYTHON_BIN="${PYTHON_BIN:-python3}"

# Создаем venv, если его еще нет
if [ ! -d "$VENV_DIR" ]; then
    echo "[run.sh] Создаю виртуальное окружение в $VENV_DIR..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

# Активируем venv
# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

# Проверяем, менялся ли requirements.txt, чтобы не гонять pip install вхолостую
REQS_HASH_FILE="$VENV_DIR/.requirements.sha256"
CURRENT_HASH="$(sha256sum requirements.txt | awk '{print $1}')"

if [ ! -f "$REQS_HASH_FILE" ] || [ "$(cat "$REQS_HASH_FILE")" != "$CURRENT_HASH" ]; then
    echo "[run.sh] Устанавливаю/обновляю зависимости..."
    pip install --upgrade pip -q
    pip install -r requirements.txt -q
    echo "$CURRENT_HASH" > "$REQS_HASH_FILE"
fi

# Проверяем конфиг. Если .env нет, создаем шаблон и стопаем скрипт для настройки
if [ ! -f ".env" ]; then
    echo "[run.sh] Критическая ошибка: Не найден файл конфига .env!"
    echo "[run.sh] Скопировал .env.example -> .env. Настройте доступы перед следующим запуском."
    cp .env.example .env
    exit 1
fi

# Запускаем бота (exec заменяет процесс bash на python, экономя системные ресурсы)
echo "[run.sh] Запуск бота..."
exec python -m bot.main
