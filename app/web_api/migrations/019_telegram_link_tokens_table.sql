-- Migration 019: Create telegram_link_tokens table
-- This table stores tokens for linking existing web accounts to Telegram accounts.
-- Flow:
-- 1. User with web account calls POST /users/link-telegram
-- 2. System generates secure token and stores it here
-- 3. User clicks deep link to Telegram bot
-- 4. Bot calls internal API to verify token and link accounts

CREATE TABLE IF NOT EXISTS telegram_link_tokens (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES web_users(id) ON DELETE CASCADE,
    token VARCHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    is_used BOOLEAN NOT NULL DEFAULT FALSE,
    linked_telegram_id BIGINT DEFAULT NULL,
    linked_at TIMESTAMP WITH TIME ZONE DEFAULT NULL
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_telegram_link_tokens_user_id
    ON telegram_link_tokens(user_id);

CREATE INDEX IF NOT EXISTS idx_telegram_link_tokens_token
    ON telegram_link_tokens(token);

CREATE INDEX IF NOT EXISTS idx_telegram_link_tokens_expires_at
    ON telegram_link_tokens(expires_at);

CREATE INDEX IF NOT EXISTS idx_telegram_link_tokens_is_used
    ON telegram_link_tokens(is_used);

-- Comments
COMMENT ON TABLE telegram_link_tokens IS 'Tokens for linking existing web accounts to Telegram';
COMMENT ON COLUMN telegram_link_tokens.user_id IS 'Web user requesting Telegram link';
COMMENT ON COLUMN telegram_link_tokens.token IS 'Secure token for Telegram linking (URL-safe)';
COMMENT ON COLUMN telegram_link_tokens.expires_at IS 'Token expiration (15 minutes from creation)';
COMMENT ON COLUMN telegram_link_tokens.is_used IS 'Whether token was used for linking';
COMMENT ON COLUMN telegram_link_tokens.linked_telegram_id IS 'Telegram ID after successful linking';
COMMENT ON COLUMN telegram_link_tokens.linked_at IS 'Timestamp when linking was completed';
