-- 026_quality_score.sql
-- Add quality_score and needs_review to raw_files for post-parse data quality tracking.
--
-- quality_score: fraction of records that contain at least one strong identifier
--                (email / phone / snils / ipn). Range: 0.0 – 1.0.
-- needs_review:  set to TRUE when quality_score < configured threshold (default 0.40).

ALTER TABLE raw_files
    ADD COLUMN IF NOT EXISTS quality_score FLOAT,
    ADD COLUMN IF NOT EXISTS needs_review  BOOLEAN DEFAULT FALSE;

CREATE INDEX IF NOT EXISTS idx_raw_files_needs_review
    ON raw_files (needs_review)
    WHERE needs_review = TRUE;

COMMENT ON COLUMN raw_files.quality_score IS
    'Fraction of parsed records containing at least one strong identifier '
    '(email / phone / snils / ipn). NULL until file is fully extracted.';

COMMENT ON COLUMN raw_files.needs_review IS
    'TRUE when quality_score is below the review threshold (currently 0.40). '
    'Signals that the file may have been parsed incorrectly.';
