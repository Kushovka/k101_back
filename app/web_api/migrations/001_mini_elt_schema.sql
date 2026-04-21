-- 001_mini_elt_schema.sql
-- Mini-ELT: Добавление таблиц метаданных для исходных файлов и извлечения сущностей

-- ============================================
-- Таблица: raw_files
-- Назначение: Отслеживание всех загруженных файлов в MinIO
-- ============================================
CREATE TABLE IF NOT EXISTS raw_files (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Информация о файле
    file_name TEXT NOT NULL,
    file_hash VARCHAR(64) NOT NULL UNIQUE,  -- SHA256
    file_size BIGINT NOT NULL,
    file_type VARCHAR(20) NOT NULL,  -- csv, xlsx, json, txt, pdf, sql

    -- Метаданные загрузки
    upload_date TIMESTAMP DEFAULT NOW(),
    uploaded_by_user_id INTEGER,  -- Foreign key to web_users(id) - will be added when web_users table exists

    -- Местоположение в MinIO
    s3_bucket TEXT DEFAULT 'raw-files',
    s3_key TEXT NOT NULL,  -- Пример: 2025/01/15/{hash}.csv
    s3_etag TEXT,

    -- Статус обработки
    processing_status TEXT DEFAULT 'uploaded',
    -- Возможные значения:
    --   'uploaded'    - Файл загружен в MinIO, ожидает обработки
    --   'extracting'  - Сейчас обрабатывается
    --   'extracted'   - Успешно обработан
    --   'failed'      - Обработка не удалась
    --   'reprocessing' - Переобрабатывается с новой логикой

    error_message TEXT,

    -- Статистика
    total_rows INTEGER,
    valid_rows INTEGER,
    invalid_rows INTEGER,
    extracted_entities INTEGER,

    -- Временные метки
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    processing_started_at TIMESTAMP,
    processing_completed_at TIMESTAMP
);

-- Индексы для быстрых запросов
CREATE INDEX IF NOT EXISTS idx_raw_files_hash ON raw_files(file_hash);
CREATE INDEX IF NOT EXISTS idx_raw_files_status ON raw_files(processing_status);
CREATE INDEX IF NOT EXISTS idx_raw_files_upload_date ON raw_files(upload_date DESC);
CREATE INDEX IF NOT EXISTS idx_raw_files_user_id ON raw_files(uploaded_by_user_id);
CREATE INDEX IF NOT EXISTS idx_raw_files_created_at ON raw_files(created_at DESC);

-- ============================================
-- Таблица: entity_extraction_jobs
-- Назначение: Отслеживание задач извлечения сущностей
-- ============================================
CREATE TABLE IF NOT EXISTS entity_extraction_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Ссылка на исходный файл
    raw_file_id UUID NOT NULL REFERENCES raw_files(id) ON DELETE CASCADE,

    -- Статус задачи
    status TEXT DEFAULT 'pending',
    -- Возможные значения:
    --   'pending'    - Задача в очереди
    --   'running'    - Сейчас обрабатывается
    --   'completed'  - Успешно завершена
    --   'failed'     - Не удалось с ошибкой

    -- Информация о задаче Celery
    celery_task_id TEXT,

    -- Тайминги
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    duration_seconds INTEGER,

    -- Результаты
    entities_extracted INTEGER DEFAULT 0,
    error_message TEXT,

    -- Временные метки
    created_at TIMESTAMP DEFAULT NOW()
);

-- Индексы
CREATE INDEX IF NOT EXISTS idx_jobs_status ON entity_extraction_jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_file_id ON entity_extraction_jobs(raw_file_id);
CREATE INDEX IF NOT EXISTS idx_jobs_celery_task_id ON entity_extraction_jobs(celery_task_id);
CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON entity_extraction_jobs(created_at DESC);

-- ============================================
-- Таблица: source_tracking
-- Назначение: Отслеживание, какие сущности пришли из каких файлов
-- ============================================
CREATE TABLE IF NOT EXISTS source_tracking (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Информация о сущности
    entity_id VARCHAR(64) NOT NULL,  -- SHA1 хэш (OpenSearch _id)
    entity_type VARCHAR(50) NOT NULL,  -- person, car, login_event и т.д.

    -- Исходный файл
    raw_file_id UUID NOT NULL REFERENCES raw_files(id) ON DELETE CASCADE,
    row_number INTEGER,

    -- Извлеченные поля из этого источника
    extracted_fields JSONB,  -- Пример: ["email", "first_name", "last_name"]

    -- Временная метка
    extracted_at TIMESTAMP DEFAULT NOW(),

    -- Уникальное ограничение: одна сущность может быть только один раз из одного файла
    UNIQUE(entity_id, raw_file_id)
);

-- Индексы
CREATE INDEX IF NOT EXISTS idx_source_entity_id ON source_tracking(entity_id);
CREATE INDEX IF NOT EXISTS idx_source_entity_type ON source_tracking(entity_type);
CREATE INDEX IF NOT EXISTS idx_source_file_id ON source_tracking(raw_file_id);

-- ============================================
-- Функция: Обновление временной метки updated_at
-- ============================================
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Триггер для таблицы raw_files
DROP TRIGGER IF EXISTS update_raw_files_updated_at ON raw_files;
CREATE TRIGGER update_raw_files_updated_at
    BEFORE UPDATE ON raw_files
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================
-- Представления для мониторинга
-- ============================================

-- Представление: Файлы по статусу
CREATE OR REPLACE VIEW files_by_status AS
SELECT
    processing_status,
    COUNT(*) as count,
    SUM(file_size) as total_size_bytes,
    pg_size_pretty(SUM(file_size)) as total_size
FROM raw_files
GROUP BY processing_status;

-- Представление: Статистика обработки
CREATE OR REPLACE VIEW processing_stats AS
SELECT
    DATE(created_at) as date,
    COUNT(*) as files_processed,
    SUM(total_rows) as total_rows,
    SUM(extracted_entities) as total_entities,
    AVG(EXTRACT(EPOCH FROM (processing_completed_at - processing_started_at))) as avg_processing_time_seconds
FROM raw_files
WHERE processing_status = 'extracted'
GROUP BY DATE(created_at)
ORDER BY date DESC;

-- ============================================
-- Предоставление прав
-- ============================================
GRANT ALL PRIVILEGES ON TABLE raw_files TO postgres;
GRANT ALL PRIVILEGES ON TABLE entity_extraction_jobs TO postgres;
GRANT ALL PRIVILEGES ON TABLE source_tracking TO postgres;

-- ============================================
-- Комментарии
-- ============================================
COMMENT ON TABLE raw_files IS 'Метаданные для всех файлов, загруженных в MinIO';
COMMENT ON TABLE entity_extraction_jobs IS 'Отслеживание задач извлечения сущностей';
COMMENT ON TABLE source_tracking IS 'Отслеживание происхождения каждой сущности';
COMMENT ON COLUMN raw_files.file_hash IS 'SHA256 хэш для дедупликации';
COMMENT ON COLUMN raw_files.s3_key IS 'Ключ S3 объекта в формате: YYYY/MM/DD/{hash}.ext';

-- ============================================
-- Миграция завершена
-- ============================================
DO $$
BEGIN
    RAISE NOTICE 'Миграция 001_mini_elt_schema.sql завершена успешно';
END $$;
