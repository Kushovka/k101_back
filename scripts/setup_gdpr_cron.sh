#!/bin/bash
# ============================================
# Setup GDPR Compliance Cron Jobs
# ============================================
# Sets up automated cleanup jobs for:
# - Audit logs retention (monthly)
# - Personal data retention (monthly)
# ============================================

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

echo "============================================"
echo "  Setup GDPR Compliance Cron Jobs"
echo "============================================"
echo ""

# Get project directory
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "Project directory: $PROJECT_DIR"
echo ""

# Create cron jobs
CRON_FILE="/tmp/k101_gdpr_cron"

cat > "$CRON_FILE" << EOF
# ============================================
# K101 GDPR Compliance Automation
# ============================================

# Audit log retention cleanup (1st day of month at 3 AM)
0 3 1 * * cd $PROJECT_DIR && bash scripts/cleanup_audit_logs.sh >> logs/audit_cleanup.log 2>&1

# Personal data retention cleanup (15th day of month at 3 AM)
0 3 15 * * cd $PROJECT_DIR && bash scripts/cleanup_old_personal_data.sh >> logs/data_cleanup.log 2>&1

EOF

echo "Cron jobs to be installed:"
echo "======================================"
cat "$CRON_FILE"
echo "======================================"
echo ""

# Install cron jobs
echo -e "${YELLOW}Installing cron jobs...${NC}"

# Backup existing crontab
crontab -l > /tmp/crontab_backup_$(date +%Y%m%d_%H%M%S) 2>/dev/null || true

# Add new cron jobs (removing duplicates)
(crontab -l 2>/dev/null | grep -v "K101 GDPR Compliance" || true; cat "$CRON_FILE") | crontab -

echo -e "${GREEN}✓ Cron jobs installed${NC}"
echo ""

# Create logs directory
mkdir -p "$PROJECT_DIR/logs"
echo "Created logs directory: $PROJECT_DIR/logs"
echo ""

# Show current crontab
echo "Current crontab:"
echo "======================================"
crontab -l | grep -A 10 "K101 GDPR"
echo "======================================"
echo ""

echo "============================================"
echo -e "${GREEN}GDPR cron setup complete${NC}"
echo "============================================"
echo ""
echo "Scheduled jobs:"
echo "  1. Audit log cleanup:     1st of each month at 3:00 AM"
echo "  2. Personal data cleanup: 15th of each month at 3:00 AM"
echo ""
echo "Logs will be saved to:"
echo "  - $PROJECT_DIR/logs/audit_cleanup.log"
echo "  - $PROJECT_DIR/logs/data_cleanup.log"
echo ""
echo "Manual execution:"
echo "  bash scripts/cleanup_audit_logs.sh"
echo "  DRY_RUN=true bash scripts/cleanup_old_personal_data.sh  # Test mode"
echo ""
echo "To remove cron jobs:"
echo "  crontab -e  # Then delete the K101 GDPR section"
echo ""
