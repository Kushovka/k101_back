#!/bin/bash
# Generate self-signed SSL certificate for development/initial setup.
# Replace with Let's Encrypt for production.

SSL_DIR="$(dirname "$0")/ssl"
mkdir -p "$SSL_DIR"

openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
    -keyout "$SSL_DIR/privkey.pem" \
    -out "$SSL_DIR/fullchain.pem" \
    -subj "/C=RU/ST=Moscow/L=Moscow/O=K101/CN=localhost"

echo "Self-signed certificate generated in $SSL_DIR"
echo "For production, use Let's Encrypt:"
echo "  certbot certonly --webroot -w /var/www/certbot -d yourdomain.com"
