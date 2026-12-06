#!/usr/bin/env bash
# Держит бота запущенным: перезапускает его после падения и сам готовит окружение.
# Использование: nohup bash scripts/keep_alive.sh >> bot.log 2>&1 &
set -u

cd "$(dirname "$0")/.." || exit 1

PYTHON="${PYTHON:-.venv/bin/python}"

# --- подготовка окружения ----------------------------------------------------
# Если .venv нет (новая копия проекта, восстановленная песочница, чистый сервер)
# — создаём его и ставим зависимости, иначе бот падает с ModuleNotFoundError.
if [ ! -x "$PYTHON" ]; then
    echo "$(date '+%F %T') | .venv не найден, создаю виртуальное окружение"
    if command -v python3 >/dev/null 2>&1 && python3 -m venv .venv >/dev/null 2>&1; then
        PYTHON=".venv/bin/python"
        if [ -f requirements.txt ]; then
            echo "$(date '+%F %T') | установка зависимостей (pip install -r requirements.txt)"
            if ! "$PYTHON" -m pip install -q -r requirements.txt; then
                echo "$(date '+%F %T') | не удалось установить зависимости, пробую системный python3"
                PYTHON="python3"
            fi
        fi
    else
        echo "$(date '+%F %T') | venv создать не удалось (нет python3-venv?), использую python3"
        PYTHON="python3"
    fi
fi

# --- проверка конфигурации ---------------------------------------------------
if [ ! -f .env ]; then
    echo "$(date '+%F %T') | ВНИМАНИЕ: нет файла .env — создайте его из .env.example и впишите BOT_TOKEN"
fi

# --- цикл перезапуска с контролем heartbeat -----------------------------------
# Бот раз в HEARTBEAT_SECONDS обновляет файл data/heartbeat. Если файл не
# обновлялся дольше STALL_TIMEOUT секунд, лонг-поллинг завис — убиваем
# и поднимаем заново (просто «живой PID» от зависания не спасает).
STALL_TIMEOUT="${STALL_TIMEOUT:-120}"
HEARTBEAT="data/heartbeat"

while true; do
    echo "$(date '+%F %T') | запуск: $PYTHON -m bot.main"
    mkdir -p "$(dirname "$HEARTBEAT")"
    touch "$HEARTBEAT"
    "$PYTHON" -m bot.main &
    child=$!

    stalled=0
    while kill -0 "$child" 2>/dev/null; do
        sleep 5
        [ -f "$HEARTBEAT" ] || continue
        hb=$(date -r "$HEARTBEAT" +%s 2>/dev/null) || continue
        age=$(( $(date +%s) - hb ))
        if [ "$age" -gt "$STALL_TIMEOUT" ]; then
            echo "$(date '+%F %T') | heartbeat не обновлялся ${age}с — процесс завис, перезапускаю"
            kill "$child" 2>/dev/null
            sleep 3
            kill -9 "$child" 2>/dev/null
            stalled=1
            break
        fi
    done

    wait "$child" 2>/dev/null
    code=$?
    if [ "$stalled" -eq 1 ]; then
        echo "$(date '+%F %T') | перезапуск зависшего бота"
    else
        echo "$(date '+%F %T') | бот завершился с кодом $code, перезапуск через 5 секунд"
        sleep 5
    fi
done
