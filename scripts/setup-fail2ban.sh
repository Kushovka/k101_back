#!/bin/bash
# ============================================
# Fail2ban Setup Script for K101
# ============================================
# Protects against brute-force attacks on:
# - Login endpoints
# - API rate limiting violations
# - Nginx 403/404 floods
# ============================================

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

echo "============================================"
echo "  Fail2ban Setup for K101"
echo "============================================"
echo ""

# Check if running as root
if [ "$EUID" -ne 0 ]; then
    echo -e "${RED}Please run as root (sudo)${NC}"
    exit 1
fi

# Install Fail2ban
if ! command -v fail2ban-client &> /dev/null; then
    echo -e "${YELLOW}Installing Fail2ban...${NC}"
    apt-get update
    apt-get install -y fail2ban
else
    echo -e "${GREEN}✓ Fail2ban already installed${NC}"
fi

# Create custom filter for K101 login failures
echo ""
echo -e "${YELLOW}Creating custom Fail2ban filters...${NC}"

# Filter for Web API login failures
cat > /etc/fail2ban/filter.d/k101-webapi.conf << 'EOF'
# Fail2ban filter for K101 Web API login failures
[Definition]
failregex = ^.* "POST /api/v1/auth/login HTTP.*" 401 .* <HOST>
            ^.* Login failed for user .* from <HOST>
            ^.* Invalid credentials from <HOST>
ignoreregex =
EOF

# Filter for API rate limiting
cat > /etc/fail2ban/filter.d/k101-ratelimit.conf << 'EOF'
# Fail2ban filter for K101 API rate limiting violations
[Definition]
failregex = limiting requests, excess:.* by zone "api",.* client: <HOST>
            limiting requests, excess:.* by zone "search",.* client: <HOST>
ignoreregex =
EOF

echo -e "${GREEN}✓ Custom filters created${NC}"

# Create jail configuration
echo ""
echo -e "${YELLOW}Creating Fail2ban jail configuration...${NC}"

cat > /etc/fail2ban/jail.d/k101.conf << 'EOF'
# ============================================
# K101 Production Fail2ban Configuration
# ============================================

[DEFAULT]
# Ban time: 1 hour (3600 seconds)
bantime = 3600

# Find time: 10 minutes (600 seconds)
findtime = 600

# Max retries before ban
maxretry = 5

# Action: ban via iptables and send email (configure email below)
action = %(action_mwl)s

# Email alerts (configure SMTP in /etc/fail2ban/jail.local)
# destemail = admin@your-domain.com
# sender = fail2ban@your-domain.com

# ============================================
# K101 Web API Login Protection
# ============================================
[k101-webapi]
enabled = true
port = http,https
filter = k101-webapi
logpath = /var/log/nginx/access.log
maxretry = 5
findtime = 600
bantime = 3600

# ============================================
# K101 API Rate Limit Protection
# ============================================
[k101-ratelimit]
enabled = true
port = http,https
filter = k101-ratelimit
logpath = /var/log/nginx/error.log
maxretry = 10
findtime = 300
bantime = 1800

# ============================================
# Nginx General Protection
# ============================================
[nginx-http-auth]
enabled = true
port = http,https
logpath = /var/log/nginx/error.log

[nginx-limit-req]
enabled = true
port = http,https
filter = nginx-limit-req
logpath = /var/log/nginx/error.log
maxretry = 10
findtime = 300
bantime = 1800

[nginx-botsearch]
enabled = true
port = http,https
logpath = /var/log/nginx/access.log
maxretry = 10

# ============================================
# SSH Protection (if SSH is exposed)
# ============================================
[sshd]
enabled = true
port = ssh
logpath = /var/log/auth.log
maxretry = 3
findtime = 600
bantime = 7200  # 2 hours for SSH brute-force

EOF

echo -e "${GREEN}✓ Jail configuration created${NC}"

# Restart Fail2ban
echo ""
echo -e "${YELLOW}Restarting Fail2ban...${NC}"
systemctl enable fail2ban
systemctl restart fail2ban

# Wait for Fail2ban to start
sleep 2

# Show status
echo ""
echo "============================================"
echo -e "${GREEN}Fail2ban setup complete${NC}"
echo "============================================"
echo ""
echo "Active jails:"
fail2ban-client status

echo ""
echo "Useful commands:"
echo "  - Check status:           fail2ban-client status"
echo "  - Check jail:             fail2ban-client status k101-webapi"
echo "  - Unban IP:               fail2ban-client set k101-webapi unbanip 1.2.3.4"
echo "  - View banned IPs:        iptables -L -n | grep DROP"
echo "  - Tail fail2ban log:      tail -f /var/log/fail2ban.log"
echo ""
echo "Configuration files:"
echo "  - Filters:                /etc/fail2ban/filter.d/k101-*.conf"
echo "  - Jails:                  /etc/fail2ban/jail.d/k101.conf"
echo ""
echo "⚠  Make sure Nginx logs are accessible:"
echo "  - /var/log/nginx/access.log"
echo "  - /var/log/nginx/error.log"
echo ""
