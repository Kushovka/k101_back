#!/bin/bash
# ============================================
# K101 Deploy Script
# ============================================
# Обновляет проект и перезапускает изменившиеся сервисы.
#
# Использование:
#   sudo bash scripts/deploy.sh                  # обычный деплой
#   sudo bash scripts/deploy.sh --force          # без проверки активных задач
#   sudo bash scripts/deploy.sh --rebuild-all    # пересобрать всё
#   sudo bash scripts/deploy.sh --no-backup      # без бэкапа БД
# ============================================

set -e

# ============================================
# Конфигурация
# ============================================
PROJECT_DIR="/opt/k101"
BACKUP_DIR="/opt/k101/backups/postgres"
COMPOSE="docker compose -f docker-compose.production.yaml -f docker-compose.gitea.yaml"
LOG_FILE="/var/log/k101/deploy.log"

# Параметры
FORCE=false
REBUILD_ALL=false
NO_BACKUP=false

for arg in "$@"; do
    case $arg in
        --force)       FORCE=true ;;
        --rebuild-all) REBUILD_ALL=true ;;
        --no-backup)   NO_BACKUP=true ;;
    esac
done

# ============================================
# Цвета и логирование
# ============================================
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BLUE='\033[0;34m'
NC='\033[0m'

mkdir -p "$(dirname $LOG_FILE)"

log()     { echo -e "${BLUE}[$(date +'%H:%M:%S')]${NC} $1" | tee -a "$LOG_FILE"; }
success() { echo -e "${GREEN}[$(date +'%H:%M:%S')] ✓${NC} $1" | tee -a "$LOG_FILE"; }
warn()    { echo -e "${YELLOW}[$(date +'%H:%M:%S')] ⚠${NC} $1" | tee -a "$LOG_FILE"; }
error()   { echo -e "${RED}[$(date +'%H:%M:%S')] ✗${NC} $1" | tee -a "$LOG_FILE"; exit 1; }

# ============================================
# Root check
# ============================================
if [ "$EUID" -ne 0 ]; then
    echo -e "${RED}Запустите от root: sudo bash scripts/deploy.sh${NC}"
    exit 1
fi

# ============================================
# Старт
# ============================================
echo "" | tee -a "$LOG_FILE"
echo "============================================" | tee -a "$LOG_FILE"
log "K101 Deploy — $(date +'%Y-%m-%d %H:%M:%S')"
echo "============================================" | tee -a "$LOG_FILE"

cd "$PROJECT_DIR"

# Проверить что секреты на месте
if [ ! -f /etc/k101/secrets ]; then
    error "/etc/k101/secrets не найден. Сначала запустите: sudo bash scripts/setup-secrets.sh"
fi

# ============================================
# 1. Git pull
# ============================================
log "Получаю изменения из git..."

OLD_COMMIT=$(git rev-parse HEAD)
git fetch origin production
git pull origin production
NEW_COMMIT=$(git rev-parse HEAD)

if [ "$OLD_COMMIT" = "$NEW_COMMIT" ]; then
    warn "Новых коммитов нет (HEAD: $NEW_COMMIT)"
    warn "Продолжаю — перезапущу сервисы"
else
    success "Обновлено: ${OLD_COMMIT:0:7} → ${NEW_COMMIT:0:7}"
    echo ""
    log "Изменённые файлы:"
    git diff --name-only "$OLD_COMMIT" "$NEW_COMMIT" | sed 's/^/  /' | tee -a "$LOG_FILE"
fi

# ============================================
# 2. Определить изменившиеся сервисы
# ============================================
if [ "$REBUILD_ALL" = true ]; then
    CHANGED_SERVICES="admin gateway parser web_api telegram_bot celery_worker_primary celery_worker_secondary web_api_proxy admin_proxy"
    log "Режим --rebuild-all: пересобираем всё"
elif [ "$OLD_COMMIT" = "$NEW_COMMIT" ]; then
    CHANGED_SERVICES=""
    log "Коммиты не изменились — только рестарт"
