#!/bin/bash
# ============================================
# Offsite Backup Script (S3/Backblaze B2)
# ============================================
# Syncs local backups to remote object storage
# Supports: AWS S3, Backblaze B2, MinIO, etc.
# Usage: ./backup_offsite.sh
#
# Requirements:
#   - aws-cli (for S3) or rclone (for B2/other)
#   - Configured credentials

set -e

# Configuration (load from .env.production or environment)
BACKUP_SOURCE_DIR="${BACKUP_SOURCE_DIR:-/opt/k101/backups}"
S3_BUCKET="${OFFSITE_BACKUP_BUCKET:-k101-backups}"
S3_REGION="${OFFSITE_BACKUP_REGION:-us-east-1}"
STORAGE_CLASS="${OFFSITE_BACKUP_STORAGE_CLASS:-GLACIER}"  # STANDARD, STANDARD_IA, GLACIER, DEEP_ARCHIVE
RETENTION_DAYS="${OFFSITE_BACKUP_RETENTION_DAYS:-90}"
LOG_FILE="/var/log/k101/offsite_backup.log"

# Backend selection (auto-detect or override)
BACKEND="${OFFSITE_BACKUP_BACKEND:-auto}"  # auto, aws-cli, rclone

# Colors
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
mkdir -p "$BACKUP_SOURCE_DIR"

# Detect available backend
detect_backend() {
    if [ "$BACKEND" != "auto" ]; then
        log "Using specified backend: $BACKEND"
        return
    fi

    log "Auto-detecting backup backend..."

    if command -v aws &> /dev/null; then
        BACKEND="aws-cli"
        log "Detected: AWS CLI"
    elif command -v rclone &> /dev/null; then
        BACKEND="rclone"
        log "Detected: rclone"
    else
        log_error "No backup tool found (aws-cli or rclone)"
        log_error "Install: apt install awscli  OR  apt install rclone"
        exit 1
    fi
}

# Check credentials
check_credentials() {
    log "Checking credentials..."

    if [ "$BACKEND" = "aws-cli" ]; then
        if ! aws sts get-caller-identity > /dev/null 2>&1; then
            log_error "AWS credentials not configured"
            log_error "Run: aws configure"
            log_error "Or set: AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY"
            return 1
        fi
        log_success "AWS credentials valid"

    elif [ "$BACKEND" = "rclone" ]; then
        # Check if remote is configured
        if ! rclone listremotes | grep -q "^remote:"; then
            log_error "rclone remote not configured"
            log_error "Run: rclone config"
            log_error "See: https://rclone.org/b2/ (for Backblaze B2)"
            return 1
        fi
        log_success "rclone remote configured"
    fi

    return 0
}

# Sync backups to S3/B2 using AWS CLI
backup_aws_cli() {
    log "Starting sync to S3: s3://${S3_BUCKET}/"
    log "Source: ${BACKUP_SOURCE_DIR}"
    log "Storage class: ${STORAGE_CLASS}"

    # Create bucket if not exists
    if ! aws s3 ls "s3://${S3_BUCKET}" --region "${S3_REGION}" > /dev/null 2>&1; then
        log "Creating bucket: ${S3_BUCKET}"
        aws s3 mb "s3://${S3_BUCKET}" --region "${S3_REGION}"
    fi

    # Sync files
    SYNC_OUTPUT=$(aws s3 sync "${BACKUP_SOURCE_DIR}" "s3://${S3_BUCKET}/backups/" \
        --storage-class "${STORAGE_CLASS}" \
        --exclude "*.log" \
        --exclude "*.tmp" \
        --region "${S3_REGION}" 2>&1)

    SYNC_EXIT_CODE=$?

    if [ $SYNC_EXIT_CODE -eq 0 ]; then
        # Count uploaded files
        UPLOADED=$(echo "$SYNC_OUTPUT" | grep "upload:" | wc -l)
        log_success "Sync completed: ${UPLOADED} file(s) uploaded"
    else
        log_error "Sync failed with exit code ${SYNC_EXIT_CODE}"
        echo "$SYNC_OUTPUT" | tee -a "$LOG_FILE"
        return 1
    fi

    return 0
}

