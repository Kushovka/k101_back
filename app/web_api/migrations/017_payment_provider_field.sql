-- Migration: Add provider field to crypto_payments table
-- Date: 2025-01-19
-- Description: Adds provider field to support multiple payment gateways (CryptoCloud, BitHide)

-- Add provider column with default value for existing records
ALTER TABLE crypto_payments
ADD COLUMN IF NOT EXISTS provider VARCHAR(50) NOT NULL DEFAULT 'cryptocloud';

-- Create index for provider field
CREATE INDEX IF NOT EXISTS idx_crypto_payments_provider ON crypto_payments(provider);

-- Update comment on table
COMMENT ON TABLE crypto_payments IS 'Криптовалютные платежи через CryptoCloud/BitHide/Plisio';
COMMENT ON COLUMN crypto_payments.provider IS 'Payment provider: cryptocloud, bithide, or plisio';
