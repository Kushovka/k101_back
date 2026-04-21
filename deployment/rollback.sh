#!/bin/bash
# ============================================
# K101 Rollback Script
# ============================================
# This script restores the previous state from backup
# Usage: ./rollback.sh [backup_timestamp]

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="${PROJECT_DIR}/backups"

# Helper functions
log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

log_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check if backups exist
check_backups() {
    if [ ! -d "$BACKUP_DIR" ]; then
        log_error "Backup directory not found: $BACKUP_DIR"
        exit 1
    fi

    local backup_count=$(ls -1 "$BACKUP_DIR"/backup_*.tar.gz 2>/dev/null | wc -l)
    if [ "$backup_count" -eq 0 ]; then
        log_error "No backups found in $BACKUP_DIR"
        exit 1
    fi
}

# List available backups
list_backups() {
    log_info "Available backups:"
    echo ""

    local index=1
    for backup in $(ls -1t "$BACKUP_DIR"/backup_*.tar.gz); do
        local timestamp=$(basename "$backup" | sed 's/backup_\(.*\)\.tar\.gz/\1/')
        local info_file="${BACKUP_DIR}/rollback_${timestamp}.info"
        local size=$(du -h "$backup" | cut -f1)
        local date=$(echo "$timestamp" | sed 's/_/ /')

        echo -e "${GREEN}[$index]${NC} $date (${size})"

        if [ -f "$info_file" ]; then
            source "$info_file"
            echo "    Commit: $COMMIT"
        fi

        echo ""
        index=$((index + 1))
    done
}

# Select backup to restore
select_backup() {
    local backup_timestamp=$1

    if [ -z "$backup_timestamp" ]; then
        # Use the latest backup
        BACKUP_FILE=$(ls -1t "$BACKUP_DIR"/backup_*.tar.gz | head -n 1)
        TIMESTAMP=$(basename "$BACKUP_FILE" | sed 's/backup_\(.*\)\.tar\.gz/\1/')
        log_info "No backup specified, using latest: $TIMESTAMP"
    else
        BACKUP_FILE="${BACKUP_DIR}/backup_${backup_timestamp}.tar.gz"
        TIMESTAMP=$backup_timestamp

        if [ ! -f "$BACKUP_FILE" ]; then
            log_error "Backup file not found: $BACKUP_FILE"
            exit 1
        fi
    fi

    ROLLBACK_INFO="${BACKUP_DIR}/rollback_${TIMESTAMP}.info"
}

# Confirm rollback
confirm_rollback() {
    echo ""
    log_warning "This will restore the following backup:"
    echo "  File: $BACKUP_FILE"
    echo "  Time: $TIMESTAMP"

    if [ -f "$ROLLBACK_INFO" ]; then
        source "$ROLLBACK_INFO"
        echo "  Commit: $COMMIT"
    fi

    echo ""
    read -p "Are you sure you want to rollback? (yes/no): " -r
    echo ""

    if [[ ! $REPLY =~ ^[Yy][Ee][Ss]$ ]]; then
        log_info "Rollback cancelled"
        exit 0
    fi
}

# Stop containers
stop_containers() {
    log_info "Stopping all containers..."
    cd "$PROJECT_DIR"

    if docker-compose ps -q | grep -q .; then
        docker-compose down
        log_success "Containers stopped"
    else
        log_info "No running containers"
    fi
}

# Restore files from backup
restore_files() {
    log_info "Restoring files from backup..."

    # Create a temporary restore directory
    local temp_restore="${PROJECT_DIR}/.restore_temp"
    rm -rf "$temp_restore"
    mkdir -p "$temp_restore"

    # Extract backup
    tar -xzf "$BACKUP_FILE" -C "$temp_restore"

    # Preserve .env file (don't overwrite with backup)
    if [ -f "${PROJECT_DIR}/.env" ]; then
        cp "${PROJECT_DIR}/.env" "${temp_restore}/.env.current"
        log_info "Preserved current .env file"
    fi

    # Remove current files (except .env, backups, and volumes)
    log_info "Removing current files..."
    find "$PROJECT_DIR" -mindepth 1 -maxdepth 1 \
        ! -name '.env' \
        ! -name 'backups' \
        ! -name '.restore_temp' \
        ! -name 'opensearch_data' \
        ! -name 'redis_data' \
        ! -name 'pg_data' \
        ! -name 'models' \
        -exec rm -rf {} +

    # Restore files from backup
    log_info "Restoring files..."
    cp -r "$temp_restore"/. "$PROJECT_DIR/"

    # Restore current .env if it was preserved
    if [ -f "${temp_restore}/.env.current" ]; then
        mv "${temp_restore}/.env.current" "${PROJECT_DIR}/.env"
        log_info "Restored current .env file"
    fi

    # Cleanup
    rm -rf "$temp_restore"

    log_success "Files restored from backup"
}

# Restore git commit
restore_git_commit() {
    if [ ! -f "$ROLLBACK_INFO" ]; then
        log_warning "No rollback info found, skipping git restore"
        return 0
    fi

    source "$ROLLBACK_INFO"

    if [ "$COMMIT" == "unknown" ] || [ -z "$COMMIT" ]; then
        log_warning "No commit information in backup, skipping git restore"
        return 0
    fi

    if ! git rev-parse --git-dir > /dev/null 2>&1; then
        log_warning "Not a git repository, skipping git restore"
        return 0
    fi

    log_info "Restoring git commit: $COMMIT"

    if git checkout "$COMMIT" 2>/dev/null; then
        log_success "Git commit restored"
    else
        log_warning "Failed to restore git commit (commit may not exist)"
    fi
}

# Restart containers
restart_containers() {
    log_info "Starting containers..."
    cd "$PROJECT_DIR"

    if docker-compose up --build -d; then
        log_success "Containers started"
    else
        log_error "Failed to start containers"
        exit 1
    fi
}

# Wait for services
wait_for_services() {
    log_info "Waiting for services to be ready..."

    local max_attempts=30
    local attempt=0

    while [ $attempt -lt $max_attempts ]; do
        attempt=$((attempt + 1))

        local unhealthy=$(docker-compose ps | grep -E "(starting|unhealthy)" | wc -l)

        if [ "$unhealthy" -eq 0 ]; then
            log_success "All services are ready"
            return 0
        fi

        echo -ne "\rAttempt $attempt/$max_attempts..."
        sleep 5
    done

    echo ""
    log_warning "Some services may not be fully ready yet"
}

# Show summary
show_summary() {
    echo ""
    echo "============================================"
    log_success "Rollback completed successfully!"
    echo "============================================"
    echo ""
    log_info "Restored from backup: $TIMESTAMP"

    if [ -f "$ROLLBACK_INFO" ]; then
        source "$ROLLBACK_INFO"
        if [ "$COMMIT" != "unknown" ] && [ -n "$COMMIT" ]; then
            log_info "Git commit: $COMMIT"
        fi
    fi

    echo ""
    log_info "Check service status with: docker-compose ps"
    echo "============================================"
}

# Main rollback flow
main() {
    echo "============================================"
    echo "         K101 Rollback Script"
    echo "============================================"
    echo ""

    cd "$PROJECT_DIR"

    # Check for backups
    check_backups

    # List available backups
    list_backups

    # Select backup
    select_backup "$1"

    # Confirm action
    confirm_rollback

    # Execute rollback
    stop_containers
    restore_files
    restore_git_commit
    restart_containers
    wait_for_services

    # Success
    show_summary
}

# Run main function
main "$@"
