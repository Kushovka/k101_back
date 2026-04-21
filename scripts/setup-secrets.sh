#!/bin/bash
# ============================================
# K101 Secrets Setup
# ============================================
# Перемещает секреты из .env.production в /etc/k101/secrets
# и создаёт симлинк обратно, чтобы docker compose продолжал работать.
#
# Запускать один раз на сервере:
#   sudo bash scripts/setup-secrets.sh
# ============================================

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

PROJECT_DIR="${PROJECT_DIR:-/opt/k101}"
SECRETS_DIR="/etc/k101"
SECRETS_FILE="$SECRETS_DIR/secrets"
ENV_FILE="$PROJECT_DIR/.env.production"

# Root check
if [ "$EUID" -ne 0 ]; then
    echo -e "${RED}Запустите от root: sudo bash scripts/setup-secrets.sh${NC}"
    exit 1
fi

echo "============================================"
echo "  K101 Secrets Setup"
echo "============================================"
echo ""

# 1. Проверить что .env.production существует
if [ ! -f "$ENV_FILE" ]; then
    echo -e "${RED}Файл $ENV_FILE не найден.${NC}"
    echo "Сначала скопируйте: cp .env.production.example .env.production"
    echo "И заполните секреты."
    exit 1
fi

# 2. Уже симлинк? Значит уже настроено
if [ -L "$ENV_FILE" ]; then
    echo -e "${YELLOW}$ENV_FILE уже является симлинком на $SECRETS_FILE${NC}"
    echo "Настройка уже выполнена."
    exit 0
fi

# 3. Создать защищённую директорию для секретов
echo -e "${YELLOW}Создаю $SECRETS_DIR...${NC}"
mkdir -p "$SECRETS_DIR"
chmod 700 "$SECRETS_DIR"

# 4. Переместить .env.production → /etc/k101/secrets
echo -e "${YELLOW}Перемещаю секреты в $SECRETS_FILE...${NC}"
mv "$ENV_FILE" "$SECRETS_FILE"
chmod 600 "$SECRETS_FILE"
chown root:root "$SECRETS_FILE"

# 5. Создать симлинк обратно (docker compose продолжит работать)
echo -e "${YELLOW}Создаю симлинк $ENV_FILE → $SECRETS_FILE...${NC}"
ln -s "$SECRETS_FILE" "$ENV_FILE"

# 6. Проверить что .env.production в .gitignore
if [ -f "$PROJECT_DIR/.gitignore" ]; then
    if ! grep -q ".env.production" "$PROJECT_DIR/.gitignore"; then
        echo ".env.production" >> "$PROJECT_DIR/.gitignore"
        echo -e "${GREEN}✓ Добавил .env.production в .gitignore${NC}"
    fi
fi

# 7. Итог
echo ""
echo "============================================"
echo -e "${GREEN}Готово!${NC}"
echo "============================================"
echo ""
echo "Секреты:   $SECRETS_FILE (chmod 600, owner root)"
echo "Симлинк:   $ENV_FILE → $SECRETS_FILE"
echo ""
echo -e "${YELLOW}Для редактирования секретов:${NC}"
echo "  sudo nano $SECRETS_FILE"
echo ""
echo -e "${YELLOW}Для проверки прав:${NC}"
echo "  ls -la $SECRETS_DIR"
echo "  ls -la $ENV_FILE"
echo ""
