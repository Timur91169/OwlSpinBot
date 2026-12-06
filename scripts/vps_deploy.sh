#!/usr/bin/env bash
# Сборка и запуск бота в Docker + проверка, что он действительно работает.
#
# Запуск из корня проекта:
#   bash scripts/vps_deploy.sh              # собрать и запустить
#   bash scripts/vps_deploy.sh --no-build   # только перезапустить (без пересборки)
#   bash scripts/vps_deploy.sh --logs       # после проверки показать логи
#
# Код возврата 0 — контейнер работает и в логах нет фатальных ошибок.

set -Eeuo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

BUILD=1
SHOW_LOGS=0
for arg in "$@"; do
    case "${arg}" in
        --no-build) BUILD=0 ;;
        --logs) SHOW_LOGS=1 ;;
        -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
        *) echo "Неизвестный аргумент: ${arg}" >&2; exit 2 ;;
    esac
done

SERVICE="bot"
CONTAINER="owlspinbot"
WAIT_SECONDS=180
LOG_TAIL=200

log() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

# --- 1. Docker ---------------------------------------------------------------
command -v docker >/dev/null 2>&1 \
    || die "Docker не найден. Сначала: sudo bash scripts/vps_install.sh"
docker compose version >/dev/null 2>&1 \
    || die "Нет 'docker compose' (плагин compose). Установите: sudo bash scripts/vps_install.sh"
docker info >/dev/null 2>&1 \
    || die "Нет доступа к демону Docker. Запустите через sudo или добавьте себя в группу docker."
log "Docker: $(docker --version | cut -d, -f1), compose: $(docker compose version --short 2>/dev/null || echo ok)"

# --- 2. .env -----------------------------------------------------------------
if [[ ! -f .env ]]; then
    if [[ -f .env.example ]]; then
        cp .env.example .env
        chmod 600 .env
        die "Создан .env из шаблона. Впишите BOT_TOKEN и ADMIN_IDS:
    nano .env
затем повторите: bash scripts/vps_deploy.sh"
    fi
    die "Нет файла .env (и .env.example тоже)."
fi

PERMS=$(stat -c '%a' .env 2>/dev/null || echo "?")
if [[ "${PERMS}" != "600" && "${PERMS}" != "400" ]]; then
    chmod 600 .env
    warn "Права на .env были ${PERMS}; выставил 600 (токен не должен читаться другими)."
fi

# Токен проверяем по формату, не печатая его.
TOKEN_LINE=$(grep -E '^[[:space:]]*BOT_TOKEN=' .env | tail -n1 || true)
[[ -n "${TOKEN_LINE}" ]] || die "В .env нет строки BOT_TOKEN=..."
TOKEN_VALUE="${TOKEN_LINE#*=}"
TOKEN_VALUE="${TOKEN_VALUE%\"}"; TOKEN_VALUE="${TOKEN_VALUE#\"}"
TOKEN_VALUE="${TOKEN_VALUE%\'}"; TOKEN_VALUE="${TOKEN_VALUE#\'}"
TOKEN_VALUE="$(printf '%s' "${TOKEN_VALUE}" | tr -d '[:space:]')"

if [[ -z "${TOKEN_VALUE}" || "${TOKEN_VALUE}" == *"Example"* || "${TOKEN_VALUE}" == "123456789:AA"* ]]; then
    die "BOT_TOKEN всё ещё шаблонный. Получите токен у @BotFather и впишите в .env (nano .env)."
fi
if ! printf '%s' "${TOKEN_VALUE}" | grep -Eq '^[0-9]{5,}:[A-Za-z0-9_-]{30,}$'; then
    die "BOT_TOKEN не похож на настоящий (ожидается 123456789:AA...). Проверьте .env."
fi
unset TOKEN_LINE TOKEN_VALUE
log ".env на месте, BOT_TOKEN по формату корректен"

# --- 3. Сборка и запуск ------------------------------------------------------
if [[ ${BUILD} -eq 1 ]]; then
    log "Собираю образ и запускаю контейнер (первый раз это 1-3 минуты)..."
    docker compose up -d --build --remove-orphans
