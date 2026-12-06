#!/usr/bin/env bash
# Установка Docker Engine + compose plugin на Ubuntu/Debian.
#
# Запуск (на сервере, из корня проекта):
#   sudo bash scripts/vps_install.sh
#
# Скрипт идемпотентен: если Docker уже установлен, он ничего не ломает
# и только проверяет версии.

set -Eeuo pipefail

log() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

# --- root / sudo -------------------------------------------------------------
if [[ ${EUID} -ne 0 ]]; then
    warn "Нужны права root, перезапускаю через sudo..."
    exec sudo -E bash "$0" "$@"
fi

# --- проверка ОС -------------------------------------------------------------
[[ -r /etc/os-release ]] || die "Не найден /etc/os-release: это не Linux-дистрибутив с apt."
# shellcheck disable=SC1091
. /etc/os-release
case "${ID:-}" in
    ubuntu|debian) ;;
    *) die "Поддерживаются Ubuntu и Debian (обнаружено: ${PRETTY_NAME:-неизвестно})." ;;
esac
case "${VERSION_ID:-0}" in
    2[0-9].*|1[0-9].*) ;;
    *) warn "Необычная версия ${VERSION_ID:-?}; продолжаю, но проверьте поддержку Docker." ;;
esac
log "Система: ${PRETTY_NAME} ($(uname -m))"

# --- Docker уже установлен? --------------------------------------------------
docker_ok() {
    command -v docker >/dev/null 2>&1 \
        && docker compose version >/dev/null 2>&1
}

if docker_ok; then
    log "Docker уже установлен: $(docker --version)"
    log "Compose: $(docker compose version --short 2>/dev/null || docker compose version)"
else
    log "Обновляю список пакетов и ставлю зависимости..."
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -y
    apt-get install -y --no-install-recommends ca-certificates curl gnupg

    log "Добавляю официальный репозиторий Docker..."
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL "https://download.docker.com/linux/${ID}/gpg" \
        -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    CODENAME="${VERSION_CODENAME:-${UBUNTU_CODENAME:-}}"
    [[ -n "${CODENAME}" ]] || die "Не удалось определить кодовое имя релиза (VERSION_CODENAME)."
    printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/%s %s stable\n' \
        "$(dpkg --print-architecture)" "${ID}" "${CODENAME}" \
        > /etc/apt/sources.list.d/docker.list

    apt-get update -y
    log "Устанавливаю docker-ce, containerd и compose plugin..."
    apt-get install -y --no-install-recommends \
        docker-ce docker-ce-cli containerd.io \
        docker-buildx-plugin docker-compose-plugin

    docker_ok || die "Docker установился, но 'docker compose' не работает."
fi

# --- автозапуск службы -------------------------------------------------------
log "Включаю автозапуск Docker при загрузке сервера..."
systemctl enable --now docker >/dev/null 2>&1 || warn "systemctl недоступен (контейнер?)"

# --- доступ без sudo --------------------------------------------------------
TARGET_USER="${SUDO_USER:-}"
if [[ -n "${TARGET_USER}" && "${TARGET_USER}" != "root" ]]; then
    if id -nG "${TARGET_USER}" | tr ' ' '\n' | grep -qx docker; then
        log "Пользователь ${TARGET_USER} уже в группе docker."
    else
        usermod -aG docker "${TARGET_USER}"
        warn "Пользователь ${TARGET_USER} добавлен в группу docker."
        warn "Чтобы обойтись без sudo, перезайдите по SSH (exit и снова ssh)."
    fi
fi

# --- проверка движка --------------------------------------------------------
log "Проверяю, что демон Docker отвечает..."
docker info --format 'Docker {{.ServerVersion}}, драйвер {{.Driver}}' \
    || die "Демон Docker не отвечает. Проверьте: systemctl status docker"

# --- свободное место --------------------------------------------------------
AVAIL_GB=$(df -BG --output=avail /var/lib/docker 2>/dev/null | tail -n1 | tr -dc '0-9' || true)
if [[ -n "${AVAIL_GB}" && "${AVAIL_GB}" -lt 3 ]]; then
    warn "На /var/lib/docker свободно всего ${AVAIL_GB} ГБ — для образа и логов лучше ≥3 ГБ."
fi

log "Готово."
cat <<'EOF'

Дальше:
  1) cd <каталог проекта>
  2) cp .env.example .env && nano .env      # вписать BOT_TOKEN и ADMIN_IDS
  3) bash scripts/vps_deploy.sh             # сборка, запуск и проверка логов

Если вы добавляли пользователя в группу docker — перезайдите по SSH,
иначе docker будет требовать sudo.
EOF
