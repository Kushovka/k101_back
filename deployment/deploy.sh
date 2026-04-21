#!/bin/bash
# ============================================
# K101 Automated Deployment Script
# ============================================
# This script handles safe deployment with rollback capability
# Usage: ./deploy.sh [--skip-backup] [--no-pull]

set -e  # Exit on error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="${PROJECT_DIR}/backups"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_FILE="${BACKUP_DIR}/backup_${TIMESTAMP}.tar.gz"
ROLLBACK_INFO="${BACKUP_DIR}/rollback_${TIMESTAMP}.info"
MAX_BACKUPS=5

# Flags
SKIP_BACKUP=false
NO_PULL=false
SELECTIVE_REBUILD=true  # Default to selective rebuild (faster)
FULL_REBUILD=false

# Parse arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        --skip-backup)
            SKIP_BACKUP=true
            shift
            ;;
        --no-pull)
            NO_PULL=true
            shift
            ;;
        --full-rebuild)
            FULL_REBUILD=true
            SELECTIVE_REBUILD=false
            shift
            ;;
        --no-selective)
            SELECTIVE_REBUILD=false
            shift
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            echo "Usage: $0 [--skip-backup] [--no-pull] [--full-rebuild] [--no-selective]"
            exit 1
            ;;
    esac
done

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

# Check if Docker is running
check_docker() {
    log_info "Checking Docker status..."
    if ! docker info > /dev/null 2>&1; then
        log_error "Docker is not running. Please start Docker and try again."
        exit 1
    fi
    log_success "Docker is running"
}

# Create backup directory
setup_backup_dir() {
    if [ ! -d "$BACKUP_DIR" ]; then
        mkdir -p "$BACKUP_DIR"
        log_info "Created backup directory: $BACKUP_DIR"
    fi
}

# Backup current state
backup_current_state() {
    if [ "$SKIP_BACKUP" = true ]; then
        log_warning "Skipping backup (--skip-backup flag)"
        return 0
    fi

    log_info "Creating backup of current state..."

    # Get current git commit
    CURRENT_COMMIT=$(git rev-parse HEAD 2>/dev/null || echo "unknown")

    # Save rollback info
    cat > "$ROLLBACK_INFO" <<EOF
COMMIT=$CURRENT_COMMIT
TIMESTAMP=$TIMESTAMP
BACKUP_FILE=$BACKUP_FILE
EOF

    # Create backup archive (exclude node_modules, venv, __pycache__, etc.)
    tar -czf "$BACKUP_FILE" \
        --exclude='node_modules' \
        --exclude='venv' \
        --exclude='__pycache__' \
        --exclude='*.pyc' \
        --exclude='.git' \
        --exclude='backups' \
        --exclude='opensearch_data' \
        --exclude='redis_data' \
        --exclude='pg_data' \
        --exclude='models' \
        -C "$PROJECT_DIR" .

    log_success "Backup created: $BACKUP_FILE"

    # Clean old backups (keep only MAX_BACKUPS)
    BACKUP_COUNT=$(ls -1 "$BACKUP_DIR"/backup_*.tar.gz 2>/dev/null | wc -l)
    if [ "$BACKUP_COUNT" -gt "$MAX_BACKUPS" ]; then
        log_info "Cleaning old backups (keeping last $MAX_BACKUPS)..."
        ls -1t "$BACKUP_DIR"/backup_*.tar.gz | tail -n +$((MAX_BACKUPS + 1)) | xargs rm -f
        ls -1t "$BACKUP_DIR"/rollback_*.info | tail -n +$((MAX_BACKUPS + 1)) | xargs rm -f
    fi
}

# Pull latest changes
pull_changes() {
    if [ "$NO_PULL" = true ]; then
        log_warning "Skipping git pull (--no-pull flag)"
        return 0
    fi

    log_info "Pulling latest changes from repository..."

    # Check if we're in a git repository
    if ! git rev-parse --git-dir > /dev/null 2>&1; then
        log_warning "Not a git repository, skipping pull"
        return 0
    fi

    # Get current branch
    CURRENT_BRANCH=$(git rev-parse --abbrev-ref HEAD)
    log_info "Current branch: $CURRENT_BRANCH"

    # Pull changes
    if git pull origin "$CURRENT_BRANCH"; then
        log_success "Successfully pulled latest changes"
        NEW_COMMIT=$(git rev-parse HEAD)
        log_info "New commit: $NEW_COMMIT"
    else
        log_error "Failed to pull changes"
        exit 1
    fi
}

# Detect changed services
detect_changed_services() {
    local script_path="${PROJECT_DIR}/../scripts/detect_changed_services.sh"

    if [ ! -f "$script_path" ]; then
        log_warning "Detection script not found at: $script_path"
        log_warning "Falling back to full rebuild"
        return 1
    fi

    # Make script executable
    chmod +x "$script_path" 2>/dev/null || true

    # Get changed services
    local changed_services
    changed_services=$(bash "$script_path" "HEAD~1" "HEAD" 2>/dev/null)

    if [ $? -ne 0 ]; then
        log_warning "Failed to detect changed services"
        return 1
    fi

    echo "$changed_services"
    return 0
}

# Stop running containers (graceful)
stop_containers() {
    log_info "Stopping running containers gracefully..."
    if docker-compose ps -q | grep -q .; then
        docker-compose stop -t 30
        log_success "Containers stopped gracefully"
    else
        log_info "No running containers to stop"
    fi
}

