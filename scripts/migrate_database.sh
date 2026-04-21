#!/bin/bash
# ============================================
# Safe Database Migration Script for Production
# ============================================
# Runs Alembic migrations with pre-migration backup and rollback capability
# Usage: ./migrate_database.sh [target_revision]
#
# Examples:
#   ./migrate_database.sh              # Migrate to latest (head)
#   ./migrate_database.sh 20260217_audit_logs  # Migrate to specific revision
#   ./migrate_database.sh --rollback   # Rollback last migration

set -e

# Configuration
PROJECT_DIR="${PROJECT_DIR:-/opt/k101}"
BACKUP_DIR="${BACKUP_DIR:-/opt/k101/backups/pre_migration}"
DB_NAME="${DB_NAME:-k101_db}"
DB_USER="${DB_USER:-postgres}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-postgres}"
WEBAPI_CONTAINER="web_api"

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
    echo "Usage: $0 [target_revision|--rollback]"
    echo ""
    echo "Commands:"
    echo "  $0                    # Migrate to latest (head)"
    echo "  $0 REVISION           # Migrate to specific revision"
    echo "  $0 --rollback         # Rollback last migration"
    echo "  $0 --status           # Show current migration status"
    echo ""
    exit 1
}

# Check if running from project directory
check_project_dir() {
    if [ ! -f "$PROJECT_DIR/docker-compose.production.yaml" ]; then
        log_error "Must be run from project root directory"
        log_error "Current directory: $(pwd)"
        exit 1
    fi
}

# Check prerequisites
check_prerequisites() {
    log "Checking prerequisites..."

    # Check if PostgreSQL container is running
    if ! docker ps --format '{{.Names}}' | grep -q "^${POSTGRES_CONTAINER}$"; then
        log_error "PostgreSQL container '$POSTGRES_CONTAINER' is not running"
        log_error "Start it with: docker compose -f docker-compose.production.yaml up -d postgres"
        exit 1
    fi

    # Check if web_api container exists (for running migrations)
    if ! docker ps -a --format '{{.Names}}' | grep -q "^${WEBAPI_CONTAINER}$"; then
        log_error "Web API container not found"
        log_error "Build it with: docker compose -f docker-compose.production.yaml build web_api"
        exit 1
    fi

    log_success "Prerequisites OK"
}

# Show current migration status
show_status() {
    log "Current migration status:"
    echo ""

    # Get current revision from database
    CURRENT_REV=$(docker exec "$POSTGRES_CONTAINER" psql -U "$DB_USER" -d "$DB_NAME" -t -c \
        "SELECT version_num FROM alembic_version;" 2>/dev/null | xargs || echo "none")

    echo "Database: $DB_NAME"
    echo "Current revision: $CURRENT_REV"
    echo ""

    # Show pending migrations
    log "Pending migrations:"
    docker run --rm --network k101_backend_backend \
        -e DB_URL="postgresql://${DB_USER}:\${POSTGRES_PASSWORD}@postgres:5432/${DB_NAME}" \
        $(docker images --format "{{.Repository}}:{{.Tag}}" | grep web_api | head -1) \
        bash -c "cd /app && alembic current && alembic history --verbose" || true
}

# Create pre-migration backup
create_backup() {
    log "Creating pre-migration backup..."

    mkdir -p "$BACKUP_DIR"

    TIMESTAMP=$(date +%Y%m%d_%H%M%S)
    BACKUP_FILE="${BACKUP_DIR}/pre_migration_${TIMESTAMP}.sql.gz"

    # Create backup
    docker exec "$POSTGRES_CONTAINER" pg_dump -U "$DB_USER" "$DB_NAME" | gzip > "$BACKUP_FILE"

    if [ $? -eq 0 ] && [ -s "$BACKUP_FILE" ]; then
        BACKUP_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
        log_success "Backup created: $BACKUP_FILE (size: $BACKUP_SIZE)"

        # Store backup path for rollback
        echo "$BACKUP_FILE" > /tmp/last_migration_backup.txt

        return 0
    else
        log_error "Backup failed!"
        rm -f "$BACKUP_FILE"
        exit 1
    fi
}

