-- Migration 010: Telegram Integration V2
-- Created: 2025-12-23
-- Description: New Telegram integration with registration moderation and 2FA

-- 1. Create registration_requests table
CREATE TABLE IF NOT EXISTS registration_requests (
    id SERIAL PRIMARY KEY,
    telegram_id BIGINT NOT NULL UNIQUE,
    telegram_username VARCHAR(255),
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    -- Possible values: pending, approved, rejected
    reviewed_by_admin_id INTEGER REFERENCES web_users(id) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    reviewed_at TIMESTAMP,
    rejection_reason TEXT
);

-- Create indexes for registration_requests
CREATE INDEX IF NOT EXISTS idx_registration_requests_telegram_id ON registration_requests(telegram_id);
CREATE INDEX IF NOT EXISTS idx_registration_requests_status ON registration_requests(status);
CREATE INDEX IF NOT EXISTS idx_registration_requests_created_at ON registration_requests(created_at DESC);

-- 2. Create telegram_2fa_sessions table
CREATE TABLE IF NOT EXISTS telegram_2fa_sessions (
    id SERIAL PRIMARY KEY,
    web_user_id INTEGER NOT NULL REFERENCES web_users(id) ON DELETE CASCADE,
    telegram_id BIGINT NOT NULL,
    code VARCHAR(6) NOT NULL,
    ip_address INET,
    user_agent TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMP NOT NULL,
    confirmed BOOLEAN DEFAULT FALSE,
    confirmed_at TIMESTAMP
);

-- Create indexes for telegram_2fa_sessions
CREATE INDEX IF NOT EXISTS idx_telegram_2fa_sessions_user_id ON telegram_2fa_sessions(web_user_id);
CREATE INDEX IF NOT EXISTS idx_telegram_2fa_sessions_telegram_id ON telegram_2fa_sessions(telegram_id);
CREATE INDEX IF NOT EXISTS idx_telegram_2fa_sessions_code ON telegram_2fa_sessions(code);
CREATE INDEX IF NOT EXISTS idx_telegram_2fa_sessions_expires_at ON telegram_2fa_sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_telegram_2fa_sessions_confirmed ON telegram_2fa_sessions(confirmed);

-- 3. Add required fields to web_users if not exists
ALTER TABLE web_users
  ADD COLUMN IF NOT EXISTS telegram_id BIGINT UNIQUE DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS telegram_username VARCHAR(255) DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS password_set BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS requires_2fa BOOLEAN DEFAULT TRUE;

-- Create index for telegram_id in web_users
CREATE INDEX IF NOT EXISTS idx_web_users_telegram_id ON web_users(telegram_id);

-- 4. Drop old tables from V1 if they exist
DROP TABLE IF EXISTS telegram_auth_sessions CASCADE;
DROP TABLE IF EXISTS telegram_link_tokens CASCADE;

-- Comments
COMMENT ON TABLE registration_requests IS 'Telegram registration requests requiring admin approval';
COMMENT ON TABLE telegram_2fa_sessions IS 'Active 2FA sessions for Telegram authentication';
COMMENT ON COLUMN web_users.telegram_id IS 'Linked Telegram user ID';
COMMENT ON COLUMN web_users.password_set IS 'Whether user has set a password';
COMMENT ON COLUMN web_users.requires_2fa IS 'Whether 2FA is required for this user (default: true)';