# Sync backups using rclone
backup_rclone() {
    log "Starting sync via rclone to: remote:${S3_BUCKET}/"
    log "Source: ${BACKUP_SOURCE_DIR}"

    # Get rclone remote name
    REMOTE=$(rclone listremotes | head -1 | tr -d ':')
    if [ -z "$REMOTE" ]; then
        log_error "No rclone remote found"
        return 1
    fi

    log "Using rclone remote: ${REMOTE}"

    # Sync files
    SYNC_OUTPUT=$(rclone sync "${BACKUP_SOURCE_DIR}" "${REMOTE}:${S3_BUCKET}/backups/" \
        --exclude "*.log" \
        --exclude "*.tmp" \
        --progress \
        --stats 30s 2>&1)

    SYNC_EXIT_CODE=$?

    if [ $SYNC_EXIT_CODE -eq 0 ]; then
        log_success "rclone sync completed"
    else
        log_error "rclone sync failed with exit code ${SYNC_EXIT_CODE}"
        echo "$SYNC_OUTPUT" | tee -a "$LOG_FILE"
        return 1
    fi

    return 0
}

# Cleanup old remote backups
cleanup_remote() {
    log "Cleaning up remote backups older than ${RETENTION_DAYS} days..."

    if [ "$BACKEND" = "aws-cli" ]; then
        # Set lifecycle policy for automatic cleanup
        LIFECYCLE_CONFIG=$(cat <<EOF
{
    "Rules": [
        {
            "Id": "DeleteOldBackups",
            "Status": "Enabled",
            "Prefix": "backups/",
            "Expiration": {
                "Days": ${RETENTION_DAYS}
            }
        }
    ]
}
EOF
)
        echo "$LIFECYCLE_CONFIG" > /tmp/lifecycle.json

        aws s3api put-bucket-lifecycle-configuration \
            --bucket "${S3_BUCKET}" \
            --lifecycle-configuration file:///tmp/lifecycle.json \
            --region "${S3_REGION}"

        rm /tmp/lifecycle.json

        log_success "Set lifecycle policy: delete after ${RETENTION_DAYS} days"

    elif [ "$BACKEND" = "rclone" ]; then
        # rclone doesn't have automatic lifecycle - manual cleanup
        log_warning "Automatic cleanup not available for rclone"
        log_warning "Consider setting up lifecycle policy on B2 web interface"
    fi
}

# Verify backup
verify_backup() {
    log "Verifying remote backup..."

    if [ "$BACKEND" = "aws-cli" ]; then
        FILE_COUNT=$(aws s3 ls "s3://${S3_BUCKET}/backups/" --recursive --region "${S3_REGION}" | wc -l)
        log "Remote files: ${FILE_COUNT}"

        if [ "$FILE_COUNT" -gt 0 ]; then
            log_success "Backup verified"
            return 0
        else
            log_error "No files found in remote backup"
            return 1
        fi

    elif [ "$BACKEND" = "rclone" ]; then
        REMOTE=$(rclone listremotes | head -1 | tr -d ':')
        FILE_COUNT=$(rclone lsf "${REMOTE}:${S3_BUCKET}/backups/" --recursive | wc -l)
        log "Remote files: ${FILE_COUNT}"

        if [ "$FILE_COUNT" -gt 0 ]; then
            log_success "Backup verified"
            return 0
        else
            log_error "No files found in remote backup"
            return 1
        fi
    fi
}

# Show summary
show_summary() {
    echo ""
    echo "============================================"
    log_success "Offsite backup completed!"
    echo "============================================"
    log "Source: ${BACKUP_SOURCE_DIR}"
    log "Destination: ${S3_BUCKET}"
    log "Backend: ${BACKEND}"
    log "Retention: ${RETENTION_DAYS} days"
    echo "============================================"
    echo ""
}

# Main execution
main() {
    echo ""
    echo "============================================"
    echo "   Offsite Backup to Cloud - K101"
    echo "============================================"
    echo ""

    detect_backend
    check_credentials || exit 1

    # Run backup based on backend
    if [ "$BACKEND" = "aws-cli" ]; then
        backup_aws_cli || exit 1
        cleanup_remote
    elif [ "$BACKEND" = "rclone" ]; then
        backup_rclone || exit 1
        cleanup_remote
    fi

    verify_backup || exit 1
    show_summary
}

# Run main function
main "$@"
