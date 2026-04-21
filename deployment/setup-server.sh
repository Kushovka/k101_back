#!/bin/bash
# ============================================
# K101 Server Setup Script (One-Time Setup)
# ============================================
# Автоматическая настройка сервера для деплоя K101
# Запустите этот скрипт ОДИН РАЗ на вашем продакшн сервере
#
# Usage:
# 1. Скопируйте этот скрипт на сервер:
#    scp deployment/setup-server.sh user@server:~/
#
# 2. Запустите на сервере:
#    ssh user@server
#    chmod +x setup-server.sh
#    ./setup-server.sh

set -e

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log_info() { echo -e "${BLUE}[INFO]${NC} $1"; }
log_success() { echo -e "${GREEN}[✓]${NC} $1"; }
log_warning() { echo -e "${YELLOW}[!]${NC} $1"; }
log_error() { echo -e "${RED}[✗]${NC} $1"; }

echo "============================================"
echo "   K101 Server Setup (One-Time)"
echo "============================================"
echo ""

# ============================================
# 1. Проверка/установка Docker
# ============================================
log_info "Checking Docker installation..."
if ! command -v docker &> /dev/null; then
    log_warning "Docker not found. Installing Docker..."
    curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
    sudo sh /tmp/get-docker.sh
    sudo usermod -aG docker $USER
    log_success "Docker installed"
else
    log_success "Docker already installed"
fi


# ============================================
# 2. Создание рабочей директории и клонирование репозитория
# ============================================
log_info "Setting up work directory..."

WORK_DIR="/var/www/k101"

# Проверка git
if ! command -v git &> /dev/null; then
    log_warning "Git not found. Installing..."
    sudo apt-get update
    sudo apt-get install -y git
    log_success "Git installed"
else
    log_success "Git already installed"
fi

# Запрос URL репозитория
echo ""
log_info "GitHub repository setup"
echo ""
echo "Enter your GitHub repository URL (HTTPS):"
echo "Example: https://github.com/username/k101.git"
read -p "Repository URL: " REPO_URL

if [ -z "$REPO_URL" ]; then
    log_error "Repository URL is required!"
    exit 1
fi

# Создание или обновление рабочей директории
if [ -d "$WORK_DIR/.git" ]; then
    log_warning "Repository already exists at $WORK_DIR"
    log_info "Updating remote URL..."
    cd "$WORK_DIR"
    git remote set-url origin "$REPO_URL"
    sudo chown -R $USER:$USER "$WORK_DIR"
    log_success "Remote URL updated"
else
    if [ -d "$WORK_DIR" ] && [ "$(ls -A $WORK_DIR)" ]; then
        log_error "Directory $WORK_DIR exists and is not empty!"
        log_error "Please remove it first: sudo rm -rf $WORK_DIR"
        exit 1
    fi

    log_info "Cloning repository..."
    sudo mkdir -p "$WORK_DIR"
    sudo chown $USER:$USER "$WORK_DIR"

    if git clone "$REPO_URL" "$WORK_DIR"; then
        log_success "Repository cloned successfully"
    else
        log_error "Failed to clone repository"
        log_error "Make sure the repository exists and you have access"
        exit 1
    fi
fi

cd "$WORK_DIR"

# Настройка GitHub Actions для SSH деплоя (создание SSH ключа)
log_info "Setting up SSH key for GitHub Actions..."

SSH_KEY_PATH="$HOME/.ssh/k101_deploy"
if [ ! -f "$SSH_KEY_PATH" ]; then
    ssh-keygen -t ed25519 -f "$SSH_KEY_PATH" -N "" -C "k101-github-actions"
    log_success "SSH key created: $SSH_KEY_PATH"

    # Добавляем публичный ключ в authorized_keys
    cat "${SSH_KEY_PATH}.pub" >> "$HOME/.ssh/authorized_keys"
    chmod 600 "$HOME/.ssh/authorized_keys"
    log_success "Public key added to authorized_keys"

    echo ""
    log_warning "=========================================="
    log_warning "IMPORTANT: Add this PRIVATE key to GitHub Secrets"
    log_warning "=========================================="
    echo ""
    echo "1. Go to: https://github.com/YOUR_USERNAME/k101/settings/secrets/actions"
    echo "2. Click 'New repository secret'"
    echo "3. Name: SSH_PRIVATE_KEY"
    echo "4. Value: Copy the content below"
    echo ""
    log_info "Private key content:"
    echo "-------------------"
    cat "$SSH_KEY_PATH"
    echo "-------------------"
    echo ""
    read -p "Press Enter after you've added the key to GitHub Secrets..."
else
    log_success "SSH key already exists: $SSH_KEY_PATH"
