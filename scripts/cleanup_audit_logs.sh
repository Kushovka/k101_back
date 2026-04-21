#!/bin/bash
# ============================================
# Audit Log Retention Cleanup Script
# ============================================
# Removes audit logs older than specified retention period
# Default: 730 days (2 years) for GDPR compliance
# Run monthly via cron
# ============================================

set -e

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

# Configuration
RETENTION_DAYS=${AUDIT_LOG_RETENTION_DAYS:-730}  # Default 2 years
POSTGRES_CONTAINER="postgres"

echo "============================================"
echo "  Audit Log Retention Cleanup"
echo "============================================"
echo "Retention period: $RETENTION_DAYS days"
echo ""

# Run cleanup function
echo -e "${YELLOW}Running cleanup...${NC}"
DELETED_COUNT=$(docker exec "$POSTGRES_CONTAINER" psql -U k101_user -d k101 -t -c \
    "SELECT cleanup_old_audit_logs($RETENTION_DAYS);" | tr -d ' ')

if [ -n "$DELETED_COUNT" ] && [ "$DELETED_COUNT" -gt 0 ]; then
    echo -e "${GREEN}✓ Deleted $DELETED_COUNT old audit log records${NC}"
else
    echo "No old audit logs to delete"
fi

# Show current audit log stats
echo ""
echo "Current audit log statistics:"
docker exec "$POSTGRES_CONTAINER" psql -U k101_user -d k101 -c \
    "SELECT
        COUNT(*) as total_records,
        MIN(timestamp) as oldest_record,
        MAX(timestamp) as newest_record,
        pg_size_pretty(pg_total_relation_size('audit_logs')) as table_size
     FROM audit_logs;"

echo ""
echo "Top actions (last 30 days):"
docker exec "$POSTGRES_CONTAINER" psql -U k101_user -d k101 -c \
    "SELECT action, COUNT(*) as count
     FROM audit_logs
     WHERE timestamp > NOW() - INTERVAL '30 days'
     GROUP BY action
     ORDER BY count DESC
     LIMIT 10;"

echo ""
echo "============================================"
echo -e "${GREEN}Audit log cleanup complete${NC}"
echo "============================================"
