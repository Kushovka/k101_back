#!/bin/bash
# ============================================
# Vault Initial Setup Script
# ============================================
# Initializes Vault, stores keys, and configures secrets
# ============================================

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

echo "============================================"
echo "  HashiCorp Vault Setup"
echo "============================================"
echo ""

VAULT_ADDR="http://localhost:8200"
KEYS_FILE="vault-keys.json"

# Check if Vault is running
if ! curl -sf "$VAULT_ADDR/v1/sys/health" > /dev/null 2>&1; then
    echo -e "${RED}Error: Vault is not running${NC}"
    echo "Start Vault first:"
    echo "  docker compose -f docker-compose.production.yaml -f docker-compose.vault.yaml up -d vault"
    exit 1
fi

# Check if already initialized
if curl -sf "$VAULT_ADDR/v1/sys/init" | grep -q '"initialized":true'; then
    echo -e "${YELLOW}Vault is already initialized${NC}"
    echo ""

    if [ -f "$KEYS_FILE" ]; then
        echo "Unseal keys found in: $KEYS_FILE"
        echo "Root token: $(jq -r '.root_token' $KEYS_FILE)"
    else
        echo -e "${RED}Warning: $KEYS_FILE not found!${NC}"
        echo "You need the unseal keys and root token to access Vault"
    fi
    exit 0
fi

# Initialize Vault
echo -e "${YELLOW}Initializing Vault...${NC}"
INIT_OUTPUT=$(curl -sf -X POST "$VAULT_ADDR/v1/sys/init" \
    -H "Content-Type: application/json" \
    -d '{
        "secret_shares": 5,
        "secret_threshold": 3
    }')

# Save keys to file
echo "$INIT_OUTPUT" > "$KEYS_FILE"
chmod 600 "$KEYS_FILE"

echo -e "${GREEN}✓ Vault initialized${NC}"
echo "Keys saved to: $KEYS_FILE"
echo ""

# Extract keys
ROOT_TOKEN=$(echo "$INIT_OUTPUT" | jq -r '.root_token')
UNSEAL_KEY_1=$(echo "$INIT_OUTPUT" | jq -r '.keys[0]')
UNSEAL_KEY_2=$(echo "$INIT_OUTPUT" | jq -r '.keys[1]')
UNSEAL_KEY_3=$(echo "$INIT_OUTPUT" | jq -r '.keys[2]')

# Unseal Vault
echo -e "${YELLOW}Unsealing Vault (3 of 5 keys)...${NC}"

curl -sf -X POST "$VAULT_ADDR/v1/sys/unseal" \
    -H "Content-Type: application/json" \
    -d "{\"key\": \"$UNSEAL_KEY_1\"}" > /dev/null

curl -sf -X POST "$VAULT_ADDR/v1/sys/unseal" \
    -H "Content-Type: application/json" \
    -d "{\"key\": \"$UNSEAL_KEY_2\"}" > /dev/null

curl -sf -X POST "$VAULT_ADDR/v1/sys/unseal" \
    -H "Content-Type: application/json" \
    -d "{\"key\": \"$UNSEAL_KEY_3\"}" > /dev/null

echo -e "${GREEN}✓ Vault unsealed${NC}"
echo ""

# Enable KV secrets engine
echo -e "${YELLOW}Enabling KV secrets engine...${NC}"
curl -sf -X POST "$VAULT_ADDR/v1/sys/mounts/secret" \
    -H "X-Vault-Token: $ROOT_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{
        "type": "kv-v2",
        "description": "K101 application secrets"
    }' > /dev/null

echo -e "${GREEN}✓ KV engine enabled at: secret/${NC}"
echo ""

# Load K101 secrets from .env.production
if [ -f .env.production ]; then
    echo -e "${YELLOW}Loading secrets from .env.production...${NC}"

    # Example: Store PostgreSQL password
    POSTGRES_PASSWORD=$(grep POSTGRES_PASSWORD .env.production | cut -d= -f2)
    curl -sf -X POST "$VAULT_ADDR/v1/secret/data/k101/database" \
        -H "X-Vault-Token: $ROOT_TOKEN" \
        -H "Content-Type: application/json" \
        -d "{\"data\": {\"password\": \"$POSTGRES_PASSWORD\"}}" > /dev/null

    echo -e "${GREEN}✓ Database credentials stored${NC}"
fi

# Create K101 application policy
echo -e "${YELLOW}Creating application policy...${NC}"
curl -sf -X PUT "$VAULT_ADDR/v1/sys/policies/acl/k101-app" \
    -H "X-Vault-Token: $ROOT_TOKEN" \
    -H "Content-Type: application/json" \
    -d "{\"policy\": \"$(cat vault/policies/k101-app.hcl | sed 's/\"/\\\"/g' | tr '\n' ' ')\"}" > /dev/null

echo -e "${GREEN}✓ Policy created: k101-app${NC}"
echo ""

# Create application token
echo -e "${YELLOW}Creating application token...${NC}"
APP_TOKEN_OUTPUT=$(curl -sf -X POST "$VAULT_ADDR/v1/auth/token/create" \
    -H "X-Vault-Token: $ROOT_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{
        "policies": ["k101-app"],
        "ttl": "768h",
        "renewable": true,
        "display_name": "k101-application"
    }')

APP_TOKEN=$(echo "$APP_TOKEN_OUTPUT" | jq -r '.auth.client_token')
echo "$APP_TOKEN" > vault-app-token.txt
chmod 600 vault-app-token.txt

echo -e "${GREEN}✓ Application token created${NC}"
echo ""

# Summary
echo "============================================"
echo -e "${GREEN}Vault setup complete!${NC}"
echo "============================================"
echo ""
echo "🔐 Important files (keep secure!):"
echo "  - vault-keys.json       (5 unseal keys + root token)"
echo "  - vault-app-token.txt   (application token)"
echo ""
echo "📝 Vault information:"
echo "  - URL:          $VAULT_ADDR"
echo "  - Root Token:   $ROOT_TOKEN"
echo "  - App Token:    $APP_TOKEN"
echo ""
echo "🔧 Next steps:"
echo "  1. Backup vault-keys.json to secure location"
echo "  2. Use app token in K101 services (VAULT_TOKEN env var)"
echo "  3. Store remaining secrets: JWT_SECRET, API keys, etc."
echo ""
echo "📖 Useful commands:"
echo "  - Read secret:    vault kv get secret/k101/database"
echo "  - Write secret:   vault kv put secret/k101/jwt key=\$JWT_SECRET"
echo "  - List secrets:   vault kv list secret/k101"
echo ""
echo "⚠  Remember: Vault must be unsealed after every restart!"
echo "   Auto-unseal: Configure AWS KMS or similar in production"
echo ""
