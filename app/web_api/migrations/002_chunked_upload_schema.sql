-- 002_chunked_upload_schema.sql
-- Добавление таблиц для chunked upload больших файлов

-- ============================================
-- Таблица: upload_sessions
-- Назначение: Отслеживание сессий загрузки файлов по частям
-- ============================================
CREATE TABLE IF NOT EXISTS upload_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Информация о файле
    file_name TEXT NOT NULL,
    file_size BIGINT NOT NULL,  -- Общий размер файла
    file_type VARCHAR(20) NOT NULL,  -- csv, xlsx, json, txt, pdf, sql

    -- MD5/SHA256 хэш всего файла (для проверки целостности)
    file_hash VARCHAR(64),

    -- Chunked upload метаданные
    total_chunks INTEGER NOT NULL,  -- Общее количество частей
    chunk_size BIGINT NOT NULL,  -- Размер одной части в байтах
    uploaded_chunks INTEGER DEFAULT 0,  -- Количество загруженных частей

    -- Статус сессии
    status TEXT DEFAULT 'active',
    -- Возможные значения:
    --   'active'      - Сессия активна, ожидание чанков
    --   'assembling'  - Сборка чанков в единый файл
    --   'completed'   - Сессия завершена, файл собран и обрабатывается
    --   'failed'      - Ошибка при сборке
    --   'expired'     - Сессия истекла (более 24 часов)

    error_message TEXT,

    -- Связь с итоговым файлом
    raw_file_id UUID REFERENCES raw_files(id) ON DELETE SET NULL,

    -- Метаданные пользователя
    uploaded_by_user_id INTEGER,

    -- Временные метки
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    expires_at TIMESTAMP DEFAULT NOW() + INTERVAL '24 hours',
    completed_at TIMESTAMP
);

-- Индексы
CREATE INDEX IF NOT EXISTS idx_upload_sessions_status ON upload_sessions(status);
CREATE INDEX IF NOT EXISTS idx_upload_sessions_created_at ON upload_sessions(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_upload_sessions_user_id ON upload_sessions(uploaded_by_user_id);
CREATE INDEX IF NOT EXISTS idx_upload_sessions_expires_at ON upload_sessions(expires_at);

-- ============================================
-- Таблица: upload_chunks
-- Назначение: Отслеживание отдельных чанков
-- ============================================
CREATE TABLE IF NOT EXISTS upload_chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Ссылка на сессию
    session_id UUID NOT NULL REFERENCES upload_sessions(id) ON DELETE CASCADE,

    -- Номер чанка (0-indexed)
    chunk_number INTEGER NOT NULL,

    -- Размер этого чанка
    chunk_size BIGINT NOT NULL,

    -- MD5 хэш чанка (для проверки целостности)
    chunk_hash VARCHAR(32),

    -- Местоположение в MinIO
    s3_bucket TEXT DEFAULT 'upload-chunks',
    s3_key TEXT NOT NULL,  -- Пример: sessions/{session_id}/chunk_{chunk_number}
    s3_etag TEXT,

    -- Статус
    status TEXT DEFAULT 'uploaded',
    -- Возможные значения:
    --   'uploaded'  - Чанк загружен
    --   'verified'  - Чанк проверен
    --   'assembled' - Чанк включен в финальный файл
    --   'failed'    - Ошибка при загрузке

    -- Временные метки
    uploaded_at TIMESTAMP DEFAULT NOW(),

    -- Уникальное ограничение: один чанк с номером на сессию
    UNIQUE(session_id, chunk_number)
);

-- Индексы
CREATE INDEX IF NOT EXISTS idx_upload_chunks_session_id ON upload_chunks(session_id);
CREATE INDEX IF NOT EXISTS idx_upload_chunks_chunk_number ON upload_chunks(session_id, chunk_number);
CREATE INDEX IF NOT EXISTS idx_upload_chunks_status ON upload_chunks(status);

