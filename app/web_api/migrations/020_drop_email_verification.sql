-- Drop legacy email verification
ALTER TABLE web_users DROP COLUMN IF EXISTS is_email_verified;
DROP TABLE IF EXISTS email_verification_tokens;
