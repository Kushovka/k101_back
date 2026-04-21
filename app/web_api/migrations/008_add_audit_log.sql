-- ============================================
-- Migration: Add Audit Log Table for GDPR Compliance
-- ============================================
-- Created: 2026-02-18
-- Description: Audit log for tracking all operations on personal data
-- ============================================

-- Create audit_action enum (idempotent)
DO $$ BEGIN
    CREATE TYPE audit_action AS ENUM (
        -- Search operations
        'search_name',
        'search_phone',
        'search_email',
        'search_universal',
        -- Data access
        'view_entity',
        'view_dossier',
        'download_dossier',
        -- Data modification
        'create_entity',
        'update_entity',
        'delete_entity',
        'merge_entities',
        -- File operations
        'upload_file',
        'delete_file',
        'download_file',
        -- GDPR operations
        'data_export',
        'data_delete_request',
        -- Admin operations
        'user_create',
        'user_update',
        'user_delete',
        'role_change',
        -- Authentication
        'login',
        'logout',
        'password_change'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Create audit_logs table
CREATE TABLE IF NOT EXISTS audit_logs (
    id SERIAL PRIMARY KEY,

    -- Who performed the action
    user_id INTEGER REFERENCES web_users(id) ON DELETE SET NULL,
    username VARCHAR(255),  -- Preserved even if user deleted

    -- What action
    action audit_action NOT NULL,

    -- What entity
    entity_id VARCHAR(64),
    raw_file_id VARCHAR(64),

    -- Search details
    search_query TEXT,
    results_count INTEGER,

    -- Request metadata
    ip_address VARCHAR(45),  -- IPv6 support
    user_agent VARCHAR(512),

    -- Timestamps
    timestamp TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),

    -- Additional metadata
    metadata JSONB,

    -- Success/failure
    success BOOLEAN NOT NULL DEFAULT TRUE,
    error_message TEXT
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_audit_logs_user_id ON audit_logs(user_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action);
CREATE INDEX IF NOT EXISTS idx_audit_logs_entity_id ON audit_logs(entity_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_timestamp ON audit_logs(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_ip_address ON audit_logs(ip_address);

-- Index for search queries (GIN for full-text search)
CREATE INDEX IF NOT EXISTS idx_audit_logs_search_query ON audit_logs USING gin(to_tsvector('english', search_query))
WHERE search_query IS NOT NULL;

-- Comment
COMMENT ON TABLE audit_logs IS 'Audit log for GDPR compliance - tracks all operations on personal data';
COMMENT ON COLUMN audit_logs.user_id IS 'User who performed the action (NULL for system actions)';
COMMENT ON COLUMN audit_logs.action IS 'Action type (search, view, delete, etc.)';
COMMENT ON COLUMN audit_logs.entity_id IS 'Entity ID (if applicable)';
COMMENT ON COLUMN audit_logs.timestamp IS 'Action timestamp (immutable)';
COMMENT ON COLUMN audit_logs.metadata IS 'Additional metadata (endpoint, status_code, etc.)';

-- Grant permissions (IF EXISTS to avoid errors if role doesn't exist)
DO $$ BEGIN
    GRANT SELECT ON audit_logs TO web_api_user;
    GRANT INSERT ON audit_logs TO web_api_user;
    GRANT USAGE, SELECT ON SEQUENCE audit_logs_id_seq TO web_api_user;
EXCEPTION
    WHEN undefined_object THEN null;
END $$;

-- IMPORTANT: No UPDATE or DELETE permissions for regular users (GDPR requirement)
-- Only admins can delete old records (via retention cleanup script)

-- ============================================
-- Retention Policy Setup
-- ============================================
-- Create function to cleanup old audit logs (run monthly via cron)
CREATE OR REPLACE FUNCTION cleanup_old_audit_logs(retention_days INTEGER DEFAULT 730)
RETURNS INTEGER AS $$
DECLARE
    deleted_count INTEGER;
BEGIN
    DELETE FROM audit_logs
    WHERE timestamp < NOW() - (retention_days || ' days')::INTERVAL;

    GET DIAGNOSTICS deleted_count = ROW_COUNT;

    -- Log the cleanup action
    INSERT INTO audit_logs (user_id, username, action, metadata, success)
    VALUES (
        NULL,
        'SYSTEM',
        'data_delete_request',
        jsonb_build_object(
            'operation', 'audit_log_retention_cleanup',
            'retention_days', retention_days,
            'deleted_count', deleted_count
        ),
        TRUE
    );

    RETURN deleted_count;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION cleanup_old_audit_logs IS 'Cleanup audit logs older than specified days (default 730 = 2 years)';
