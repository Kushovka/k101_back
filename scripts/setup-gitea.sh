#!/bin/bash
# ============================================
# Gitea Initial Setup
# ============================================
# Запускать ПОСЛЕ первого старта Gitea.
# Создаёт admin + двух разработчиков + организацию + репозиторий.
#
# Использование:
#   sudo bash scripts/setup-gitea.sh
# ============================================

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BLUE='\033[0;34m'
NC='\033[0m'

log()     { echo -e "${BLUE}[$(date +'%H:%M:%S')]${NC} $1"; }
success() { echo -e "${GREEN}✓${NC} $1"; }
warn()    { echo -e "${YELLOW}⚠${NC} $1"; }
error()   { echo -e "${RED}✗${NC} $1"; exit 1; }

SECRETS_FILE="/etc/k101/secrets"

# ============================================
# Параметры — задать перед запуском
# ============================================
GITEA_ADMIN_USER="${GITEA_ADMIN_USER:-gitadmin}"
GITEA_ADMIN_PASS="${GITEA_ADMIN_PASS:-}"        # ОБЯЗАТЕЛЬНО задать
GITEA_ADMIN_EMAIL="${GITEA_ADMIN_EMAIL:-}"       # ОБЯЗАТЕЛЬНО задать

DEV1_USER="${DEV1_USER:-dev1}"
DEV1_PASS="${DEV1_PASS:-}"                       # ОБЯЗАТЕЛЬНО задать
DEV1_EMAIL="${DEV1_EMAIL:-}"

DEV2_USER="${DEV2_USER:-dev2}"
DEV2_PASS="${DEV2_PASS:-}"
DEV2_EMAIL="${DEV2_EMAIL:-}"

ORG_NAME="${ORG_NAME:-k101}"
REPO_NAME="${REPO_NAME:-k101-backend}"

GITEA_CONTAINER="gitea"

# ============================================
# Проверки
# ============================================
echo ""
echo "============================================"
echo "  Gitea Initial Setup"
echo "============================================"
echo ""

if [ -z "$GITEA_ADMIN_PASS" ] || [ -z "$GITEA_ADMIN_EMAIL" ]; then
    warn "Не заданы GITEA_ADMIN_PASS и GITEA_ADMIN_EMAIL."
    echo ""
    echo "Задайте переменные перед запуском:"
    echo "  export GITEA_ADMIN_USER=gitadmin"
    echo "  export GITEA_ADMIN_PASS=strong_password"
    echo "  export GITEA_ADMIN_EMAIL=admin@yourdomain.com"
    echo "  export DEV1_USER=alice"
    echo "  export DEV1_PASS=alice_password"
    echo "  export DEV1_EMAIL=alice@yourdomain.com"
    echo "  export DEV2_USER=bob"
    echo "  export DEV2_PASS=bob_password"
    echo "  export DEV2_EMAIL=bob@yourdomain.com"
    echo "  export ORG_NAME=k101"
    echo "  export REPO_NAME=k101-backend"
    echo "  sudo -E bash scripts/setup-gitea.sh"
    exit 1
fi

# Проверить что Gitea запущена
if ! docker ps --format '{{.Names}}' | grep -q "^${GITEA_CONTAINER}$"; then
    error "Контейнер Gitea не запущен. Сначала: docker compose ... up -d gitea"
fi

log "Жду готовности Gitea..."
for i in $(seq 1 30); do
    if docker exec "$GITEA_CONTAINER" curl -sf http://localhost:3000/-/health > /dev/null 2>&1; then
        success "Gitea готова"
        break
    fi
    sleep 2
    if [ "$i" -eq 30 ]; then
        error "Gitea не ответила за 60 секунд"
    fi
done

# ============================================
# 1. Создать admin пользователя
# ============================================
log "Создаю admin пользователя: $GITEA_ADMIN_USER..."

docker exec "$GITEA_CONTAINER" gitea admin user create \
    --admin \
    --username "$GITEA_ADMIN_USER" \
    --password "$GITEA_ADMIN_PASS" \
    --email "$GITEA_ADMIN_EMAIL" \
    --must-change-password=false 2>/dev/null || warn "Admin уже существует (пропускаю)"

success "Admin: $GITEA_ADMIN_USER"

# ============================================
# 2. Создать разработчиков
# ============================================
if [ -n "$DEV1_USER" ] && [ -n "$DEV1_PASS" ] && [ -n "$DEV1_EMAIL" ]; then
    log "Создаю пользователя: $DEV1_USER..."
    docker exec "$GITEA_CONTAINER" gitea admin user create \
        --username "$DEV1_USER" \
        --password "$DEV1_PASS" \
        --email "$DEV1_EMAIL" \
        --must-change-password=false 2>/dev/null || warn "$DEV1_USER уже существует"
    success "Пользователь: $DEV1_USER"
fi

if [ -n "$DEV2_USER" ] && [ -n "$DEV2_PASS" ] && [ -n "$DEV2_EMAIL" ]; then
    log "Создаю пользователя: $DEV2_USER..."
    docker exec "$GITEA_CONTAINER" gitea admin user create \
        --username "$DEV2_USER" \
        --password "$DEV2_PASS" \
        --email "$DEV2_EMAIL" \
        --must-change-password=false 2>/dev/null || warn "$DEV2_USER уже существует"
    success "Пользователь: $DEV2_USER"
fi