elif [ -f scripts/detect_changed_services.sh ]; then
    CHANGED_SERVICES=$(bash scripts/detect_changed_services.sh "$OLD_COMMIT" "$NEW_COMMIT" 2>/dev/null || echo "")
fi

# ============================================
# 3. Проверка активных задач Celery
# ============================================
PARSER_CHANGED=$(echo "$CHANGED_SERVICES" | grep -E "parser|celery" || true)

if [ -n "$PARSER_CHANGED" ] && [ "$FORCE" = false ]; then
    log "Изменился parser/celery — проверяю активные задачи..."

    CELERY=$(docker ps --format '{{.Names}}' | grep celery | head -1 || true)
    if [ -n "$CELERY" ]; then
        ACTIVE=$(docker exec "$CELERY" celery -A celery_app inspect active 2>/dev/null || echo "empty")
        if ! echo "$ACTIVE" | grep -q "empty"; then
            warn "Есть активные задачи. Жду завершения (макс 2 мин)..."
            for i in $(seq 1 24); do
                sleep 5
                CHECK=$(docker exec "$CELERY" celery -A celery_app inspect active 2>/dev/null || echo "empty")
                if echo "$CHECK" | grep -q "empty"; then
                    success "Все задачи завершены"
                    break
                fi
                log "  Ещё идут... (${i}×5с)"
            done
            FINAL=$(docker exec "$CELERY" celery -A celery_app inspect active 2>/dev/null || echo "empty")
            if ! echo "$FINAL" | grep -q "empty"; then
                error "Задачи не завершились за 2 мин. Используйте --force для принудительного деплоя."
            fi
        else
            success "Активных задач нет"
        fi
    fi
else
    [ "$FORCE" = true ] && warn "Проверка задач пропущена (--force)"
fi

# ============================================
# 4. Бэкап PostgreSQL
# ============================================
if [ "$NO_BACKUP" = false ]; then
    log "Создаю бэкап PostgreSQL..."
    if bash scripts/backup_postgres.sh "$BACKUP_DIR" 7; then
        success "Бэкап создан"
    else
        warn "Бэкап не удался — продолжаю деплой"
    fi
else
    warn "Бэкап пропущен (--no-backup)"
fi

# ============================================
# 5. Пересборка и перезапуск
# ============================================
if [ -z "$CHANGED_SERVICES" ]; then
    log "Изменений в сервисах нет — рестарт без пересборки..."
    $COMPOSE up -d --remove-orphans

else
    log "Пересобираю: $CHANGED_SERVICES"

    for svc in $CHANGED_SERVICES; do
        log "  Сборка: $svc"
        $COMPOSE build "$svc" || error "Ошибка сборки: $svc"
    done

    $COMPOSE up -d --remove-orphans
fi

# ============================================
# 6. Очистка старых образов
# ============================================
log "Очищаю старые образы..."
docker image prune -f > /dev/null
success "Очистка завершена"

# ============================================
# 7. Ждём инициализацию
# ============================================
log "Жду 30с для завершения инициализации..."
sleep 30

# ============================================
# 8. Healthcheck
# ============================================
log "Проверяю здоровье сервисов..."

check_health() {
    local name=$1
    local url=$2
    if curl -fsk "$url" > /dev/null 2>&1; then
        success "$name OK"
    else
        warn "$name не отвечает на $url"
    fi
}

# Внутренние healthcheck через docker
for svc in parser gateway web_api; do
    STATUS=$($COMPOSE ps "$svc" --format json 2>/dev/null | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('Health','unknown'))" 2>/dev/null || echo "unknown")
    log "  $svc: $STATUS"
done

# Nginx снаружи
check_health "Nginx HTTPS" "https://localhost/"
check_health "Nginx HTTP"  "http://localhost/"

# ============================================
# 9. Итог
# ============================================
echo "" | tee -a "$LOG_FILE"
echo "============================================" | tee -a "$LOG_FILE"
success "Деплой завершён успешно!"
log "Коммит: ${NEW_COMMIT:0:7}"
log "Лог:    $LOG_FILE"
echo "============================================" | tee -a "$LOG_FILE"
echo ""

# Статус контейнеров
$COMPOSE ps
