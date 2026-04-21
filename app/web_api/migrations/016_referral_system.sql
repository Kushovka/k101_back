-- Migration 016: Add referral system support to users table
-- This migration adds support for referral program where:
-- 1. Each user can invite friends via unique referral link
-- 2. When new user registers via referral link, both get bonus requests
-- 3. System tracks who invited whom via referred_by field

-- Add referred_by field to users table (telegram_id of inviter)
ALTER TABLE users
  ADD COLUMN IF NOT EXISTS referred_by BIGINT DEFAULT NULL;

-- Create index for referral statistics (count referrals by inviter)
CREATE INDEX IF NOT EXISTS idx_users_referred_by
  ON users(referred_by)
  WHERE referred_by IS NOT NULL;

-- Comments
COMMENT ON COLUMN users.referred_by IS 'Telegram ID of user who invited this user (referral program)';
