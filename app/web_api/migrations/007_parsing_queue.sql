-- 007_parsing_queue.sql
-- Таблица для управления очередью парсинга файлов

-- ============================================
-- Таблица: parsing_queue
-- Назначение: Управление очередью и статусом парсинга файлов
-- ============================================
CREATE TABLE IF NOT EXISTS parsing_queue (
    id SERIAL PRIMARY KEY,

    -- Связь с файлом
    raw_file_id UUID NOT NULL REFERENCES raw_files(id) ON DELETE CASCADE,

    -- Celery task ID
    celery_task_id VARCHAR(255) UNIQUE,

    -- Статус парсинга
    status TEXT NOT NULL DEFAULT 'queued',
    -- Возможные значения:
    --   'queued'      - В очереди, ожидает обработки
    --   'processing'  - Сейчас обрабатывается
    --   'paused'      - Приостановлен
    --   'completed'   - Успешно завершен
    --   'failed'      - Ошибка обработки
    --   'cancelled'   - Отменен пользователем

    -- Приоритет и позиция
    priority INTEGER NOT NULL DEFAULT 100,
    -- Чем меньше число, тем выше приоритет (1 = highest, 100 = normal, 999 = lowest)

    position INTEGER,
    -- Позиция в очереди (автоматически рассчитывается)

    -- Временные метки
    queued_at TIMESTAMP DEFAULT NOW(),
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    paused_at TIMESTAMP,
    cancelled_at TIMESTAMP,
    updated_at TIMESTAMP DEFAULT NOW(),

    -- Ошибки и повторы
    error_message TEXT,
    retry_count INTEGER DEFAULT 0,

    -- Дополнительная информация
    metadata JSONB,
    -- Может содержать: user_id, source, custom_params, etc.

    -- Constraints
    CONSTRAINT valid_status CHECK (status IN ('queued', 'processing', 'paused', 'completed', 'failed', 'cancelled')),
    CONSTRAINT valid_priority CHECK (priority >= 1 AND priority <= 999)
);

-- ============================================
-- Индексы для быстрых запросов
-- ============================================
CREATE INDEX IF NOT EXISTS idx_parsing_queue_file_id ON parsing_queue(raw_file_id);
CREATE INDEX IF NOT EXISTS idx_parsing_queue_status ON parsing_queue(status);
CREATE INDEX IF NOT EXISTS idx_parsing_queue_celery_task ON parsing_queue(celery_task_id);
CREATE INDEX IF NOT EXISTS idx_parsing_queue_priority ON parsing_queue(priority, queued_at);
CREATE INDEX IF NOT EXISTS idx_parsing_queue_position ON parsing_queue(position) WHERE position IS NOT NULL;

-- Composite index for queue ordering
CREATE INDEX IF NOT EXISTS idx_parsing_queue_ordering
ON parsing_queue(status, priority, queued_at)
WHERE status IN ('queued', 'processing');

-- ============================================
-- Функция: Автоматический расчет позиции в очереди
-- ============================================
CREATE OR REPLACE FUNCTION update_queue_positions()
RETURNS TRIGGER AS $$
BEGIN
    -- Обновить позиции только для задач в очереди
    WITH queue_positions AS (
        SELECT
            id,
            ROW_NUMBER() OVER (
                ORDER BY priority ASC, queued_at ASC
            ) as new_position
        FROM parsing_queue
        WHERE status IN ('queued', 'processing')
    )
    UPDATE parsing_queue pq
    SET position = qp.new_position
    FROM queue_positions qp
    WHERE pq.id = qp.id;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ============================================
-- Триггер: Обновление позиций при изменении очереди
-- ============================================
DROP TRIGGER IF EXISTS trigger_update_queue_positions ON parsing_queue;
CREATE TRIGGER trigger_update_queue_positions
    AFTER INSERT OR UPDATE OF status, priority ON parsing_queue
    FOR EACH STATEMENT
    EXECUTE FUNCTION update_queue_positions();

