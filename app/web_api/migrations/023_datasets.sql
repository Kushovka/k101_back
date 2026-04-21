-- 023_datasets.sql
-- Multi-file dataset linking: группировка файлов в единый датасет,
-- автоопределение linking column, merge записей по linking_id.

-- ============================================
-- Table: datasets
-- Purpose: Группировка нескольких файлов в единый датасет
-- ============================================
CREATE TABLE IF NOT EXISTS datasets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_name TEXT NOT NULL,
    description TEXT,
    created_by_user_id INTEGER,
    linking_column_name VARCHAR(256),
    linking_column_confirmed BOOLEAN DEFAULT FALSE,
    auto_detected_columns JSONB,
    status TEXT DEFAULT 'pending',
    error_message TEXT,
    total_files INTEGER DEFAULT 0,
    unique_linking_ids INTEGER DEFAULT 0,
    merged_entities_count INTEGER DEFAULT 0,
    unlinked_rows_count INTEGER DEFAULT 0,
    merge_celery_task_id TEXT,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- ============================================
-- Table: dataset_files
-- Purpose: Привязка файлов к датасету
-- ============================================
CREATE TABLE IF NOT EXISTS dataset_files (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_id UUID NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    raw_file_id UUID NOT NULL REFERENCES raw_files(id) ON DELETE CASCADE,
    linking_column_name VARCHAR(256),
    linking_column_index INTEGER,
    upload_order INTEGER DEFAULT 0,
    file_role TEXT DEFAULT 'secondary',
    rows_linked INTEGER DEFAULT 0,
    rows_unlinked INTEGER DEFAULT 0,
    added_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(raw_file_id)
);

-- ============================================
-- Denormalization: dataset_id on raw_files
-- ============================================
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'raw_files' AND column_name = 'dataset_id'
    ) THEN
        ALTER TABLE raw_files ADD COLUMN dataset_id UUID REFERENCES datasets(id) ON DELETE SET NULL;
    END IF;
END $$;

-- ============================================
-- Indexes
-- ============================================
CREATE INDEX IF NOT EXISTS idx_datasets_status ON datasets(status);
CREATE INDEX IF NOT EXISTS idx_datasets_created_by ON datasets(created_by_user_id);
CREATE INDEX IF NOT EXISTS idx_dataset_files_dataset_id ON dataset_files(dataset_id);
CREATE INDEX IF NOT EXISTS idx_dataset_files_raw_file_id ON dataset_files(raw_file_id);
CREATE INDEX IF NOT EXISTS idx_raw_files_dataset_id ON raw_files(dataset_id);

-- ============================================
-- Comments
-- ============================================
COMMENT ON TABLE datasets IS 'Groups of related files that share a linking column (e.g. client_id)';
COMMENT ON TABLE dataset_files IS 'Association between datasets and their constituent raw_files';
COMMENT ON COLUMN datasets.status IS 'pending|detecting|ready|merging|merged|partial|failed';
COMMENT ON COLUMN dataset_files.file_role IS 'primary|secondary|standalone';

-- ============================================
-- Migration complete
-- ============================================
DO $$
BEGIN
    RAISE NOTICE 'Migration 023_datasets.sql completed successfully';
END $$;
