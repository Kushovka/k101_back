#!/bin/bash
# ============================================
# Setup Automated Backup Cron Jobs
# ============================================
# Installs cron jobs for PostgreSQL and OpenSearch backups
# Usage: sudo ./setup_backup_cron.sh

set -e

# Configuration
PROJECT_DIR="${PROJECT_DIR:-/opt/k101}"
BACKUP_DIR="${BACKUP_DIR:-/opt/k101/backups}"

# Colors
GREEN='\033[0;32m'
BLUE='\033[0;34m'
NC='\033[0m'

echo "============================================"
echo "   K101 Automated Backup Setup"
echo "============================================"
echo ""

# Check if running as root
if [ "$EUID" -ne 0 ]; then
    echo "Please run as root (sudo ./setup_backup_cron.sh)"
    exit 1
fi

# Create backup directories
echo -e "${BLUE}Creating backup directories...${NC}"
mkdir -p "${BACKUP_DIR}/postgres"
mkdir -p /var/log/k101
echo -e "${GREEN}✓${NC} Directories created"

# Make scripts executable
echo -e "${BLUE}Making scripts executable...${NC}"
chmod +x "${PROJECT_DIR}/scripts/backup_postgres.sh"
chmod +x "${PROJECT_DIR}/scripts/backup_opensearch.sh"
chmod +x "${PROJECT_DIR}/scripts/backup_offsite.sh"
echo -e "${GREEN}✓${NC} Scripts are executable"

# Create cron configuration
CRON_FILE="/etc/cron.d/k101-backups"

echo -e "${BLUE}Creating cron configuration: ${CRON_FILE}${NC}"

cat > "$CRON_FILE" << 'EOF'
# ============================================
# K101 Automated Backup Schedule
# ============================================
# Runs backups for PostgreSQL, OpenSearch, and offsite sync
#
# Schedule:
#   - PostgreSQL: Daily at 2:00 AM (keep 7 days)
#   - PostgreSQL Weekly: Sunday at 3:00 AM (keep 30 days)
#   - OpenSearch: Daily at 4:00 AM (keep 7 days)
#   - Offsite Sync: Daily at 5:00 AM
#
# ============================================

SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin

# PostgreSQL: Daily backup at 2:00 AM (keep 7 days)
0 2 * * * root bash /opt/k101/scripts/backup_postgres.sh /opt/k101/backups/postgres 7 >> /var/log/k101/cron_backup.log 2>&1

# PostgreSQL: Weekly backup at 3:00 AM every Sunday (keep 30 days)
0 3 * * 0 root bash /opt/k101/scripts/backup_postgres.sh /opt/k101/backups/postgres_weekly 30 >> /var/log/k101/cron_backup.log 2>&1

# OpenSearch: Daily snapshot at 4:00 AM (keep 7 days)
0 4 * * * root bash /opt/k101/scripts/backup_opensearch.sh 7 >> /var/log/k101/cron_backup.log 2>&1

# Offsite Backup: Daily sync to S3/B2 at 5:00 AM (after all local backups)
0 5 * * * root bash /opt/k101/scripts/backup_offsite.sh >> /var/log/k101/cron_backup.log 2>&1

EOF

# Set permissions
chmod 0644 "$CRON_FILE"

echo -e "${GREEN}✓${NC} Cron configuration created"

# Reload cron
echo -e "${BLUE}Reloading cron service...${NC}"
systemctl reload cron || systemctl reload crond || true
echo -e "${GREEN}✓${NC} Cron service reloaded"

# Show configuration
echo ""
echo "============================================"
echo "   Backup Schedule Configured"
echo "============================================"
echo ""
echo "Daily Backups:"
echo "  02:00 - PostgreSQL backup (7 days retention)"
echo "  03:00 - PostgreSQL weekly backup (30 days, Sundays only)"
echo "  04:00 - OpenSearch snapshot (7 days retention)"
echo "  05:00 - Offsite sync to cloud storage"
echo ""
echo "Backup locations:"
echo "  PostgreSQL:  ${BACKUP_DIR}/postgres/"
echo "  OpenSearch:  /mnt/hdd/k101/opensearch_snapshots/"
echo "  Logs:        /var/log/k101/"
echo ""
echo "To view cron jobs:"
echo "  crontab -l"
echo "  cat /etc/cron.d/k101-backups"
echo ""
echo "To view backup logs:"
echo "  tail -f /var/log/k101/cron_backup.log"
echo ""
echo "To test backups manually:"
echo "  bash ${PROJECT_DIR}/scripts/backup_postgres.sh ${BACKUP_DIR}/postgres 7"
echo "  bash ${PROJECT_DIR}/scripts/backup_opensearch.sh 7"
echo ""
echo "============================================"
echo -e "${GREEN}✓${NC} Automated backups configured successfully!"
echo "============================================"
echo ""