# Build and start containers (selective or full)
start_containers() {
    local changed_services=""

    # Determine rebuild strategy
    if [ "$FULL_REBUILD" = true ] || [ "$SELECTIVE_REBUILD" = false ]; then
        log_info "Full rebuild mode enabled"
        docker-compose down --remove-orphans
        log_info "Building and starting all containers..."
        log_info "This may take several minutes..."

        if docker-compose up --build -d; then
            log_success "All containers started successfully"
        else
            log_error "Failed to start containers"
            log_error "Run './rollback.sh' to restore previous state"
            exit 1
        fi

    else
        # Selective rebuild
        log_info "Selective rebuild mode enabled"
        log_info "Detecting changed services..."

        changed_services=$(detect_changed_services)

        if [ $? -ne 0 ] || [ -z "$changed_services" ]; then
            log_warning "Could not detect changes, falling back to full rebuild"
            docker-compose down --remove-orphans
            docker-compose up --build -d || exit 1
            log_success "Full rebuild completed (fallback)"
            return 0
        fi

        log_info "Changed services: $changed_services"

        # Handle different cases
        if [ "$changed_services" = "NONE" ]; then
            log_info "No application services changed"
            log_info "Restarting existing containers..."
            docker-compose up -d --no-build

        elif [ "$changed_services" = "RESTART_ONLY" ]; then
            log_info "Only configuration files changed"
            log_info "Restarting containers without rebuild..."
            docker-compose down --remove-orphans
            docker-compose up -d --no-build

        else
            log_info "Rebuilding changed services: $changed_services"

            # Remove containers for changed services
            docker-compose rm -f $changed_services 2>/dev/null || true

            # Rebuild each changed service
            for service in $changed_services; do
                log_info "  Building $service..."
                if ! docker-compose build "$service"; then
                    log_error "Failed to build $service"
                    exit 1
                fi
            done

            # Start all services (docker-compose handles dependencies)
            log_info "Starting services..."
            if docker-compose up -d --no-build; then
                log_success "Selective rebuild completed successfully"
            else
                log_error "Failed to start containers"
                exit 1
            fi
        fi
    fi
}

# Wait for services to be healthy
wait_for_health() {
    log_info "Waiting for services to become healthy..."

    local max_attempts=60
    local attempt=0
    local all_healthy=false

    while [ $attempt -lt $max_attempts ]; do
        attempt=$((attempt + 1))

        # Check service health
        local unhealthy=$(docker-compose ps | grep -E "(starting|unhealthy)" | wc -l)

        if [ "$unhealthy" -eq 0 ]; then
            all_healthy=true
            break
        fi

        echo -ne "\rAttempt $attempt/$max_attempts - Waiting for services..."
        sleep 5
    done

    echo ""  # New line after progress

    if [ "$all_healthy" = true ]; then
        log_success "All services are healthy"
    else
        log_warning "Some services may not be fully healthy yet"
        log_info "Check status with: docker-compose ps"
    fi
}

# Verify deployment
verify_deployment() {
    log_info "Verifying deployment..."

    local failed_services=0

    # Check critical services
    services=("admin" "gateway" "parser" "redis" "opensearch")

    for service in "${services[@]}"; do
        if docker-compose ps "$service" | grep -q "Up"; then
            log_success "✓ $service is running"
        else
            log_error "✗ $service is NOT running"
            failed_services=$((failed_services + 1))
        fi
    done

    if [ $failed_services -gt 0 ]; then
        log_error "Deployment verification failed: $failed_services service(s) not running"
        log_error "Run './rollback.sh' to restore previous state"
        exit 1
    fi

    log_success "Deployment verification passed"
}

# Show deployment summary
show_summary() {
    echo ""
    echo "============================================"
    log_success "Deployment completed successfully!"
    echo "============================================"
    echo ""

    # Show rebuild mode
    if [ "$SELECTIVE_REBUILD" = true ]; then
        log_info "Deployment mode: Selective rebuild (optimized)"
    else
        log_info "Deployment mode: Full rebuild"
    fi

    echo ""
    log_info "Service URLs:"
    echo "  - Admin Panel:    http://localhost:18001"
    echo "  - API Gateway:    http://localhost:18000"
    echo "  - Parser API:     http://localhost:18002"
    echo "  - Web API:        http://localhost:18003"
    echo "  - OpenSearch:     http://localhost:19200"
    echo "  - OpenSearch UI:  http://localhost:15601"
    echo "  - PgAdmin:        http://localhost:15050"
    echo ""
    log_info "Useful commands:"
    echo "  - View logs:      docker-compose logs -f [service]"
    echo "  - Check status:   docker-compose ps"
    echo "  - Stop services:  docker-compose down"
    echo "  - Rollback:       ./rollback.sh"
    echo "  - Full rebuild:   ./deploy.sh --full-rebuild"
    echo ""
    if [ "$SKIP_BACKUP" = false ]; then
        log_info "Backup saved to: $BACKUP_FILE"
    fi
    echo "============================================"
}

# Main deployment flow
main() {
    echo "============================================"
    echo "      K101 Automated Deployment"
    echo "============================================"
    echo ""

    cd "$PROJECT_DIR"

    # Pre-deployment checks
    check_docker
    setup_backup_dir

    # Backup and update
    backup_current_state
    pull_changes

    # Deploy
    stop_containers
    start_containers
    wait_for_health
    verify_deployment

    # Success
    show_summary
}

# Run main function
main "$@"
