#!/bin/bash
# ============================================
# K101 Backup Restoration Script
# ============================================
# Restores backups for PostgreSQL and OpenSearch
# Usage: ./restore_backup.sh [postgresql|opensearch|all] [backup_file|snapshot_name]

set -e

# Configuration
BACKUP_DIR="${BACKUP_DIR:-/opt/k101/backups}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-postgres}"
DB_NAME="${DB_NAME:-k101_db}"
DB_USER="${DB_USER:-postgres}"

OPENSEARCH_HOST="${OPENSEARCH_HOST:-opensearch}"
OPENSEARCH_PORT="${OPENSEARCH_PORT:-9200}"
OPENSEARCH_USER="${OPENSEARCH_USER:-admin}"
OPENSEARCH_PASSWORD="${OPENSEARCH_PASSWORD:-admin}"
OPENSEARCH_URL="https://${OPENSEARCH_HOST}:${OPENSEARCH_PORT}"
OPENSEARCH_REPOSITORY="backup"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

# Logging functions
log() {
    echo -e "${BLUE}[$(date +'%Y-%m-%d %H:%M:%S')]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[$(date +'%Y-%m-%d %H:%M:%S')] ✓${NC} $1"
}

log_error() {
    echo -e "${RED}[$(date +'%Y-%m-%d %H:%M:%S')] ✗${NC} $1"
}

log_warning() {
    echo -e "${YELLOW}[$(date +'%Y-%m-%d %H:%M:%S')] ⚠${NC} $1"
}

# Show usage
usage() {
    echo "Usage: $0 [postgresql|opensearch|all] [backup_file|snapshot_name]"
    echo ""
    echo "Examples:"
    echo "  $0 postgresql /opt/k101/backups/postgres/pg_backup_20260217_120000.sql.gz"
    echo "  $0 opensearch snapshot_20260217_120000"
    echo "  $0 all"
    echo ""
    exit 1
}

# List available backups
list_backups() {
    echo ""
    echo "============================================"
    echo "   Available Backups"
    echo "============================================"
    echo ""

    echo "PostgreSQL backups:"
    if [ -d "${BACKUP_DIR}/postgres" ]; then
        ls -lh "${BACKUP_DIR}/postgres/"pg_backup_*.sql.gz 2>/dev/null | awk '{print "  "$9" ("$5")"}'
    else
        echo "  No PostgreSQL backups found"
    fi

    echo ""
    echo "OpenSearch snapshots:"
    SNAPSHOTS=$(curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
        "${OPENSEARCH_URL}/_snapshot/${OPENSEARCH_REPOSITORY}/_all" 2>/dev/null | \
        grep -o '"snapshot":"[^"]*"' | cut -d'"' -f4 | sort)

    if [ -n "$SNAPSHOTS" ]; then
        echo "$SNAPSHOTS" | while read snap; do
            echo "  $snap"
        done
    else
        echo "  No OpenSearch snapshots found"
    fi

    echo ""
}

# Restore PostgreSQL
restore_postgresql() {
    local BACKUP_FILE="$1"

    if [ ! -f "$BACKUP_FILE" ]; then
        log_error "Backup file not found: $BACKUP_FILE"
        return 1
    fi

    echo ""
    echo "============================================"
    echo "   Restoring PostgreSQL Database"
    echo "============================================"
    echo ""

    log_warning "This will OVERWRITE the current database!"
    read -p "Are you sure? (yes/no): " CONFIRM

    if [ "$CONFIRM" != "yes" ]; then
        log "Restore cancelled"
        return 0
    fi

    log "Backup file: $BACKUP_FILE"
    log "Database: $DB_NAME"

    # Check if container is running
    if ! docker ps --format '{{.Names}}' | grep -q "^${POSTGRES_CONTAINER}$"; then
        log_error "PostgreSQL container '$POSTGRES_CONTAINER' is not running"
        return 1
    fi

    # Stop services that use the database
    log "Stopping services..."
    docker compose -f docker-compose.production.yaml stop web_api admin telegram_bot gateway parser celery_worker_primary celery_worker_secondary

    # Drop existing connections
    log "Terminating active connections..."
    docker exec "$POSTGRES_CONTAINER" psql -U "$DB_USER" -d postgres -c \
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '${DB_NAME}' AND pid <> pg_backend_pid();" || true

    # Drop and recreate database
    log "Dropping database..."
    docker exec "$POSTGRES_CONTAINER" psql -U "$DB_USER" -d postgres -c "DROP DATABASE IF EXISTS ${DB_NAME};"
    docker exec "$POSTGRES_CONTAINER" psql -U "$DB_USER" -d postgres -c "CREATE DATABASE ${DB_NAME};"

    # Restore backup
    log "Restoring backup..."
    gunzip -c "$BACKUP_FILE" | docker exec -i "$POSTGRES_CONTAINER" psql -U "$DB_USER" -d "$DB_NAME"

    if [ $? -eq 0 ]; then
        log_success "PostgreSQL restore completed"

        # Restart services
        log "Restarting services..."
        docker compose -f docker-compose.production.yaml up -d

        log_success "Services restarted"
        return 0
    else
        log_error "PostgreSQL restore failed"
        return 1
    fi
}

