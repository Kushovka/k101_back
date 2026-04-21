#!/bin/bash
# ============================================
# Personal Data Retention Cleanup Script
# ============================================
# GDPR Compliance: Removes personal data older than retention period
# This script cleans up:
# - Old records in OpenSearch (parsed_files, entities)
# - Old files in MinIO
# - Related database records
# ============================================

set -e

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

echo "============================================"
echo "  Personal Data Retention Cleanup"
echo "  GDPR Compliance"
echo "============================================"
echo ""

# Load environment variables
if [ -f .env.production ]; then
    source .env.production
else
    echo -e "${RED}Error: .env.production not found${NC}"
    exit 1
fi

# Configuration
DATA_RETENTION_DAYS=${DATA_RETENTION_DAYS:-730}  # Default 2 years
DRY_RUN=${DRY_RUN:-false}  # Set to true for testing

echo "Configuration:"
echo "  Retention period: $DATA_RETENTION_DAYS days"
echo "  Dry run: $DRY_RUN"
echo ""

if [ "$DRY_RUN" = "true" ]; then
    echo -e "${YELLOW}DRY RUN MODE - No data will be deleted${NC}"
    echo ""
fi

# Calculate cutoff date
CUTOFF_DATE=$(date -d "$DATA_RETENTION_DAYS days ago" +%Y-%m-%d)
echo "Cutoff date: $CUTOFF_DATE"
echo "All data before this date will be deleted"
echo ""

# Confirm before proceeding
if [ "$DRY_RUN" != "true" ]; then
    read -p "Are you sure you want to proceed? (yes/no) " -r
    echo
    if [[ ! $REPLY =~ ^yes$ ]]; then
        echo "Aborted"
        exit 0
    fi
fi

# ============================================
# 1. Cleanup OpenSearch - parsed_files index
# ============================================
echo -e "${BLUE}[1/4] Cleaning parsed_files index...${NC}"

OPENSEARCH_HOST="localhost:9200"
OPENSEARCH_USER="admin"
OPENSEARCH_PASSWORD="${OPENSEARCH_ADMIN_PASSWORD:-admin}"

# Query to find old documents
QUERY="{
  \"query\": {
    \"range\": {
      \"upload_date\": {
        \"lt\": \"${CUTOFF_DATE}\"
      }
    }
  }
}"

# Count documents to be deleted
OLD_DOCS_COUNT=$(curl -s -u "$OPENSEARCH_USER:$OPENSEARCH_PASSWORD" \
    -X GET "http://$OPENSEARCH_HOST/parsed_files/_count" \
    -H 'Content-Type: application/json' \
    -d "$QUERY" | jq '.count')

echo "  Found $OLD_DOCS_COUNT old documents in parsed_files"

if [ "$DRY_RUN" != "true" ] && [ "$OLD_DOCS_COUNT" -gt 0 ]; then
    # Delete old documents
    curl -s -u "$OPENSEARCH_USER:$OPENSEARCH_PASSWORD" \
        -X POST "http://$OPENSEARCH_HOST/parsed_files/_delete_by_query" \
        -H 'Content-Type: application/json' \
        -d "$QUERY" > /dev/null

    echo -e "  ${GREEN}✓ Deleted $OLD_DOCS_COUNT documents${NC}"
fi

# ============================================
# 2. Cleanup OpenSearch - entities index
# ============================================
echo -e "${BLUE}[2/4] Cleaning entities index...${NC}"

# Query for entities with last_updated before cutoff
ENTITY_QUERY="{
  \"query\": {
    \"range\": {
      \"last_updated\": {
        \"lt\": \"${CUTOFF_DATE}\"
      }
    }
  }
}"

OLD_ENTITIES_COUNT=$(curl -s -u "$OPENSEARCH_USER:$OPENSEARCH_PASSWORD" \
    -X GET "http://$OPENSEARCH_HOST/entities/_count" \
    -H 'Content-Type: application/json' \
    -d "$ENTITY_QUERY" | jq '.count')

