-- 022_global_pause.sql
-- Добавление поддержки глобальной паузы парсинга

-- Добавляем колонку pause_reason для различения глобальной и ручной паузы
ALTER TABLE parsing_queue ADD COLUMN IF NOT EXISTS pause_reason VARCHAR(20) DEFAULT NULL;
-- Возможные значения:
--   NULL     - не на паузе / другой статус
--   'global' - остановлен глобальной паузой
--   'manual' - остановлен пользователем вручную

-- Индекс для быстрого поиска записей, остановленных глобальной паузой
CREATE INDEX IF NOT EXISTS idx_parsing_queue_pause_reason
ON parsing_queue(pause_reason)
WHERE pause_reason IS NOT NULL;

-- Обновляем VIEW для включения pause_reason
-- ВАЖНО: новые колонки добавляем В КОНЕЦ, иначе CREATE OR REPLACE VIEW
-- не может переименовать существующие колонки (file_name -> pause_reason)
CREATE OR REPLACE VIEW parsing_queue_with_files AS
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
    -- File information (сохраняем порядок из 007_parsing_queue.sql)
    rf.file_name,
    rf.file_description,
    rf.file_size,
    rf.file_type,
    rf.processing_status as file_processing_status,
    rf.total_rows,
    rf.extracted_entities,
    rf.uploaded_by_user_id,
    -- New columns (добавлены в конец)
    pq.pause_reason
FROM parsing_queue pq
LEFT JOIN raw_files rf ON pq.raw_file_id = rf.id
ORDER BY pq.position NULLS LAST, pq.priority ASC, pq.queued_at ASC;

DO $$
BEGIN
    RAISE NOTICE 'Миграция 022_global_pause.sql завершена успешно';
    RAISE NOTICE 'Добавлена колонка pause_reason для глобальной паузы';
END $$;
