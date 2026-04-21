#!/bin/bash
# ============================================
# OpenSearch Snapshot Backup Script
# ============================================
# Creates snapshots of OpenSearch indices
# Usage: ./backup_opensearch.sh [retention_days]
# Default: 7 days retention

set -e

# Configuration
RETENTION_DAYS="${1:-7}"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
SNAPSHOT_NAME="snapshot_${TIMESTAMP}"
REPOSITORY="backup"
LOG_FILE="/var/log/k101/opensearch_backup.log"

# OpenSearch connection
OPENSEARCH_HOST="${OPENSEARCH_HOST:-opensearch}"
OPENSEARCH_PORT="${OPENSEARCH_PORT:-9200}"
OPENSEARCH_USER="${OPENSEARCH_USER:-admin}"
OPENSEARCH_PASSWORD="${OPENSEARCH_PASSWORD:-admin}"
OPENSEARCH_URL="https://${OPENSEARCH_HOST}:${OPENSEARCH_PORT}"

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

# Create log directory
mkdir -p $(dirname "$LOG_FILE")

# Check if OpenSearch is accessible
check_opensearch() {
    log "Checking OpenSearch connection..."
    if curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
            "${OPENSEARCH_URL}/_cluster/health" > /dev/null 2>&1; then
        log_success "OpenSearch is accessible"
        return 0
    else
        log_error "OpenSearch is not accessible at ${OPENSEARCH_URL}"
        return 1
    fi
}

# Ensure snapshot repository exists
setup_repository() {
    log "Setting up snapshot repository..."

    # Check if repository exists
    REPO_EXISTS=$(curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
        "${OPENSEARCH_URL}/_snapshot/${REPOSITORY}" 2>/dev/null | grep -q "\"${REPOSITORY}\"" && echo "yes" || echo "no")

    if [ "$REPO_EXISTS" = "no" ]; then
        log "Creating snapshot repository '${REPOSITORY}'..."

        # Create repository
        curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
            -X PUT "${OPENSEARCH_URL}/_snapshot/${REPOSITORY}" \
            -H 'Content-Type: application/json' \
            -d '{
                "type": "fs",
                "settings": {
                    "location": "/usr/share/opensearch/snapshots",
                    "compress": true,
                    "max_snapshot_bytes_per_sec": "500mb",
                    "max_restore_bytes_per_sec": "500mb"
                }
            }'

        log_success "Repository created"
    else
        log_success "Repository '${REPOSITORY}' already exists"
    fi
}

# Create snapshot
create_snapshot() {
    log "Creating snapshot: ${SNAPSHOT_NAME}..."
    log "Indices: parsed_files, entities"

    # Trigger snapshot creation
    SNAPSHOT_RESPONSE=$(curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
        -X PUT "${OPENSEARCH_URL}/_snapshot/${REPOSITORY}/${SNAPSHOT_NAME}?wait_for_completion=false" \
        -H 'Content-Type: application/json' \
        -d '{
            "indices": "parsed_files,entities",
            "ignore_unavailable": false,
            "include_global_state": false,
            "metadata": {
                "taken_by": "automated_backup",
                "taken_because": "scheduled_backup"
            }
        }')

    if echo "$SNAPSHOT_RESPONSE" | grep -q '"accepted":true'; then
        log_success "Snapshot creation initiated"
    else
        log_error "Failed to create snapshot"
        echo "$SNAPSHOT_RESPONSE" | tee -a "$LOG_FILE"
        return 1
    fi

    # Wait for snapshot to complete
    log "Waiting for snapshot to complete..."
    MAX_WAIT=600  # 10 minutes
    ELAPSED=0

    while [ $ELAPSED -lt $MAX_WAIT ]; do
        SNAPSHOT_STATUS=$(curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
            "${OPENSEARCH_URL}/_snapshot/${REPOSITORY}/${SNAPSHOT_NAME}/_status")

        STATE=$(echo "$SNAPSHOT_STATUS" | grep -o '"state":"[^"]*"' | head -1 | cut -d'"' -f4)

        if [ "$STATE" = "SUCCESS" ]; then
            log_success "Snapshot completed successfully"

            # Get snapshot stats
            STATS=$(curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
                "${OPENSEARCH_URL}/_snapshot/${REPOSITORY}/${SNAPSHOT_NAME}")

            SIZE=$(echo "$STATS" | grep -o '"total_size_in_bytes":[0-9]*' | cut -d':' -f2)
            if [ -n "$SIZE" ]; then
                SIZE_MB=$((SIZE / 1024 / 1024))
                log "Snapshot size: ${SIZE_MB} MB"
            fi

            return 0

        elif [ "$STATE" = "FAILED" ]; then
            log_error "Snapshot failed"
            echo "$SNAPSHOT_STATUS" | tee -a "$LOG_FILE"
            return 1

        elif [ "$STATE" = "IN_PROGRESS" ] || [ -z "$STATE" ]; then
            echo -n "."
            sleep 5
            ELAPSED=$((ELAPSED + 5))

        else
            log_warning "Unknown snapshot state: $STATE"
            sleep 5
            ELAPSED=$((ELAPSED + 5))
        fi
    done

    log_error "Snapshot creation timeout after ${MAX_WAIT}s"
    return 1
}

