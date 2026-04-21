-- 027_fix_queue_deadlocks.sql
-- Устраняет deadlock'и в parsing_queue при 16+ параллельных Celery воркерах.
--
-- Корень проблемы: триггер trigger_update_queue_positions при каждом INSERT/UPDATE
-- делает UPDATE всех строк WHERE status IN ('queued', 'processing').
-- С 24k+ строк и 16 воркерами это означает конкурентную блокировку всей таблицы
-- из десятков мест одновременно → круговые ExclusiveLock deadlock'и.
--
-- Решение:
-- 1. Убираем триггер — position теперь NULL, view сортирует по priority/queued_at
-- 2. Делаем FK DEFERRABLE чтобы ShareLock на raw_files при INSERT отпускался быстрее

-- ============================================
-- 1. Удалить триггер пересчёта позиций
-- ============================================
DROP TRIGGER IF EXISTS trigger_update_queue_positions ON parsing_queue;
DROP FUNCTION IF EXISTS update_queue_positions();

-- View уже корректно обрабатывает NULL position:
-- ORDER BY pq.position NULLS LAST, pq.priority ASC, pq.queued_at ASC
-- Т.е. при position=NULL сортировка идёт по priority+queued_at — это правильно.

-- ============================================
-- 2. Сделать FK DEFERRABLE чтобы снизить ShareLock конкуренцию
-- (позволяет PostgreSQL не держать ShareLock на raw_files до конца транзакции)
-- ============================================
ALTER TABLE parsing_queue
DROP CONSTRAINT IF EXISTS parsing_queue_raw_file_id_fkey;

ALTER TABLE parsing_queue
ADD CONSTRAINT parsing_queue_raw_file_id_fkey
FOREIGN KEY (raw_file_id) REFERENCES raw_files(id)
ON DELETE CASCADE
DEFERRABLE INITIALLY IMMEDIATE;

-- ============================================
-- Проверка
-- ============================================
DO $$
BEGIN
    -- Убеждаемся что триггер удалён
    IF EXISTS (
        SELECT 1 FROM pg_trigger
        WHERE tgname = 'trigger_update_queue_positions'
    ) THEN
        RAISE EXCEPTION 'Триггер trigger_update_queue_positions не был удалён!';
    END IF;

    RAISE NOTICE 'Миграция 027_fix_queue_deadlocks.sql выполнена успешно';
    RAISE NOTICE '  - Удалён триггер update_queue_positions (причина deadlock-ов)';
    RAISE NOTICE '  - FK raw_file_id → raw_files(id) сделан DEFERRABLE INITIALLY IMMEDIATE';
END $$;