-- ============================================
-- Триггер: Обновление updated_at
-- ============================================
CREATE OR REPLACE FUNCTION update_parsing_queue_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_parsing_queue_updated_at ON parsing_queue;
CREATE TRIGGER trigger_parsing_queue_updated_at
    BEFORE UPDATE ON parsing_queue
    FOR EACH ROW
    EXECUTE FUNCTION update_parsing_queue_updated_at();

-- ============================================
-- Представление: Очередь с информацией о файлах
-- ============================================
DROP VIEW IF EXISTS parsing_queue_with_files;
CREATE VIEW parsing_queue_with_files AS
SELECT
    pq.id,
    pq.raw_file_id,
    pq.celery_task_id,
    pq.status,
    pq.priority,
    pq.position,
    pq.queued_at,
    pq.started_at,
    pq.completed_at,
    pq.paused_at,
    pq.cancelled_at,
    pq.updated_at,
    pq.error_message,
    pq.retry_count,
    pq.metadata,
    -- File information
    rf.file_name,
    rf.file_description,
    rf.file_size,
    rf.file_type,
    rf.processing_status as file_processing_status,
    rf.total_rows,
    rf.extracted_entities,
    rf.uploaded_by_user_id
FROM parsing_queue pq
LEFT JOIN raw_files rf ON pq.raw_file_id = rf.id
ORDER BY pq.position NULLS LAST, pq.priority ASC, pq.queued_at ASC;

-- ============================================
-- Комментарии
-- ============================================
COMMENT ON TABLE parsing_queue IS 'Очередь парсинга файлов с управлением приоритетами и статусами';
COMMENT ON COLUMN parsing_queue.status IS 'Статус: queued, processing, paused, completed, failed, cancelled';
COMMENT ON COLUMN parsing_queue.priority IS 'Приоритет выполнения (1 = highest, 100 = normal, 999 = lowest)';
COMMENT ON COLUMN parsing_queue.position IS 'Позиция в очереди (автоматически рассчитывается)';
COMMENT ON COLUMN parsing_queue.celery_task_id IS 'ID задачи в Celery для управления выполнением';
COMMENT ON COLUMN parsing_queue.metadata IS 'Дополнительная информация (JSON): user_id, source, params, etc.';

-- ============================================
-- Примеры использования
-- ============================================
-- Добавить файл в очередь с нормальным приоритетом:
-- INSERT INTO parsing_queue (raw_file_id, celery_task_id, priority, metadata)
-- VALUES ('uuid-here', 'task-id-here', 100, '{"user_id": 1}'::jsonb);

-- Изменить приоритет файла (переместить в начало очереди):
-- UPDATE parsing_queue
-- SET priority = 1
-- WHERE raw_file_id = 'uuid-here' AND status = 'queued';

-- Приостановить парсинг:
-- UPDATE parsing_queue
-- SET status = 'paused', paused_at = NOW()
-- WHERE celery_task_id = 'task-id';

-- Отменить парсинг:
-- UPDATE parsing_queue
-- SET status = 'cancelled', cancelled_at = NOW()
-- WHERE celery_task_id = 'task-id';

-- Получить очередь с информацией о файлах:
-- SELECT * FROM parsing_queue_with_files WHERE status IN ('queued', 'processing');

-- Найти следующую задачу для выполнения:
-- SELECT * FROM parsing_queue
-- WHERE status = 'queued'
-- ORDER BY priority ASC, queued_at ASC
-- LIMIT 1;

-- ============================================
-- Миграция завершена
-- ============================================
DO $$
BEGIN
    RAISE NOTICE 'Миграция 007_parsing_queue.sql завершена успешно';
    RAISE NOTICE 'Создана таблица parsing_queue для управления очередью парсинга';
    RAISE NOTICE 'Добавлены триггеры для автоматического расчета позиций';
END $$;
