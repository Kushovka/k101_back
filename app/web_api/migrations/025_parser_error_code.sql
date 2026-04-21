-- 025_parser_error_code.sql
-- Add structured error_code column to raw_files and entity_extraction_jobs
-- so that parser failures can be classified (e.g. INVALID_FILE_FORMAT, EMPTY_FILE)
-- without parsing the free-text error_message field.

-- ============================================
-- raw_files: add error_code
-- ============================================
ALTER TABLE raw_files
    ADD COLUMN IF NOT EXISTS error_code VARCHAR(50);

-- Index for filtering / analytics by error type
CREATE INDEX IF NOT EXISTS idx_raw_files_error_code
    ON raw_files (error_code)
    WHERE error_code IS NOT NULL;

COMMENT ON COLUMN raw_files.error_code IS
    'Machine-readable error code set when processing_status = ''failed''. '
    'Possible values: UNSUPPORTED_FILE_TYPE, INVALID_FILE_FORMAT, EMPTY_FILE, '
    'CORRUPTED_FILE, NO_VALID_DATA, FILE_SIZE_LIMIT, PARSER_ERROR.';

-- ============================================
-- entity_extraction_jobs: add error_code
-- ============================================
ALTER TABLE entity_extraction_jobs
    ADD COLUMN IF NOT EXISTS error_code VARCHAR(50);

COMMENT ON COLUMN entity_extraction_jobs.error_code IS
    'Machine-readable error code set when status = ''failed''.';