# List all snapshots
list_snapshots() {
    curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
        "${OPENSEARCH_URL}/_snapshot/${REPOSITORY}/_all" | \
        grep -o '"snapshot":"[^"]*"' | cut -d'"' -f4 | sort
}

# Delete old snapshots
cleanup_old_snapshots() {
    log "Cleaning up snapshots older than ${RETENTION_DAYS} days..."

    # Get all snapshots
    SNAPSHOTS=$(list_snapshots)

    if [ -z "$SNAPSHOTS" ]; then
        log "No snapshots found"
        return 0
    fi

    DELETED_COUNT=0
    CUTOFF_DATE=$(date -d "${RETENTION_DAYS} days ago" +%Y%m%d 2>/dev/null || date -v-${RETENTION_DAYS}d +%Y%m%d 2>/dev/null)

    for SNAPSHOT in $SNAPSHOTS; do
        # Extract date from snapshot name (format: snapshot_YYYYMMDD_HHMMSS)
        SNAPSHOT_DATE=$(echo "$SNAPSHOT" | grep -o '[0-9]\{8\}' | head -1)

        if [ -n "$SNAPSHOT_DATE" ] && [ "$SNAPSHOT_DATE" -lt "$CUTOFF_DATE" ]; then
            log "Deleting old snapshot: $SNAPSHOT (date: $SNAPSHOT_DATE)"

            curl -fsk -u "${OPENSEARCH_USER}:${OPENSEARCH_PASSWORD}" \
                -X DELETE "${OPENSEARCH_URL}/_snapshot/${REPOSITORY}/${SNAPSHOT}" > /dev/null 2>&1

            if [ $? -eq 0 ]; then
                DELETED_COUNT=$((DELETED_COUNT + 1))
            fi
        fi
    done

    if [ $DELETED_COUNT -gt 0 ]; then
        log_success "Deleted ${DELETED_COUNT} old snapshot(s)"
    else
        log "No old snapshots to delete"
    fi
}

# Show summary
show_summary() {
    local snapshot_count=$(list_snapshots | wc -l)

    echo ""
    echo "============================================"
    log_success "OpenSearch backup completed!"
    echo "============================================"
    log "Snapshot name: ${SNAPSHOT_NAME}"
    log "Repository: ${REPOSITORY}"
    log "Total snapshots: ${snapshot_count}"
    log "Retention: ${RETENTION_DAYS} days"
    echo "============================================"
    echo ""
}

# Main execution
main() {
    echo ""
    echo "============================================"
    echo "   OpenSearch Snapshot Backup - K101"
    echo "============================================"
    echo ""

    check_opensearch || exit 1
    setup_repository || exit 1
    create_snapshot || exit 1
    cleanup_old_snapshots
    show_summary
}

# Run main function
main "$@"