# ============================================
# 3. Создать организацию через API
# ============================================
log "Создаю организацию: $ORG_NAME..."

HTTP_CODE=$(curl -sf -o /dev/null -w "%{http_code}" \
    -X POST "http://localhost:3000/api/v1/orgs" \
    -u "${GITEA_ADMIN_USER}:${GITEA_ADMIN_PASS}" \
    -H "Content-Type: application/json" \
    -d "{
        \"username\": \"${ORG_NAME}\",
        \"visibility\": \"private\",
        \"repo_admin_change_team_access\": true
    }" 2>/dev/null || echo "000")

if [ "$HTTP_CODE" = "201" ]; then
    success "Организация создана: $ORG_NAME"
elif [ "$HTTP_CODE" = "422" ]; then
    warn "Организация $ORG_NAME уже существует"
else
    warn "Не удалось создать организацию (код $HTTP_CODE) — создайте вручную через веб"
fi

# ============================================
# 4. Добавить разработчиков в организацию (команда Owners)
# ============================================
for dev_user in "$DEV1_USER" "$DEV2_USER"; do
    [ -z "$dev_user" ] && continue
    log "Добавляю $dev_user в $ORG_NAME/Owners..."
    curl -sf -o /dev/null \
        -X PUT "http://localhost:3000/api/v1/orgs/${ORG_NAME}/teams/Owners/members/${dev_user}" \
        -u "${GITEA_ADMIN_USER}:${GITEA_ADMIN_PASS}" 2>/dev/null || warn "Не удалось добавить $dev_user"
done

# ============================================
# 5. Создать репозиторий
# ============================================
log "Создаю репозиторий: $ORG_NAME/$REPO_NAME..."

HTTP_CODE=$(curl -sf -o /dev/null -w "%{http_code}" \
    -X POST "http://localhost:3000/api/v1/orgs/${ORG_NAME}/repos" \
    -u "${GITEA_ADMIN_USER}:${GITEA_ADMIN_PASS}" \
    -H "Content-Type: application/json" \
    -d "{
        \"name\": \"${REPO_NAME}\",
        \"private\": true,
        \"default_branch\": \"main\",
        \"auto_init\": false
    }" 2>/dev/null || echo "000")

if [ "$HTTP_CODE" = "201" ]; then
    success "Репозиторий создан: $ORG_NAME/$REPO_NAME"
elif [ "$HTTP_CODE" = "409" ]; then
    warn "Репозиторий уже существует"
else
    warn "Не удалось создать репозиторий (код $HTTP_CODE)"
fi

# ============================================
# 6. Добавить секреты Gitea в /etc/k101/secrets
# ============================================
log "Генерирую секреты для Gitea..."

GITEA_SECRET_KEY=$(openssl rand -base64 32 | tr -dc 'a-zA-Z0-9' | head -c 64)
GITEA_INTERNAL_TOKEN=$(openssl rand -base64 32 | tr -dc 'a-zA-Z0-9' | head -c 64)

if [ -f "$SECRETS_FILE" ]; then
    # Добавить если ещё нет
    if ! grep -q "GITEA_SECRET_KEY" "$SECRETS_FILE"; then
        echo "" >> "$SECRETS_FILE"
        echo "# Gitea" >> "$SECRETS_FILE"
        echo "GITEA_SECRET_KEY=$GITEA_SECRET_KEY" >> "$SECRETS_FILE"
        echo "GITEA_INTERNAL_TOKEN=$GITEA_INTERNAL_TOKEN" >> "$SECRETS_FILE"
        success "Секреты Gitea добавлены в $SECRETS_FILE"
    else
        warn "Секреты Gitea уже есть в $SECRETS_FILE"
    fi
else
    warn "$SECRETS_FILE не найден — добавьте секреты вручную:"
    echo "  GITEA_SECRET_KEY=$GITEA_SECRET_KEY"
    echo "  GITEA_INTERNAL_TOKEN=$GITEA_INTERNAL_TOKEN"
fi

# ============================================
# Итог
# ============================================
SERVER_DOMAIN=$(grep "^SERVER_DOMAIN=" "$SECRETS_FILE" 2>/dev/null | cut -d= -f2 || echo "yourdomain.com")

echo ""
echo "============================================"
success "Gitea настроена!"
echo "============================================"
echo ""
echo "Веб-интерфейс:  https://git.${SERVER_DOMAIN}"
echo "Admin:          $GITEA_ADMIN_USER"
echo ""
echo "Git remote (HTTPS):"
echo "  git remote add origin https://git.${SERVER_DOMAIN}/${ORG_NAME}/${REPO_NAME}.git"
echo ""
echo "Git remote (SSH — рекомендуется):"
echo "  git remote add origin ssh://git@${SERVER_DOMAIN}:2222/${ORG_NAME}/${REPO_NAME}.git"
echo ""
echo "Перенести текущий репозиторий:"
echo "  cd /opt/k101"
echo "  git remote set-url origin ssh://git@${SERVER_DOMAIN}:2222/${ORG_NAME}/${REPO_NAME}.git"
echo "  git push --all"
echo "  git push --tags"
echo ""
echo "DNS запись нужна: git.${SERVER_DOMAIN} → IP сервера"
echo "Порт 2222 должен быть открыт в firewall для SSH push"
echo ""
warn "Не забудь перезапустить Gitea после добавления секретов:"
echo "  docker compose -f docker-compose.production.yaml -f docker-compose.gitea.yaml restart gitea"
echo ""