echo "  Found $OLD_ENTITIES_COUNT old entities"

if [ "$DRY_RUN" != "true" ] && [ "$OLD_ENTITIES_COUNT" -gt 0 ]; then
    curl -s -u "$OPENSEARCH_USER:$OPENSEARCH_PASSWORD" \
        -X POST "http://$OPENSEARCH_HOST/entities/_delete_by_query" \
        -H 'Content-Type: application/json' \
        -d "$ENTITY_QUERY" > /dev/null

    echo -e "  ${GREEN}✓ Deleted $OLD_ENTITIES_COUNT entities${NC}"
fi

# ============================================
# 3. Cleanup PostgreSQL - raw_files metadata
# ============================================
echo -e "${BLUE}[3/4] Cleaning PostgreSQL raw_files...${NC}"

SQL_COUNT="SELECT COUNT(*) FROM raw_files WHERE created_at < NOW() - INTERVAL '$DATA_RETENTION_DAYS days';"
SQL_DELETE="DELETE FROM raw_files WHERE created_at < NOW() - INTERVAL '$DATA_RETENTION_DAYS days';"

OLD_FILES_COUNT=$(docker exec postgres psql -U k101_user -d k101 -t -c "$SQL_COUNT" | tr -d ' ')

echo "  Found $OLD_FILES_COUNT old file records"

if [ "$DRY_RUN" != "true" ] && [ "$OLD_FILES_COUNT" -gt 0 ]; then
    docker exec postgres psql -U k101_user -d k101 -c "$SQL_DELETE" > /dev/null
    echo -e "  ${GREEN}✓ Deleted $OLD_FILES_COUNT file records${NC}"
fi

# ============================================
# 4. Cleanup MinIO - old files (optional)
# ============================================
echo -e "${BLUE}[4/4] Cleaning MinIO old files...${NC}"

# Note: This requires mc (MinIO client) to be installed
# Uncomment if you want to delete actual files from MinIO

# if command -v mc &> /dev/null; then
#     echo "  Configuring MinIO client..."
#     mc alias set k101-minio http://localhost:9000 minioadmin "${MINIO_ROOT_PASSWORD}"
#
#     # Find and delete old files
#     mc find k101-minio/raw-files --older-than "${DATA_RETENTION_DAYS}d" --exec "mc rm {}"
#
#     echo -e "  ${GREEN}✓ Deleted old files from MinIO${NC}"
# else
#     echo -e "  ${YELLOW}⚠ MinIO client (mc) not installed, skipping file deletion${NC}"
#     echo "  Install mc: https://min.io/docs/minio/linux/reference/minio-mc.html"
# fi

echo "  ${YELLOW}MinIO cleanup skipped (enable in script if needed)${NC}"

# ============================================
# Summary
# ============================================
echo ""
echo "============================================"
echo -e "${GREEN}Data retention cleanup complete${NC}"
echo "============================================"
echo ""
echo "Summary:"
echo "  Parsed files deleted: $OLD_DOCS_COUNT"
echo "  Entities deleted: $OLD_ENTITIES_COUNT"
echo "  File records deleted: $OLD_FILES_COUNT"
echo ""

# Log cleanup action
if [ "$DRY_RUN" != "true" ]; then
    docker exec postgres psql -U k101_user -d k101 -c \
        "INSERT INTO audit_logs (user_id, username, action, metadata, success)
         VALUES (
             NULL,
             'SYSTEM',
             'data_delete_request',
             '{\"operation\": \"data_retention_cleanup\", \"retention_days\": $DATA_RETENTION_DAYS, \"deleted_docs\": $OLD_DOCS_COUNT, \"deleted_entities\": $OLD_ENTITIES_COUNT, \"deleted_files\": $OLD_FILES_COUNT}'::jsonb,
             true
         );" > /dev/null

    echo "Cleanup logged to audit_logs table"
fi

echo ""
echo "Next cleanup: $(date -d '+30 days' '+%Y-%m-%d')"
echo "============================================"