# Restore OpenSearch
restore_opensearch() {
    local SNAPSHOT_NAME="$1"

    if [ -z "$SNAPSHOT_NAME" ]; then
        log_error "Snapshot name not provided"
        return 1
    fi

    echo ""
    echo "============================================"
    echo "   Restoring OpenSearch Snapshot"
    echo "============================================"
    echo ""

    log_warning "This will OVERWRITE current indices!"
    read -p "Are you sure? (yes/no): " CONFIRM

    if [ "$CONFIRM" != "yes" ]; then
        log "Restore cancelled"
        return 0
    fi

    log "Snapshot: $SNAPSHOT_NAME"
    log "Repository: $OPENSEARCH_REPOSITORY"

    # Check if snapshot exists
    SNAPSHOT_CHECK=$(curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
        "${OPENSEARCH_URL}/_snapshot/${OPENSEARCH_REPOSITORY}/${SNAPSHOT_NAME}" 2>/dev/null)

    if ! echo "$SNAPSHOT_CHECK" | grep -q "\"state\":\"SUCCESS\""; then
        log_error "Snapshot not found or incomplete: $SNAPSHOT_NAME"
        return 1
    fi

    # Stop services that use OpenSearch
    log "Stopping services..."
    docker compose -f docker-compose.production.yaml stop parser celery_worker_primary celery_worker_secondary gateway

    # Close indices
    log "Closing indices..."
    curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
        -X POST "${OPENSEARCH_URL}/parsed_files,entities/_close" || true

    # Restore snapshot
    log "Restoring snapshot (this may take several minutes)..."
    RESTORE_RESPONSE=$(curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
        -X POST "${OPENSEARCH_URL}/_snapshot/${OPENSEARCH_REPOSITORY}/${SNAPSHOT_NAME}/_restore" \
        -H 'Content-Type: application/json' \
        -d '{
            "indices": "parsed_files,entities",
            "ignore_unavailable": false,
            "include_global_state": false
        }')

    if echo "$RESTORE_RESPONSE" | grep -q '"accepted":true'; then
        log_success "Restore initiated"

        # Wait for restore to complete
        log "Waiting for restore to complete..."
        MAX_WAIT=1800  # 30 minutes
        ELAPSED=0

        while [ $ELAPSED -lt $MAX_WAIT ]; do
            RECOVERY_STATUS=$(curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
                "${OPENSEARCH_URL}/_cat/recovery/parsed_files,entities?v" 2>/dev/null | grep -c "done" || true)

            if [ "$RECOVERY_STATUS" -ge 2 ]; then
                log_success "Restore completed"

                # Restart services
                log "Restarting services..."
                docker compose -f docker-compose.production.yaml up -d

                log_success "Services restarted"
                return 0
            fi

            echo -n "."
            sleep 10
            ELAPSED=$((ELAPSED + 10))
        done

        log_error "Restore timeout after ${MAX_WAIT}s"
        return 1

    else
        log_error "Failed to initiate restore"
        echo "$RESTORE_RESPONSE"
        return 1
    fi
}

# Main function
main() {
    local SERVICE="${1:-}"
    local BACKUP_ARG="${2:-}"

    echo ""
    echo "============================================"
    echo "   K101 Backup Restoration"
    echo "============================================"

    # Check if running from project directory
    if [ ! -f "docker-compose.production.yaml" ]; then
        log_error "Must be run from project root directory"
        log_error "Current directory: $(pwd)"
        exit 1
    fi

    # If no arguments, show help
    if [ -z "$SERVICE" ]; then
        list_backups
        usage
    fi

    case "$SERVICE" in
        postgresql)
            if [ -z "$BACKUP_ARG" ]; then
                list_backups
                log_error "Backup file path required"
                usage
            fi
            restore_postgresql "$BACKUP_ARG"
            ;;

        opensearch)
            if [ -z "$BACKUP_ARG" ]; then
                list_backups
                log_error "Snapshot name required"
                usage
            fi
            restore_opensearch "$BACKUP_ARG"
            ;;

        all)
            log_error "'all' restore not implemented - restore services individually"
            usage
            ;;

        *)
            log_error "Unknown service: $SERVICE"
            usage
            ;;
    esac
}

# Run main function
main "$@"