-- ============================================
-- Функция: Обновление счетчика uploaded_chunks
-- ============================================
CREATE OR REPLACE FUNCTION update_session_chunks_count()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        UPDATE upload_sessions
        SET uploaded_chunks = uploaded_chunks + 1,
            updated_at = NOW()
        WHERE id = NEW.session_id;
    ELSIF TG_OP = 'DELETE' THEN
        UPDATE upload_sessions
        SET uploaded_chunks = GREATEST(0, uploaded_chunks - 1),
            updated_at = NOW()
        WHERE id = OLD.session_id;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- Триггер для автоматического обновления счетчика
DROP TRIGGER IF EXISTS update_chunks_count ON upload_chunks;
CREATE TRIGGER update_chunks_count
    AFTER INSERT OR DELETE ON upload_chunks
    FOR EACH ROW
    EXECUTE FUNCTION update_session_chunks_count();

-- ============================================
-- Функция: Обновление временной метки updated_at для upload_sessions
-- ============================================
DROP TRIGGER IF EXISTS update_upload_sessions_updated_at ON upload_sessions;
CREATE TRIGGER update_upload_sessions_updated_at
    BEFORE UPDATE ON upload_sessions
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================
-- Представления для мониторинга
-- ============================================

-- Представление: Активные сессии
CREATE OR REPLACE VIEW active_upload_sessions AS
SELECT
    id,
    file_name,
    pg_size_pretty(file_size) as file_size,
    total_chunks,
    uploaded_chunks,
    ROUND((uploaded_chunks::NUMERIC / total_chunks::NUMERIC) * 100, 2) as progress_percent,
    status,
    created_at,
    expires_at
FROM upload_sessions
WHERE status = 'active'
ORDER BY created_at DESC;

-- Представление: Статистика загрузок
CREATE OR REPLACE VIEW upload_stats AS
SELECT
    DATE(created_at) as date,
    COUNT(*) as total_sessions,
    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) as completed_sessions,
    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) as failed_sessions,
    SUM(CASE WHEN status = 'expired' THEN 1 ELSE 0 END) as expired_sessions,
    pg_size_pretty(SUM(CASE WHEN status = 'completed' THEN file_size ELSE 0 END)) as total_uploaded
FROM upload_sessions
GROUP BY DATE(created_at)
ORDER BY date DESC;

-- ============================================
-- Функция для очистки истекших сессий
-- ============================================
CREATE OR REPLACE FUNCTION cleanup_expired_sessions()
RETURNS INTEGER AS $$
DECLARE
    expired_count INTEGER;
BEGIN
    -- Пометить истекшие сессии
    UPDATE upload_sessions
    SET status = 'expired',
        updated_at = NOW()
    WHERE status = 'active'
      AND expires_at < NOW();

    GET DIAGNOSTICS expired_count = ROW_COUNT;

    -- Удалить чанки для истекших сессий старше 7 дней
    DELETE FROM upload_chunks
    WHERE session_id IN (
        SELECT id FROM upload_sessions
        WHERE status = 'expired'
          AND updated_at < NOW() - INTERVAL '7 days'
    );

    RETURN expired_count;
END;
$$ LANGUAGE plpgsql;

-- ============================================
-- Предоставление прав
-- ============================================
GRANT ALL PRIVILEGES ON TABLE upload_sessions TO postgres;
GRANT ALL PRIVILEGES ON TABLE upload_chunks TO postgres;

-- ============================================
-- Комментарии
-- ============================================
COMMENT ON TABLE upload_sessions IS 'Сессии загрузки файлов по частям (chunked upload)';
COMMENT ON TABLE upload_chunks IS 'Отдельные части (chunks) загружаемых файлов';
COMMENT ON COLUMN upload_sessions.total_chunks IS 'Общее количество частей файла';
COMMENT ON COLUMN upload_sessions.uploaded_chunks IS 'Количество уже загруженных частей';
COMMENT ON COLUMN upload_chunks.chunk_number IS 'Номер части (0-indexed)';
COMMENT ON FUNCTION cleanup_expired_sessions() IS 'Очистка истекших сессий и старых чанков';

-- ============================================
-- Миграция завершена
-- ============================================
DO $$
BEGIN
    RAISE NOTICE 'Миграция 002_chunked_upload_schema.sql завершена успешно';
END $$;