else
    log "Перезапускаю без пересборки..."
    docker compose up -d --remove-orphans
fi

# --- 4. Ждём запуска ---------------------------------------------------------
log "Жду запуска бота (до ${WAIT_SECONDS}s)..."
DEADLINE=$((SECONDS + WAIT_SECONDS))
STATE=""
while (( SECONDS < DEADLINE )); do
    STATE=$(docker inspect -f '{{.State.Status}}' "${CONTAINER}" 2>/dev/null || echo "missing")
    if [[ "${STATE}" == "running" ]]; then
        break
    fi
    sleep 2
done
[[ "${STATE}" == "running" ]] || {
    warn "Контейнер в состоянии '${STATE}'. Последние логи:"
    docker compose logs --no-color --tail=60 || true
    die "Контейнер не запустился."
}

# Ждём маркер старта polling в логах.
STARTED=0
while (( SECONDS < DEADLINE )); do
    LOGS=$(docker compose logs --no-color "${SERVICE}" 2>&1 || true)
    if grep -qE 'Run polling|Бот запущен' <<<"${LOGS}"; then
        STARTED=1
        break
    fi
    if grep -qE 'Traceback \(most recent call last\)|TelegramUnauthorizedError|TelegramConflictError|InvalidToken' <<<"${LOGS}"; then
        break
    fi
    sleep 3
done

# --- 5. Проверки -------------------------------------------------------------
FAIL=0
if [[ ${STARTED} -eq 1 ]]; then
    log "Бот вышел на polling"
else
    warn "Маркер старта в логах не найден за ${WAIT_SECONDS}s"
    FAIL=1
fi

RESTART_POLICY=$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "${CONTAINER}" 2>/dev/null || echo "?")
if [[ "${RESTART_POLICY}" == "always" ]]; then
    log "Политика перезапуска: always"
else
    warn "Политика перезапуска '${RESTART_POLICY}' — ожидалась always (проверьте docker-compose.yml)"
    FAIL=1
fi

RECENT_LOGS=$(docker compose logs --no-color --tail="${LOG_TAIL}" "${SERVICE}" 2>&1 || true)
if grep -qE 'Traceback \(most recent call last\)|TelegramUnauthorizedError|TelegramConflictError|InvalidToken' <<<"${RECENT_LOGS}"; then
    warn "В логах есть фатальные ошибки:"
    grep -nE 'Traceback \(most recent call last\)|TelegramUnauthorizedError|TelegramConflictError|InvalidToken' \
        <<<"${RECENT_LOGS}" | tail -n 20
    FAIL=1
fi
if grep -qE '^.*\bERROR\b' <<<"${RECENT_LOGS}"; then
    ERR_COUNT=$(grep -cE '^.*\bERROR\b' <<<"${RECENT_LOGS}" || true)
    warn "В последних ${LOG_TAIL} строках ${ERR_COUNT} с ошибками (ERROR). Это не всегда смертельно, но посмотрите:"
    grep -E '^.*\bERROR\b' <<<"${RECENT_LOGS}" | tail -n 5
fi

# Данные: том должен быть подключён, иначе база исчезнет при пересборке.
MOUNTS=$(docker inspect -f '{{range .Mounts}}{{.Destination}} {{end}}' "${CONTAINER}" 2>/dev/null || true)
if grep -q '/app/data' <<<"${MOUNTS}"; then
    log "Том с базой подключён: /app/data"
else
    warn "Том /app/data не подключён — база не переживёт пересборку!"
    FAIL=1
fi

# --- 6. Итог -----------------------------------------------------------------
echo
if [[ ${FAIL} -eq 0 ]]; then
    log "Готово: контейнер работает, логи чистые."
else
    warn "Есть проблемы — смотрите блоки выше."
fi

docker compose ps
echo
echo "Проверить вручную:"
echo "  docker compose logs -f --tail=100     # живые логи"
echo "  docker compose ps                     # состояние"
echo "  docker compose restart                # после правки .env"
echo "  docker compose down                   # остановить"

if [[ ${SHOW_LOGS} -eq 1 ]]; then
    echo
    docker compose logs --no-color --tail=80 "${SERVICE}"
fi

exit "${FAIL}"
