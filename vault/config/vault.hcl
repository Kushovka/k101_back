# ============================================
# Vault Server Configuration
# ============================================
# Production configuration for HashiCorp Vault
# ============================================

# Storage backend (file-based for simplicity)
# For production, consider using Consul or cloud storage
storage "file" {
  path = "/vault/data"
}

# HTTP listener
listener "tcp" {
  address = "0.0.0.0:8200"
  tls_disable = 1  # Enable TLS in production!

  # For production with TLS:
  # tls_disable = 0
  # tls_cert_file = "/vault/config/vault.crt"
  # tls_key_file = "/vault/config/vault.key"
}

# API address
api_addr = "http://0.0.0.0:8200"

# Cluster address (for HA setup)
cluster_addr = "http://0.0.0.0:8201"

# UI
ui = true

# Telemetry (optional)
telemetry {
  prometheus_retention_time = "30s"
  disable_hostname = true
}

# Logging
log_level = "Info"
log_format = "json"

# Disable mlock (for Docker)
disable_mlock = true

# Seal configuration (auto-unseal in production)
# For AWS KMS:
# seal "awskms" {
#   region = "us-east-1"
#   kms_key_id = "your-kms-key-id"
# }

# Maximum lease TTL
max_lease_ttl = "768h"  # 32 days
default_lease_ttl = "168h"  # 7 days
