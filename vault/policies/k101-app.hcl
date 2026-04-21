# ============================================
# K101 Application Policy
# ============================================
# Vault policy for K101 services to read secrets
# ============================================

# Allow reading application secrets
path "secret/data/k101/*" {
  capabilities = ["read", "list"]
}

# Allow reading database credentials
path "database/creds/k101-app" {
  capabilities = ["read"]
}

# Deny access to admin secrets
path "secret/data/admin/*" {
  capabilities = ["deny"]
}

# Allow token renewal
path "auth/token/renew-self" {
  capabilities = ["update"]
}

# Allow token lookup
path "auth/token/lookup-self" {
  capabilities = ["read"]
}
