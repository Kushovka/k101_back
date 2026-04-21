-- CryptoCloud Payment Integration
-- Author: K101 Team
-- Date: 2026-01-07

-- Payment status enum
DO $$ BEGIN
    CREATE TYPE payment_status AS ENUM (
        'pending',
        'processing',
        'completed',
        'failed',
        'cancelled',
        'expired'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Crypto payments table
CREATE TABLE IF NOT EXISTS crypto_payments (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES web_users(id) ON DELETE CASCADE,

    -- CryptoCloud identifiers
    invoice_id VARCHAR(255) NOT NULL UNIQUE,
    order_id VARCHAR(255) NOT NULL UNIQUE,

    -- Payment amounts
    amount_fiat NUMERIC(10, 2) NOT NULL,
    currency VARCHAR(10) NOT NULL,
    amount_crypto NUMERIC(20, 8),
    crypto_currency VARCHAR(20),

    -- Status
    status payment_status NOT NULL DEFAULT 'pending',

    -- URLs and addresses
    payment_url TEXT NOT NULL,
    crypto_address VARCHAR(255),

    -- Timestamps
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMP WITH TIME ZONE,
    paid_at TIMESTAMP WITH TIME ZONE,
    confirmed_at TIMESTAMP WITH TIME ZONE,

    -- Metadata
    user_agent TEXT,
    ip_address VARCHAR(45)
);

-- Indexes for crypto_payments
CREATE INDEX IF NOT EXISTS idx_crypto_payments_user_id ON crypto_payments(user_id);
CREATE INDEX IF NOT EXISTS idx_crypto_payments_invoice_id ON crypto_payments(invoice_id);
CREATE INDEX IF NOT EXISTS idx_crypto_payments_order_id ON crypto_payments(order_id);
CREATE INDEX IF NOT EXISTS idx_crypto_payments_status ON crypto_payments(status);
CREATE INDEX IF NOT EXISTS idx_crypto_payments_created_at ON crypto_payments(created_at);

-- Webhook logs table
CREATE TABLE IF NOT EXISTS crypto_webhook_logs (
    id SERIAL PRIMARY KEY,
    invoice_id VARCHAR(255) NOT NULL,
    status VARCHAR(50) NOT NULL,
    payload JSONB NOT NULL,
    signature_valid BOOLEAN NOT NULL,
    processed BOOLEAN NOT NULL DEFAULT FALSE,
    error_message TEXT,
    received_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMP WITH TIME ZONE
);

-- Indexes for crypto_webhook_logs
CREATE INDEX IF NOT EXISTS idx_webhook_logs_invoice_id ON crypto_webhook_logs(invoice_id);
CREATE INDEX IF NOT EXISTS idx_webhook_logs_received_at ON crypto_webhook_logs(received_at);
CREATE INDEX IF NOT EXISTS idx_webhook_logs_processed ON crypto_webhook_logs(processed);

-- Comments
COMMENT ON TABLE crypto_payments IS 'CryptoCloud.plus payment transactions';
COMMENT ON TABLE crypto_webhook_logs IS 'Audit log for CryptoCloud webhooks';
COMMENT ON COLUMN crypto_payments.invoice_id IS 'CryptoCloud invoice UUID';
COMMENT ON COLUMN crypto_payments.order_id IS 'Our unique order ID (format: PAY_{user_id}_{timestamp}_{random})';
COMMENT ON COLUMN crypto_payments.amount_fiat IS 'Amount in fiat currency (RUB or USD)';
COMMENT ON COLUMN crypto_payments.amount_crypto IS 'Amount paid in crypto (filled after payment)';
COMMENT ON COLUMN crypto_payments.crypto_currency IS 'Cryptocurrency used (BTC, ETH, USDT_TRC20, etc.)';