fi

# ============================================
# 3. Создание .env файла (если не существует)
# ============================================
log_info "Checking .env file..."

ENV_FILE="$WORK_DIR/.env"
if [ ! -f "$ENV_FILE" ]; then
    log_warning ".env file not found. Creating template..."

    # Генерация секретного ключа
    JWT_SECRET=$(openssl rand -hex 32 2>/dev/null || cat /dev/urandom | tr -dc 'a-zA-Z0-9' | fold -w 64 | head -n 1)

    cat > "$ENV_FILE" <<ENV_EOF
# K101 Environment Configuration
# IMPORTANT: Fill in the values below!

# Database
DB_HOST="localhost"
DB_PORT="5432"
DB_NAME="k101_db"
DB_USERNAME="postgres"
DB_PASSWORD="CHANGE_ME_STRONG_PASSWORD"

DB_URL="postgresql://postgres:CHANGE_ME_STRONG_PASSWORD@postgres:5432/k101_db"
DB_URL_ASYNC="postgresql+asyncpg://postgres:CHANGE_ME_STRONG_PASSWORD@postgres:5432/k101_db"

# Telegram Bot - GET FROM @BotFather
BOT_TOKEN="YOUR_BOT_TOKEN_HERE"
ADMINS=YOUR_TELEGRAM_ID

SSL_MODE="Disabled"

# Database
DATABASE_URL="postgresql://postgres:postgres@postgres:5432/k101_db"

# Service URLs
APIGW_URL=http://gateway:8000
PARSER_URL=http://parser:8000

# OpenSearch
OPENSEARCH_HOST=opensearch
OPENSEARCH_PORT=9200
OPENSEARCH_USER=admin
OPENSEARCH_PASSWORD=admin
OPENSEARCH_INDEX=parsed_files

# Ollama LLM
OLLAMA_URL=http://ollama:11434
LLM_MODEL=gemma3:4b
OLLAMA_MAX_TOKEN=15000
OLLAMA_STREAM=False

# File Upload
MAX_FILE_SIZE_MB=2048
UPLOAD_CHUNK_SIZE_MB=8

# Timeouts
PARSER_TIMEOUT_SECONDS=600

# Logging
LOG_LEVEL=INFO

# JWT (auto-generated)
JWT_SECRET_KEY=$JWT_SECRET
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
REFRESH_TOKEN_EXPIRE_DAYS=7
ENV_EOF

    log_success ".env template created"
    log_warning "⚠️  IMPORTANT: Edit $ENV_FILE and fill in:"
    echo "   - BOT_TOKEN (from @BotFather)"
    echo "   - ADMINS (your Telegram ID)"
    echo "   - DB_PASSWORD (strong password)"
    echo ""
    echo "   Run: nano $ENV_FILE"
    echo ""
else
    log_success ".env file already exists"
fi

# ============================================
# 4. Настройка vm.max_map_count для OpenSearch
# ============================================
log_info "Configuring vm.max_map_count for OpenSearch..."
CURRENT_MAX_MAP=$(sysctl vm.max_map_count | awk '{print $3}')
if [ "$CURRENT_MAX_MAP" -lt 262144 ]; then
    sudo sysctl -w vm.max_map_count=262144
    echo "vm.max_map_count=262144" | sudo tee -a /etc/sysctl.conf
    log_success "vm.max_map_count set to 262144"
else
    log_success "vm.max_map_count already configured"
fi

# ============================================
# Итоги
# ============================================
echo ""
echo "============================================"
log_success "Server setup completed!"
echo "============================================"
echo ""
log_info "Next steps:"
echo ""
echo "1. Edit .env file on server:"
echo "   nano $ENV_FILE"
echo ""
echo "2. Configure GitHub Actions:"
echo "   - Add SSH_PRIVATE_KEY secret (shown above)"
echo "   - Add SERVER_HOST secret (this server's IP)"
echo "   - Add SERVER_USER secret (current user: $USER)"
echo ""
echo "3. Deploy with one command:"
echo "   git push origin main"
echo ""
echo "   GitHub Actions will automatically deploy to this server!"
echo ""
log_info "Paths configured:"
echo "   - Work directory:  $WORK_DIR"
echo "   - Environment:     $ENV_FILE"
echo "   - SSH key:         $SSH_KEY_PATH"
echo ""
log_info "GitHub Secrets needed:"
echo "   - SSH_PRIVATE_KEY  (shown above during setup)"
echo "   - SERVER_HOST      $(hostname -I | awk '{print $1}')"
echo "   - SERVER_USER      $USER"
echo ""
log_warning "Don't forget to configure .env before first deploy!"
echo "============================================"
