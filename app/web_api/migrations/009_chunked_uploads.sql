-- 008_chunked_uploads.sql
-- Таблицы для поддержки chunked (multipart) загрузки больших файлов

-- ============================================
-- Таблица: chunked_uploads
-- Назначение: Отслеживание multipart загрузок
-- ============================================
CREATE TABLE IF NOT EXISTS chunked_uploads (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Пользователь и файл
    user_id INTEGER NOT NULL REFERENCES web_users(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    file_size BIGINT,  -- Размер файла в байтах (если известен)

    -- Конфигурация chunked upload
    chunk_size INTEGER NOT NULL DEFAULT 209715200,  -- 200MB по умолчанию
    total_chunks INTEGER,  -- Общее количество chunks (если известно)
    uploaded_chunks INTEGER NOT NULL DEFAULT 0,  -- Количество загруженных chunks

    -- MinIO multipart upload
    s3_upload_id TEXT,  -- Upload ID от MinIO multipart upload
    s3_key TEXT,  -- Ключ в S3 bucket
    s3_bucket TEXT DEFAULT 'raw-files',

    -- Статус загрузки
    status TEXT NOT NULL DEFAULT 'initialized',
    -- Возможные значения:
    --   'initialized' - Создан, ожидает первый chunk
    --   'uploading'   - Идет загрузка chunks
    --   'completing'  - Финализация (сборка частей)
    --   'completed'   - Успешно завершен
    --   'failed'      - Ошибка загрузки
    --   'aborted'     - Отменен пользователем

    -- Временные метки
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    expires_at TIMESTAMP DEFAULT NOW() + INTERVAL '24 hours',  -- Автоочистка через 24 часа
    completed_at TIMESTAMP,

    -- Ошибки
    error_message TEXT,

    -- Метаданные
    metadata JSONB,  -- Дополнительная информация

    -- Constraints
    CONSTRAINT valid_status CHECK (status IN ('initialized', 'uploading', 'completing', 'completed', 'failed', 'aborted')),
    CONSTRAINT valid_chunk_size CHECK (chunk_size >= 5242880 AND chunk_size <= 524288000),  -- 5MB-500MB
    CONSTRAINT valid_uploaded_chunks CHECK (uploaded_chunks >= 0)
);

-- ============================================
-- Таблица: chunked_upload_parts
-- Назначение: Информация о каждом загруженном chunk
-- ============================================
CREATE TABLE IF NOT EXISTS chunked_upload_parts (
    id SERIAL PRIMARY KEY,

    -- Связь с загрузкой
    upload_id UUID NOT NULL REFERENCES chunked_uploads(id) ON DELETE CASCADE,

    -- Информация о chunk
    part_number INTEGER NOT NULL,  -- Номер части (1, 2, 3, ...)
    etag TEXT NOT NULL,  -- ETag от MinIO после загрузки
    size BIGINT NOT NULL,  -- Размер chunk в байтах

    -- Временная метка
    uploaded_at TIMESTAMP DEFAULT NOW(),

    -- Уникальность: один номер части на загрузку
    CONSTRAINT unique_upload_part UNIQUE (upload_id, part_number)
);

-- ============================================
-- Индексы для быстрых запросов
-- ============================================
CREATE INDEX IF NOT EXISTS idx_chunked_uploads_user_id ON chunked_uploads(user_id);
CREATE INDEX IF NOT EXISTS idx_chunked_uploads_status ON chunked_uploads(status);
CREATE INDEX IF NOT EXISTS idx_chunked_uploads_expires_at ON chunked_uploads(expires_at);
CREATE INDEX IF NOT EXISTS idx_chunked_uploads_created_at ON chunked_uploads(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_chunked_upload_parts_upload_id ON chunked_upload_parts(upload_id);
CREATE INDEX IF NOT EXISTS idx_chunked_upload_parts_part_number ON chunked_upload_parts(upload_id, part_number);

-- ============================================
-- Триггер: Обновление updated_at
-- ============================================
CREATE OR REPLACE FUNCTION update_chunked_uploads_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_chunked_uploads_updated_at ON chunked_uploads;
CREATE TRIGGER trigger_chunked_uploads_updated_at
    BEFORE UPDATE ON chunked_uploads
    FOR EACH ROW
    EXECUTE FUNCTION update_chunked_uploads_updated_at();

-- ============================================
-- Функция: Автоматическая очистка истекших загрузок
-- ============================================
CREATE OR REPLACE FUNCTION cleanup_expired_uploads()
RETURNS INTEGER AS $$
DECLARE
    deleted_count INTEGER;
BEGIN
    -- Удалить загрузки, которые истекли и не завершены
    DELETE FROM chunked_uploads
    WHERE expires_at < NOW()
      AND status NOT IN ('completed', 'aborted');

    GET DIAGNOSTICS deleted_count = ROW_COUNT;

    RETURN deleted_count;
END;
$$ LANGUAGE plpgsql;

-- ============================================
-- Представление: Полная информация о загрузках
-- ============================================
CREATE OR REPLACE VIEW chunked_uploads_with_progress AS
SELECT
    cu.id,
    cu.user_id,
    wu.username,
    cu.filename,
    cu.file_size,
    cu.chunk_size,
    cu.total_chunks,
    -- ВАЖНО: Пересчитываем uploaded_chunks напрямую из chunked_upload_parts
    -- для избежания несинхронизации с таблицей chunked_uploads
    COALESCE((SELECT COUNT(DISTINCT part_number) FROM chunked_upload_parts cup WHERE cup.upload_id = cu.id), 0) as uploaded_chunks,
    cu.s3_upload_id,
    cu.s3_key,
    cu.s3_bucket,
    cu.status,
    cu.created_at,
    cu.updated_at,
    cu.expires_at,
    cu.completed_at,
    cu.error_message,
    cu.metadata,
    -- Прогресс в процентах
    CASE
        WHEN cu.total_chunks IS NOT NULL AND cu.total_chunks > 0
        THEN ROUND((
            COALESCE((SELECT COUNT(DISTINCT part_number) FROM chunked_upload_parts cup WHERE cup.upload_id = cu.id), 0)::NUMERIC
            / cu.total_chunks::NUMERIC
        ) * 100, 2)
        ELSE NULL
    END as progress_percent,
    -- Количество частей (подзапрос вместо GROUP BY)
    (SELECT COUNT(*) FROM chunked_upload_parts cup WHERE cup.upload_id = cu.id) as parts_count
FROM chunked_uploads cu
LEFT JOIN web_users wu ON cu.user_id = wu.id
ORDER BY cu.created_at DESC;

-- ============================================
-- Комментарии
-- ============================================
COMMENT ON TABLE chunked_uploads IS 'Отслеживание multipart (chunked) загрузок больших файлов';
COMMENT ON COLUMN chunked_uploads.chunk_size IS 'Размер одного chunk в байтах (5MB-100MB)';
COMMENT ON COLUMN chunked_uploads.s3_upload_id IS 'Upload ID от MinIO для multipart upload';
COMMENT ON COLUMN chunked_uploads.status IS 'Статус: initialized, uploading, completing, completed, failed, aborted';
COMMENT ON COLUMN chunked_uploads.expires_at IS 'Время истечения для автоматической очистки незавершенных загрузок';

COMMENT ON TABLE chunked_upload_parts IS 'Информация о каждом загруженном chunk';
COMMENT ON COLUMN chunked_upload_parts.part_number IS 'Номер части (1, 2, 3, ...)';
COMMENT ON COLUMN chunked_upload_parts.etag IS 'ETag от MinIO, используется для завершения multipart upload';

-- ============================================
-- Примеры использования
-- ============================================

-- Создать новую загрузку:
-- INSERT INTO chunked_uploads (user_id, filename, file_size, chunk_size, total_chunks)
-- VALUES (1, 'large_file.csv', 1073741824, 10485760, 103);

-- Добавить информацию о загруженном chunk:
-- INSERT INTO chunked_upload_parts (upload_id, part_number, etag, size)
-- VALUES ('upload-uuid', 1, 'etag-from-minio', 10485760);

-- Обновить прогресс:
-- UPDATE chunked_uploads
-- SET uploaded_chunks = uploaded_chunks + 1,
--     status = 'uploading'
-- WHERE id = 'upload-uuid';

-- Финализировать загрузку:
-- UPDATE chunked_uploads
-- SET status = 'completed',
--     completed_at = NOW()
-- WHERE id = 'upload-uuid';

-- Отменить загрузку:
-- UPDATE chunked_uploads
-- SET status = 'aborted'
-- WHERE id = 'upload-uuid';

-- Очистить истекшие загрузки (запускать по cron):
-- SELECT cleanup_expired_uploads();

-- Получить все активные загрузки пользователя:
-- SELECT * FROM chunked_uploads_with_progress
-- WHERE user_id = 1 AND status IN ('initialized', 'uploading');

-- Получить список частей для загрузки:
-- SELECT part_number, etag, size
-- FROM chunked_upload_parts
-- WHERE upload_id = 'upload-uuid'
-- ORDER BY part_number ASC;

-- ============================================
-- Миграция завершена
-- ============================================
DO $$
BEGIN
    RAISE NOTICE 'Миграция 008_chunked_uploads.sql завершена успешно';
    RAISE NOTICE 'Созданы таблицы chunked_uploads и chunked_upload_parts';
    RAISE NOTICE 'Добавлена поддержка multipart загрузки больших файлов';
    RAISE NOTICE 'Поддерживается автоматическая очистка истекших загрузок (24 часа)';
END $$;
