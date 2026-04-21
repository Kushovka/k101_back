-- Migration 015: Add link token fields to registration_requests table
-- This migration adds support for link-based registration flow where:
-- 1. Admin approves registration request
-- 2. System generates secure token
-- 3. User receives link to frontend to complete registration (username + password)

-- Add link token fields to registration_requests table
ALTER TABLE registration_requests
  ADD COLUMN IF NOT EXISTS link_token VARCHAR(64) UNIQUE DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS link_token_expires_at TIMESTAMP DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS link_token_used BOOLEAN DEFAULT FALSE;

-- Create index for link token lookup (for fast token validation)
CREATE INDEX IF NOT EXISTS idx_registration_requests_link_token
  ON registration_requests(link_token)
  WHERE link_token IS NOT NULL;

-- Comments
COMMENT ON COLUMN registration_requests.link_token IS 'Secure token for password setup link (generated on approval)';
COMMENT ON COLUMN registration_requests.link_token_expires_at IS 'Link token expiration time (24 hours from generation)';
COMMENT ON COLUMN registration_requests.link_token_used IS 'Whether the link token has been used to create account';
