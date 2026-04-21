#!/bin/bash
# ============================================
# Let's Encrypt Initial Setup Script
# ============================================
# This script obtains the first SSL certificate from Let's Encrypt
# After this, Certbot container will auto-renew every 12 hours
# ============================================

set -e

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo "============================================"
echo "  Let's Encrypt SSL Certificate Setup"
echo "============================================"
echo ""

# Load environment variables
if [ ! -f .env.production ]; then
    echo -e "${RED}Error: .env.production not found!${NC}"
    echo "Please create .env.production from .env.production.example"
    exit 1
fi

source .env.production

# Check SERVER_DOMAIN is set
if [ -z "$SERVER_DOMAIN" ] || [ "$SERVER_DOMAIN" = "localhost" ]; then
    echo -e "${RED}Error: SERVER_DOMAIN is not set or set to localhost${NC}"
    echo "Please set SERVER_DOMAIN in .env.production to your actual domain"
    echo "Example: SERVER_DOMAIN=example.com"
    exit 1
fi

echo -e "${BLUE}Domain: ${SERVER_DOMAIN}${NC}"
echo ""

# Check if Nginx is running
if ! docker compose -f docker-compose.production.yaml ps nginx | grep -q "Up"; then
    echo -e "${YELLOW}Starting Nginx...${NC}"
    docker compose -f docker-compose.production.yaml up -d nginx
    sleep 5
fi

# Verify domain points to this server
echo -e "${BLUE}Checking DNS...${NC}"
DOMAIN_IP=$(dig +short "$SERVER_DOMAIN" | tail -1)
if [ -z "$DOMAIN_IP" ]; then
    echo -e "${RED}Warning: Could not resolve $SERVER_DOMAIN${NC}"
    echo "Make sure your domain DNS points to this server's IP"
    echo ""
    read -p "Continue anyway? (y/N) " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        exit 1
    fi
else
    echo -e "${GREEN}Domain resolves to: $DOMAIN_IP${NC}"
fi

# Request certificate
echo ""
echo -e "${BLUE}Requesting SSL certificate from Let's Encrypt...${NC}"
echo "This may take a minute..."
echo ""

docker compose -f docker-compose.production.yaml run --rm certbot certonly \
    --webroot \
    --webroot-path=/var/www/certbot \
    --email "${LETSENCRYPT_EMAIL:-admin@${SERVER_DOMAIN}}" \
    --agree-tos \
    --no-eff-email \
    -d "$SERVER_DOMAIN"

if [ $? -eq 0 ]; then
    echo ""
    echo -e "${GREEN}✓ Certificate obtained successfully!${NC}"

    # Create symlinks in nginx/ssl directory
    echo -e "${BLUE}Creating symlinks...${NC}"
    mkdir -p nginx/ssl
    docker compose -f docker-compose.production.yaml run --rm certbot \
        sh -c "ln -sf /etc/letsencrypt/live/${SERVER_DOMAIN}/fullchain.pem /etc/nginx/ssl/fullchain.pem && \
               ln -sf /etc/letsencrypt/live/${SERVER_DOMAIN}/privkey.pem /etc/nginx/ssl/privkey.pem"

    # Reload Nginx
    echo -e "${BLUE}Reloading Nginx...${NC}"
    docker compose -f docker-compose.production.yaml exec nginx nginx -s reload

    echo ""
    echo "============================================"
    echo -e "${GREEN}Let's Encrypt setup complete!${NC}"
    echo "============================================"
    echo ""
    echo "Certificate details:"
    echo "  Domain: $SERVER_DOMAIN"
    echo "  Valid for: 90 days"
    echo "  Auto-renewal: Every 12 hours (via Certbot container)"
    echo ""
    echo "Certificate files:"
    echo "  - /etc/letsencrypt/live/${SERVER_DOMAIN}/fullchain.pem"
    echo "  - /etc/letsencrypt/live/${SERVER_DOMAIN}/privkey.pem"
    echo ""
    echo "Next steps:"
    echo "  1. Verify HTTPS works: https://${SERVER_DOMAIN}"
    echo "  2. Check auto-renewal: docker compose -f docker-compose.production.yaml logs -f certbot"
    echo ""
else
    echo ""
    echo -e "${RED}✗ Certificate request failed!${NC}"
    echo ""
    echo "Common issues:"
    echo "  1. Domain does not point to this server"
    echo "  2. Port 80 is not accessible from the internet"
    echo "  3. Firewall blocking HTTP traffic"
    echo ""
    echo "Debug steps:"
    echo "  1. Check DNS: dig +short $SERVER_DOMAIN"
    echo "  2. Test HTTP: curl http://$SERVER_DOMAIN/.well-known/acme-challenge/test"
    echo "  3. Check firewall: ufw status"
    echo ""
    exit 1
fi
