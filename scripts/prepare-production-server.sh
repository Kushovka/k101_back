#!/bin/bash
# ============================================
# K101 Production Server Preparation Script
# ============================================
# Server: 2x Intel Xeon Silver 4316 (40 cores)
# RAM: 125 GB
# Storage: sda 14.6TB HDD RAID10 → /data | sdb 890GB → / (system)
# ============================================

set -e

echo "============================================"
echo "K101 Production Server Preparation"
echo "============================================"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Check if running as root
if [ "$EUID" -ne 0 ]; then
    echo -e "${RED}Please run as root${NC}"
    exit 1
fi

# ============================================
# 1. System Tuning
# ============================================
echo -e "\n${YELLOW}[1/6] Applying system tuning...${NC}"

# Create sysctl config for production
cat > /etc/sysctl.d/99-k101-production.conf << 'EOF'
# K101 Production Tuning

# Virtual memory
vm.swappiness=10
vm.dirty_ratio=40
vm.dirty_background_ratio=10
vm.overcommit_memory=1
vm.max_map_count=262144

# Network tuning
net.core.somaxconn=65535
net.core.netdev_max_backlog=65535
net.ipv4.tcp_max_syn_backlog=65535
net.ipv4.tcp_fin_timeout=15
net.ipv4.tcp_tw_reuse=1
net.ipv4.tcp_keepalive_time=600
net.ipv4.tcp_keepalive_intvl=60
net.ipv4.tcp_keepalive_probes=3

# File descriptors
fs.file-max=2097152
fs.nr_open=2097152
fs.inotify.max_user_watches=524288
fs.inotify.max_user_instances=512
EOF

sysctl -p /etc/sysctl.d/99-k101-production.conf

# Limits config
cat > /etc/security/limits.d/99-k101.conf << 'EOF'
* soft nofile 1048576
* hard nofile 1048576
* soft nproc 65535
* hard nproc 65535
* soft memlock unlimited
* hard memlock unlimited
EOF

echo -e "${GREEN}System tuning applied${NC}"

# ============================================
# 2. Verify /data mount
# ============================================
echo -e "\n${YELLOW}[2/6] Verifying /data mount (sda RAID10)...${NC}"

if mountpoint -q /data; then
    echo -e "${GREEN}/data is mounted:${NC}"
    df -h /data
else
    echo -e "${RED}ERROR: /data is not mounted!${NC}"
    echo "Expected: sda (14.6TB RAID10) mounted at /data"
    echo "Check: lsblk && cat /etc/fstab"
    exit 1
fi

# ============================================
# 3. Create Directory Structure
# ============================================
echo -e "\n${YELLOW}[3/6] Creating directory structure...${NC}"

# All data under /data/k101/
mkdir -p /data/k101/opensearch_data
mkdir -p /data/k101/ssd_cache
mkdir -p /data/k101/pg_data
mkdir -p /data/k101/redis_data
mkdir -p /data/k101/minio_data
mkdir -p /data/k101/opensearch_snapshots
mkdir -p /data/k101/temp_data
mkdir -p /data/k101/failed_files
mkdir -p /data/k101/ollama_models

# OpenSearch requires uid 1000
chown -R 1000:1000 /data/k101/opensearch_data
chown -R 1000:1000 /data/k101/opensearch_snapshots
chmod 755 /data/k101/opensearch_data

# Other dirs writable by docker containers
chown -R 1000:1000 /data/k101

echo -e "${GREEN}Directory structure created under /data/k101/${NC}"

# ============================================
# 4. Install Docker & Docker Compose
# ============================================
echo -e "\n${YELLOW}[4/6] Checking Docker installation...${NC}"

if command -v docker &> /dev/null; then
    echo -e "${GREEN}Docker is already installed${NC}"
    docker --version
else
    echo "Installing Docker..."
    curl -fsSL https://get.docker.com | sh
    systemctl enable docker
    systemctl start docker
    echo -e "${GREEN}Docker installed${NC}"
fi

if command -v docker-compose &> /dev/null || docker compose version &> /dev/null; then
    echo -e "${GREEN}Docker Compose is available${NC}"
else
    echo "Installing Docker Compose plugin..."
    apt-get update && apt-get install -y docker-compose-plugin
fi

# ============================================
# 5. GPU check (informational only — no GPU on this server)
# ============================================
echo -e "\n${YELLOW}[5/6] Checking GPU...${NC}"

if command -v nvidia-smi &> /dev/null; then
    echo -e "${GREEN}NVIDIA GPU detected (unexpected):${NC}"
    nvidia-smi --query-gpu=name --format=csv,noheader
    echo -e "${YELLOW}NOTE: GPU devices block is disabled in docker-compose.production.yaml${NC}"
else
    echo -e "${GREEN}No GPU — Ollama runs on CPU (gemma3:4b ~3.5GB RAM)${NC}"
fi

# ============================================
# 6. Verify Setup
# ============================================
echo -e "\n${YELLOW}[6/6] Verifying setup...${NC}"

echo ""
echo "Disk space:"
df -h /data 2>/dev/null || echo "/data not mounted"

echo ""
echo "Memory:"
free -h

echo ""
echo "CPU:"
lscpu | grep -E "^(CPU\(s\)|Model name|Thread)"

echo ""
echo "============================================"
echo -e "${GREEN}Server preparation complete!${NC}"
echo "============================================"
echo ""
echo "Next steps:"
echo "1. Clone project: git clone <repo> /opt/k101 && cd /opt/k101 && git checkout production"
echo "2. Configure secrets: cp .env.production.example .env.production && nano .env.production"
echo "3. Setup secrets storage: sudo bash scripts/setup-secrets.sh"
echo "4. Setup SSL: bash nginx/generate-self-signed-cert.sh  (or scripts/setup-letsencrypt.sh)"
echo "5. Start: docker compose -f docker-compose.production.yaml up -d"
echo ""
echo "Estimated resource usage:"
echo "  - OpenSearch: ~38GB RAM (26GB heap + overhead)"
echo "  - Celery Workers: ~20-25GB RAM (24 workers)"
echo "  - PostgreSQL: ~10GB RAM"
echo "  - Redis: ~3GB RAM"
echo "  - Ollama (CPU): ~4GB RAM"
echo "  - Other services: ~5GB RAM"
echo "  - Total peak: ~80-100GB / 125GB available"
echo ""
