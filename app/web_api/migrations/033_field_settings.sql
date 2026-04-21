-- 033_field_settings.sql
-- Расширение field_mappings для настройки отображения полей:
-- алиасы, видимость, продвижение из additional_data, reindex статус

ALTER TABLE field_mappings
    ADD COLUMN IF NOT EXISTS target_field      TEXT    DEFAULT NULL,
    ADD COLUMN IF NOT EXISTS is_additional     BOOLEAN DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS reindex_status    TEXT    DEFAULT 'pending',
    ADD COLUMN IF NOT EXISTS reindex_task_id   TEXT    DEFAULT NULL;

-- target_field: куда маппим (phone, linking_id, и т.д.) — NULL = только переименование
-- is_additional: поле из additional_data (TRUE) или стандартное (FALSE)
-- reindex_status: pending | running | done | failed | not_needed
-- reindex_task_id: Celery task_id для трекинга прогресса

-- Для новых per-file маппингов статус по умолчанию 'not_needed' (глобальным reindex не нужен)
-- pending — задача создана но ещё не запущена
-- running — Celery task выполняется
-- done    — reindex завершён успешно
-- failed  — reindex завершился с ошибкой

CREATE INDEX IF NOT EXISTS idx_field_mappings_reindex_status
    ON field_mappings(reindex_status)
    WHERE reindex_status IN ('pending', 'running', 'failed');

CREATE INDEX IF NOT EXISTS idx_field_mappings_is_additional
    ON field_mappings(raw_file_id, is_additional)
    WHERE is_additional = TRUE;

DO $$
BEGIN
    RAISE NOTICE 'Миграция 033_field_settings.sql завершена успешно';
    RAISE NOTICE 'Добавлены колонки: target_field, is_additional, reindex_status, reindex_task_id';
END $$;
