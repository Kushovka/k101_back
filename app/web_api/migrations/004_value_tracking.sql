-- Migration: Value Tracking System
-- Tracks where specific values (phone, email, name, etc.) appear across all documents
-- Allows answering: "Where does this phone number appear?"

CREATE TABLE IF NOT EXISTS value_occurrences (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Значение (нормализованное)
    value_type VARCHAR(50) NOT NULL,  -- 'phone', 'email', 'name', 'inn', 'license_plate', etc.
    value_normalized TEXT NOT NULL,   -- normalized value (lowercase, trimmed, formatted)
    value_original TEXT,              -- original value as it appeared in source

    -- Где встретилось
    raw_file_id UUID NOT NULL REFERENCES raw_files(id) ON DELETE CASCADE,
    row_number INTEGER,               -- row in CSV/Excel
    column_name TEXT,                 -- column name in source file

    -- Контекст (в каком типе сущности)
    entity_type VARCHAR(50),          -- 'person', 'vehicle', 'organization', 'location', NULL
    entity_id VARCHAR(40),            -- SHA1 hash of the entity (if extracted)
    field_name VARCHAR(100),          -- mapped field name ('phone', 'email', 'owner_phone', etc.)

    -- Метаданные
    context_data JSONB,               -- additional context (e.g., {"owner_name": "Ivan", "car_model": "BMW"})
    extracted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    -- Индексы для быстрого поиска
    CONSTRAINT unique_value_occurrence UNIQUE(value_normalized, value_type, raw_file_id, row_number, column_name)
);

-- Индексы для быстрого поиска "где встречается это значение?"
CREATE INDEX IF NOT EXISTS idx_value_normalized ON value_occurrences(value_normalized);
CREATE INDEX IF NOT EXISTS idx_value_type ON value_occurrences(value_type);
CREATE INDEX IF NOT EXISTS idx_value_type_normalized ON value_occurrences(value_type, value_normalized);
CREATE INDEX IF NOT EXISTS idx_value_file ON value_occurrences(raw_file_id);
CREATE INDEX IF NOT EXISTS idx_value_entity ON value_occurrences(entity_id);

-- Индекс для поиска по оригинальному значению (если нужен fuzzy search)
CREATE INDEX IF NOT EXISTS idx_value_original ON value_occurrences USING gin(to_tsvector('russian', value_original));

-- Материализованное представление для статистики
CREATE MATERIALIZED VIEW IF NOT EXISTS value_statistics AS
SELECT
    value_type,
    value_normalized,
    COUNT(DISTINCT raw_file_id) as files_count,
    COUNT(DISTINCT entity_id) as entities_count,
    COUNT(*) as total_occurrences,
    array_agg(DISTINCT entity_type) FILTER (WHERE entity_type IS NOT NULL) as entity_types,
    MIN(extracted_at) as first_seen,
    MAX(extracted_at) as last_seen
FROM value_occurrences
GROUP BY value_type, value_normalized
HAVING COUNT(DISTINCT raw_file_id) >= 1;  -- можно поставить >= 2 для "подозрительных" значений

CREATE UNIQUE INDEX IF NOT EXISTS idx_value_stats ON value_statistics(value_type, value_normalized);

-- Функция для обновления статистики
CREATE OR REPLACE FUNCTION refresh_value_statistics()
RETURNS void AS $$
BEGIN
    REFRESH MATERIALIZED VIEW CONCURRENTLY value_statistics;
END;
$$ LANGUAGE plpgsql;

-- Комментарии для документации
COMMENT ON TABLE value_occurrences IS 'Tracks all occurrences of important values (phone, email, etc.) across documents';
COMMENT ON COLUMN value_occurrences.value_normalized IS 'Normalized value for matching (lowercase, trimmed, +7 format for phones)';
COMMENT ON COLUMN value_occurrences.context_data IS 'Additional context from the same row (nearby columns)';
COMMENT ON MATERIALIZED VIEW value_statistics IS 'Aggregated statistics: how many times and where each value appears';
