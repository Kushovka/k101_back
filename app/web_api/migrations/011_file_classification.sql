-- 011_file_classification.sql
-- Добавление автоматической классификации файлов через LLM
-- Дата создания: 2025-01-15

-- ============================================
-- Добавление колонок классификации
-- ============================================
ALTER TABLE raw_files
ADD COLUMN IF NOT EXISTS file_group VARCHAR(100),
ADD COLUMN IF NOT EXISTS ai_classified BOOLEAN DEFAULT FALSE,
ADD COLUMN IF NOT EXISTS manually_verified BOOLEAN DEFAULT FALSE,
ADD COLUMN IF NOT EXISTS classification_details JSONB;

-- ============================================
-- Комментарии
-- ============================================
COMMENT ON COLUMN raw_files.file_group IS 'Группа/категория файла (например: "Личная информация", "Телеграм базы")';
COMMENT ON COLUMN raw_files.ai_classified IS 'TRUE = файл был автоклассифицирован LLM';
COMMENT ON COLUMN raw_files.manually_verified IS 'TRUE = классификация проверена администратором вручную';
COMMENT ON COLUMN raw_files.classification_details IS 'Детали классификации: {"confidence": 0.95, "raw_response": "...", "classified_at": "2025-01-01T10:00:00Z", "sample_size": 15}';

-- ============================================
-- Индексы для быстрой фильтрации
-- ============================================
CREATE INDEX IF NOT EXISTS idx_raw_files_group
ON raw_files(file_group)
WHERE file_group IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_raw_files_ai_classified
ON raw_files(ai_classified)
WHERE ai_classified = TRUE;

CREATE INDEX IF NOT EXISTS idx_raw_files_manually_verified
ON raw_files(manually_verified)
WHERE manually_verified = TRUE;

-- Composite index для фильтрации непроверенных автоклассификаций
CREATE INDEX IF NOT EXISTS idx_raw_files_needs_review
ON raw_files(ai_classified, manually_verified)
WHERE ai_classified = TRUE AND manually_verified = FALSE;

-- ============================================
-- Представление: файлы с классификацией
-- ============================================
CREATE OR REPLACE VIEW files_with_classification AS
SELECT
    id,
    file_name,
    file_description,
    file_group,
    ai_classified,
    manually_verified,
    classification_details,
    CASE
        WHEN manually_verified THEN 'verified'
        WHEN ai_classified AND NOT manually_verified THEN 'needs_review'
        WHEN NOT ai_classified THEN 'unclassified'
        ELSE 'unknown'
    END as classification_status,
    file_size,
    file_type,
    processing_status,
    upload_date,
    created_at,
    updated_at
FROM raw_files
ORDER BY created_at DESC;

-- ============================================
-- Статистика классификации
-- ============================================
CREATE OR REPLACE VIEW classification_stats AS
SELECT
    file_group,
    COUNT(*) as total_files,
    SUM(file_size) as total_size_bytes,
    pg_size_pretty(SUM(file_size)) as total_size,
    COUNT(*) FILTER (WHERE ai_classified = TRUE) as ai_classified_count,
    COUNT(*) FILTER (WHERE manually_verified = TRUE) as manually_verified_count,
    COUNT(*) FILTER (WHERE ai_classified = TRUE AND manually_verified = FALSE) as needs_review_count
FROM raw_files
WHERE file_group IS NOT NULL
GROUP BY file_group
ORDER BY total_files DESC;

-- ============================================
-- Миграция завершена
-- ============================================
DO $$
BEGIN
    RAISE NOTICE '================================================';
    RAISE NOTICE 'Миграция 011_file_classification.sql завершена успешно';
    RAISE NOTICE '================================================';
    RAISE NOTICE 'Добавлены колонки для автоматической классификации файлов:';
    RAISE NOTICE '  - file_group (VARCHAR)';
    RAISE NOTICE '  - ai_classified (BOOLEAN)';
    RAISE NOTICE '  - manually_verified (BOOLEAN)';
    RAISE NOTICE '  - classification_details (JSONB)';
    RAISE NOTICE '';
    RAISE NOTICE 'Создано VIEW files_with_classification';
    RAISE NOTICE 'Создано VIEW classification_stats для аналитики';
    RAISE NOTICE '================================================';
END $$;
