-- 024_request_result_snapshot.sql
-- Add result_snapshot column to web_users_requests.
-- Stores the full search result (as returned to the user) for later retrieval via history detail endpoint.

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'web_users_requests' AND column_name = 'result_snapshot'
    ) THEN
        ALTER TABLE web_users_requests ADD COLUMN result_snapshot JSON DEFAULT NULL;
    END IF;
END $$;

COMMENT ON COLUMN web_users_requests.result_snapshot IS
    'Full search result snapshot (JSON) returned to the user at the time of the request';

-- Partial index: only rows that actually have a snapshot (keeps index small)
CREATE INDEX IF NOT EXISTS idx_web_users_requests_has_snapshot
    ON web_users_requests (id)
    WHERE result_snapshot IS NOT NULL;

DO $$
BEGIN
    RAISE NOTICE 'Migration 024_request_result_snapshot.sql completed successfully';
END $$;
