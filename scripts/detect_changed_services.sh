#!/bin/bash
# ============================================
# Detect Changed Services Script
# ============================================
# This script analyzes git changes and determines which Docker services need to be rebuilt
# Usage: ./detect_changed_services.sh [base_commit]
# Output: Space-separated list of service names

set -e

# Configuration
BASE_COMMIT="${1:-origin/main}"
CURRENT_COMMIT="${2:-HEAD}"

# Color codes for output (optional, for debugging)
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

# Debug mode (set DEBUG=1 to enable verbose output)
DEBUG="${DEBUG:-0}"

debug() {
    if [ "$DEBUG" = "1" ]; then
        echo -e "${BLUE}[DEBUG]${NC} $1" >&2
    fi
}

# Get list of changed files
get_changed_files() {
    # Check if commits are the same
    if [ "$BASE_COMMIT" = "$CURRENT_COMMIT" ]; then
        debug "Base and current commits are identical - no changes"
        echo ""
        return
    fi

    # Try to get changed files between commits
    if git rev-parse --verify "$BASE_COMMIT" >/dev/null 2>&1; then
        debug "Comparing $BASE_COMMIT...$CURRENT_COMMIT"
        git diff --name-only "$BASE_COMMIT" "$CURRENT_COMMIT" 2>/dev/null || echo ""
    else
        # If base commit doesn't exist, get all tracked files
        debug "Base commit not found, using all tracked files"
        git ls-files 2>/dev/null || echo ""
    fi
}

# Determine which services need to be rebuilt based on changed files
determine_services() {
    local changed_files="$1"
    local services=()

    # Track what was changed
    local parser_changed=false
    local gateway_changed=false
    local web_api_changed=false
    local admin_changed=false
    local telegram_bot_changed=false
    local cors_proxy_changed=false
    local docker_compose_changed=false
    local env_changed=false

    debug "Analyzing changed files..."

    # Analyze each changed file
    while IFS= read -r file; do
        [ -z "$file" ] && continue

        debug "  File: $file"

        # Parser service (also affects celery_worker and auto_import)
        if [[ "$file" =~ ^app/parser/ ]] || [[ "$file" =~ ^celery_app\.py$ ]]; then
            parser_changed=true
            debug "    → Parser service affected"
        fi

        # Gateway service (also affects admin due to dependency)
        if [[ "$file" =~ ^app/gateway/ ]]; then
            gateway_changed=true
            debug "    → Gateway service affected"
        fi

        # Web API service
        if [[ "$file" =~ ^app/web_api/ ]]; then
            web_api_changed=true
            debug "    → Web API service affected"
        fi

        # Admin service
        if [[ "$file" =~ ^app/admin/ ]]; then
            admin_changed=true
            debug "    → Admin service affected"
        fi

        # Telegram Bot service
        if [[ "$file" =~ ^app/telegram_bot/ ]]; then
            telegram_bot_changed=true
            debug "    → Telegram Bot service affected"
        fi

        # CORS Proxy service
        if [[ "$file" =~ ^app/cors_proxy/ ]]; then
            cors_proxy_changed=true
            debug "    → CORS Proxy service affected"
        fi

        # Docker Compose changes - rebuild ALL services
        if [[ "$file" =~ ^docker-compose.*\.ya?ml$ ]]; then
            docker_compose_changed=true
            debug "    → Docker Compose changed - ALL services affected"
        fi

        # Environment file changes - restart without rebuild
        if [[ "$file" =~ ^\.env ]]; then
            env_changed=true
            debug "    → Environment file changed"
        fi

    done <<< "$changed_files"

    # Build service list based on changes
    if [ "$docker_compose_changed" = true ]; then
        # If docker-compose.yaml changed, rebuild everything
        services=(
            "admin" "gateway" "parser" "web_api" "telegram_bot"
            "web_api_proxy" "admin_proxy" "celery_worker"
            "webapi_db_init" "webapi_migrations" "opensearch_init" "entities_index_init"
        )
        debug "Docker Compose changed - rebuilding ALL services"
    else
        # Selective rebuild based on changes

        # Parser changes affect parser, celery_worker, auto_import, and init containers
        if [ "$parser_changed" = true ]; then
            services+=("parser" "celery_worker" "opensearch_init" "entities_index_init")
            # auto_import is profile-based, handled separately but uses same code
            debug "Adding: parser, celery_worker, opensearch_init, entities_index_init"
        fi

        # Gateway changes affect gateway and admin (admin depends on gateway)
        if [ "$gateway_changed" = true ]; then
            services+=("gateway" "admin")
            debug "Adding: gateway, admin"
        fi

        # Web API changes (includes init and migration containers)
        if [ "$web_api_changed" = true ]; then
            services+=("web_api" "webapi_db_init" "webapi_migrations")
            debug "Adding: web_api, webapi_db_init, webapi_migrations"
        fi

        # Admin changes (may already be added by gateway)
        if [ "$admin_changed" = true ] && [[ ! " ${services[@]} " =~ " admin " ]]; then
            services+=("admin")
            debug "Adding: admin"
        fi

        # Telegram Bot changes
        if [ "$telegram_bot_changed" = true ]; then
            services+=("telegram_bot")
            debug "Adding: telegram_bot"
        fi

        # CORS Proxy changes affect both proxies
        if [ "$cors_proxy_changed" = true ]; then
            services+=("web_api_proxy" "admin_proxy")
            debug "Adding: web_api_proxy, admin_proxy"
        fi
    fi

    # Remove duplicates and sort
    services=($(printf '%s\n' "${services[@]}" | sort -u))

    # Output results
    if [ ${#services[@]} -eq 0 ]; then
        if [ "$env_changed" = true ]; then
            debug "Only environment files changed - restart without rebuild"
            echo "RESTART_ONLY"
        else
            debug "No application services need rebuild"
            echo "NONE"
        fi
    else
        debug "Services to rebuild: ${services[*]}"
        echo "${services[*]}"
    fi
}

# Main execution
main() {
    debug "=== Detect Changed Services ==="
    debug "Base: $BASE_COMMIT, Current: $CURRENT_COMMIT"

    local changed_files
    changed_files=$(get_changed_files)

    if [ -z "$changed_files" ]; then
        debug "No files changed"
        echo "NONE"
        exit 0
    fi

    debug "Changed files count: $(echo "$changed_files" | wc -l)"

    determine_services "$changed_files"
}

# Run main function
main "$@"
