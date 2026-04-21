#!/bin/bash
# ============================================
# PostgreSQL Automatic Backup Script
# ============================================
# Creates compressed PostgreSQL backups with automatic rotation
# Usage: ./backup_postgres.sh [backup_dir] [retention_days]
# Default: /home/nikita/k101/backups/postgres, 2 days retention

set -e

# Configuration
BACKUP_DIR="${1:-/home/nikita/k101/backups/postgres}"
RETENTION_DAYS="${2:-2}"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_FILE="${BACKUP_DIR}/pg_backup_${TIMESTAMP}.sql.gz"
LOG_FILE="${BACKUP_DIR}/backup.log"

# Database configuration (from .env)
DB_USER="${DB_USER:-postgres}"
DB_NAME="${DB_NAME:-k101_db}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-postgres}"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

# Logging functions
log() {
    echo -e "${BLUE}[$(date +'%Y-%m-%d %H:%M:%S')]${NC} $1" | tee -a "$LOG_FILE"
}

log_success() {
    echo -e "${GREEN}[$(date +'%Y-%m-%d %H:%M:%S')] ✓${NC} $1" | tee -a "$LOG_FILE"
}

log_error() {
    echo -e "${RED}[$(date +'%Y-%m-%d %H:%M:%S')] ✗${NC} $1" | tee -a "$LOG_FILE"
}

log_warning() {
    echo -e "${YELLOW}[$(date +'%Y-%m-%d %H:%M:%S')] ⚠${NC} $1" | tee -a "$LOG_FILE"
}

# Create backup directory if not exists
setup_backup_dir() {
    if [ ! -d "$BACKUP_DIR" ]; then
        mkdir -p "$BACKUP_DIR"
        log "Created backup directory: $BACKUP_DIR"
    fi
}

# Check if PostgreSQL container is running
check_postgres() {
    if ! docker ps --format '{{.Names}}' | grep -q "^${POSTGRES_CONTAINER}$"; then
        log_error "PostgreSQL container '$POSTGRES_CONTAINER' is not running"
        exit 1
    fi
    log_success "PostgreSQL container is running"
}

# Create backup
create_backup() {
    log "Starting PostgreSQL backup..."
    log "Database: $DB_NAME, User: $DB_USER"
    log "Backup file: $BACKUP_FILE"

    # Run pg_dump inside container and compress
    if docker exec "$POSTGRES_CONTAINER" pg_dump -U "$DB_USER" "$DB_NAME" | gzip > "$BACKUP_FILE"; then
        # Get backup size
        BACKUP_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
        log_success "Backup created successfully (size: $BACKUP_SIZE)"

        # Verify backup file is not empty
        if [ ! -s "$BACKUP_FILE" ]; then
            log_error "Backup file is empty!"
            rm -f "$BACKUP_FILE"
            exit 1
        fi

        return 0
    else
        log_error "Backup failed!"
        rm -f "$BACKUP_FILE"
        exit 1
    fi
}

# Clean old backups
cleanup_old_backups() {
    log "Cleaning backups older than $RETENTION_DAYS days..."

    local deleted_count=0
    local total_size=0

    # Find and delete old backups
    while IFS= read -r old_backup; do
        if [ -n "$old_backup" ]; then
            local size=$(stat -f%z "$old_backup" 2>/dev/null || stat -c%s "$old_backup" 2>/dev/null || echo "0")
            total_size=$((total_size + size))
            rm -f "$old_backup"
            deleted_count=$((deleted_count + 1))
        fi
    done < <(find "$BACKUP_DIR" -name "pg_backup_*.sql.gz" -type f -mtime +$RETENTION_DAYS)

    if [ $deleted_count -gt 0 ]; then
        local total_size_mb=$((total_size / 1024 / 1024))
        log_success "Deleted $deleted_count old backup(s) (freed ${total_size_mb}MB)"
    else
        log "No old backups to delete"
    fi
}

# Show backup summary
show_summary() {
    local backup_count=$(find "$BACKUP_DIR" -name "pg_backup_*.sql.gz" -type f | wc -l)
    local total_size=$(du -sh "$BACKUP_DIR" 2>/dev/null | cut -f1)

    echo ""
    echo "============================================"
    log_success "Backup completed successfully!"
    echo "============================================"
    log "Backup location: $BACKUP_FILE"
    log "Total backups: $backup_count"
    log "Total size: $total_size"
    log "Retention: $RETENTION_DAYS days"
    echo "============================================"
    echo ""
}

# Main execution
main() {
    echo ""
    echo "============================================"
    echo "   PostgreSQL Backup - K101"
    echo "============================================"
    echo ""

    setup_backup_dir
    check_postgres
    create_backup
    cleanup_old_backups
    show_summary
}

# Run main function
main "$@"
