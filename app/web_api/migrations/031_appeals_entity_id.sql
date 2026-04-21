-- 031_appeals_entity_id.sql
-- Добавление entity_id к обращениям для привязки к конкретной записи в поиске

ALTER TABLE user_appeals
    ADD COLUMN IF NOT EXISTS entity_id VARCHAR(64) DEFAULT NULL;

COMMENT ON COLUMN user_appeals.entity_id IS 'entity_id из OpenSearch — запись, по которой подано обращение (обычно категория data_error)';

DO $$
BEGIN
    RAISE NOTICE 'Миграция 031_appeals_entity_id.sql завершена успешно';
END $$;