# Run migration
run_migration() {
    local TARGET_REVISION="${1:-head}"

    log "Running migration to: $TARGET_REVISION"

    # Stop services that depend on database schema
    log "Stopping dependent services..."
    docker compose -f "$PROJECT_DIR/docker-compose.production.yaml" stop web_api gateway admin telegram_bot || true

    # Run migration
    log "Executing migration..."

    MIGRATION_OUTPUT=$(docker run --rm --network k101_backend_backend \
        -e DB_URL="postgresql://${DB_USER}:\${POSTGRES_PASSWORD}@postgres:5432/${DB_NAME}" \
        $(docker images --format "{{.Repository}}:{{.Tag}}" | grep web_api | head -1) \
        bash -c "cd /app && alembic upgrade $TARGET_REVISION" 2>&1)

    MIGRATION_EXIT_CODE=$?

    echo "$MIGRATION_OUTPUT"

    if [ $MIGRATION_EXIT_CODE -eq 0 ]; then
        log_success "Migration completed successfully"

        # Restart services
        log "Restarting services..."
        docker compose -f "$PROJECT_DIR/docker-compose.production.yaml" up -d web_api gateway admin telegram_bot

        log_success "Services restarted"
        return 0
    else
        log_error "Migration FAILED with exit code $MIGRATION_EXIT_CODE"
        return 1
    fi
}

# Rollback migration
rollback_migration() {
    log_warning "ROLLBACK: This will revert the last migration"

    # Check if backup exists
    if [ ! -f /tmp/last_migration_backup.txt ]; then
        log_error "No recent migration backup found"
        log_error "Cannot perform automatic rollback"
        exit 1
    fi

    BACKUP_FILE=$(cat /tmp/last_migration_backup.txt)

    if [ ! -f "$BACKUP_FILE" ]; then
        log_error "Backup file not found: $BACKUP_FILE"
        exit 1
    fi

    echo ""
    log_warning "This will restore database from: $BACKUP_FILE"
    read -p "Are you ABSOLUTELY SURE? Type 'yes' to continue: " CONFIRM

    if [ "$CONFIRM" != "yes" ]; then
        log "Rollback cancelled"
        exit 0
    fi

    # Stop services
    log "Stopping services..."
    docker compose -f "$PROJECT_DIR/docker-compose.production.yaml" stop web_api gateway admin telegram_bot parser celery_worker_primary celery_worker_secondary

    # Terminate connections
    log "Terminating database connections..."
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
        log_success "Rollback completed successfully"

        # Restart services
        log "Restarting services..."
        docker compose -f "$PROJECT_DIR/docker-compose.production.yaml" up -d

        log_success "Services restarted"
    else
        log_error "Rollback FAILED"
        exit 1
    fi
}

# Main function
main() {
    local ACTION="${1:-upgrade}"

    echo ""
    echo "============================================"
    echo "   K101 Database Migration Tool"
    echo "============================================"
    echo ""

    cd "$PROJECT_DIR" || exit 1

    check_prerequisites

    case "$ACTION" in
        --status)
            show_status
            ;;

        --rollback)
            rollback_migration
            ;;

        --help|-h)
            usage
            ;;

        *)
            # Regular migration
            show_status
            echo ""

            log_warning "DANGER: This will modify the production database!"
            log_warning "A backup will be created before migration."
            echo ""
            read -p "Continue with migration? (yes/no): " CONFIRM

            if [ "$CONFIRM" != "yes" ]; then
                log "Migration cancelled"
                exit 0
            fi

            create_backup

            if run_migration "$ACTION"; then
                echo ""
                echo "============================================"
                log_success "Migration completed successfully!"
                echo "============================================"
                log "Backup saved: $(cat /tmp/last_migration_backup.txt)"
                log "To rollback: $0 --rollback"
                echo "============================================"
            else
                echo ""
                echo "============================================"
                log_error "Migration FAILED!"
                echo "============================================"
                log "Backup available: $(cat /tmp/last_migration_backup.txt)"
                log "To rollback: $0 --rollback"
                echo "============================================"
                exit 1
            fi
            ;;
    esac
}

# Run main function
main "$@"
