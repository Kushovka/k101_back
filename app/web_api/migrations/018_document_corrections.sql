-- 018_document_corrections.sql
-- Таблица для аудита исправлений документов в OpenSearch

-- ============================================
-- Таблица: document_corrections
-- Назначение: Аудит всех исправлений спарсенных данных в parsed_files
-- ============================================
CREATE TABLE IF NOT EXISTS document_corrections (
    id SERIAL PRIMARY KEY,

    -- Идентификация документа в OpenSearch
    doc_id VARCHAR(64) NOT NULL,
    -- SHA1 хэш документа в индексе parsed_files

    -- Связь с файлом-источником (опционально)
    raw_file_id UUID REFERENCES raw_files(id) ON DELETE SET NULL,

    -- Тип исправления
    correction_type VARCHAR(50) NOT NULL,
    -- Возможные значения:
    --   'field_update'  - Обновление одного или нескольких полей
    --   'remap'         - Перенос данных из additional_data в основные поля
    --   'delete'        - Удаление значения из поля
    --   'bulk'          - Массовое обновление (часть batch операции)

    -- Детали изменения (для одиночных операций)
    field_name VARCHAR(255),
    old_value TEXT,
    new_value TEXT,

    -- JSON со всеми изменениями (для bulk и сложных операций)
    changes_json JSONB,
    -- Формат: {"field1": {"old": "value1", "new": "value2"}, ...}

    -- Кто исправил
    corrected_by_user_id INTEGER NOT NULL REFERENCES web_users(id) ON DELETE SET NULL,

    -- Когда исправлено
    corrected_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),

    -- Причина исправления (опционально)
    reason TEXT,

    -- Метаданные (batch_id для bulk операций, etc.)
    metadata JSONB,

    -- Constraints
    CONSTRAINT valid_correction_type CHECK (
        correction_type IN ('field_update', 'remap', 'delete', 'bulk')
    )
);

-- ============================================
-- Добавление недостающих колонок (если таблица уже существовала)
-- ============================================
ALTER TABLE document_corrections ADD COLUMN IF NOT EXISTS metadata JSONB;

-- ============================================
-- Индексы для быстрых запросов
-- ============================================

-- Поиск по документу
CREATE INDEX IF NOT EXISTS idx_document_corrections_doc_id
ON document_corrections(doc_id);

-- Поиск по файлу-источнику
CREATE INDEX IF NOT EXISTS idx_document_corrections_file_id
ON document_corrections(raw_file_id)
WHERE raw_file_id IS NOT NULL;

-- Поиск по пользователю
CREATE INDEX IF NOT EXISTS idx_document_corrections_user_id
ON document_corrections(corrected_by_user_id);

-- Поиск по дате
CREATE INDEX IF NOT EXISTS idx_document_corrections_date
ON document_corrections(corrected_at DESC);

-- Поиск по типу исправления
CREATE INDEX IF NOT EXISTS idx_document_corrections_type
ON document_corrections(correction_type);

-- Composite index для истории документа
CREATE INDEX IF NOT EXISTS idx_document_corrections_doc_history
ON document_corrections(doc_id, corrected_at DESC);

-- ============================================
-- Комментарии
-- ============================================
COMMENT ON TABLE document_corrections IS 'Аудит исправлений спарсенных данных в OpenSearch parsed_files';
COMMENT ON COLUMN document_corrections.doc_id IS 'ID документа в OpenSearch (SHA1 хэш)';
COMMENT ON COLUMN document_corrections.correction_type IS 'Тип: field_update, remap, delete, bulk';
COMMENT ON COLUMN document_corrections.field_name IS 'Имя изменённого поля (для одиночных операций)';
COMMENT ON COLUMN document_corrections.old_value IS 'Старое значение поля';
COMMENT ON COLUMN document_corrections.new_value IS 'Новое значение поля';
COMMENT ON COLUMN document_corrections.changes_json IS 'JSON со всеми изменениями (для bulk)';
COMMENT ON COLUMN document_corrections.reason IS 'Причина исправления (опционально)';
COMMENT ON COLUMN document_corrections.metadata IS 'Дополнительные данные: batch_id, source, etc.';

-- ============================================
-- Примеры использования
-- ============================================

-- Записать исправление одного поля:
-- INSERT INTO document_corrections
--   (doc_id, correction_type, field_name, old_value, new_value, corrected_by_user_id, reason)
-- VALUES
--   ('abc123...', 'field_update', 'first_name', 'Петров', 'Иван', 1, 'Имя и фамилия перепутаны');

-- Записать bulk исправление:
-- INSERT INTO document_corrections
--   (doc_id, correction_type, changes_json, corrected_by_user_id, metadata, reason)
-- VALUES
--   ('abc123...', 'bulk',
--    '{"first_name": {"old": "Петров", "new": "Иван"}, "last_name": {"old": "Иван", "new": "Петров"}}'::jsonb,
--    1, '{"batch_id": "batch-uuid-123"}'::jsonb, 'Массовое исправление');

-- Получить историю исправлений документа:
-- SELECT * FROM document_corrections
-- WHERE doc_id = 'abc123...'
-- ORDER BY corrected_at DESC;

-- Получить все исправления пользователя:
-- SELECT dc.*, wu.username
-- FROM document_corrections dc
-- JOIN web_users wu ON dc.corrected_by_user_id = wu.id
-- WHERE dc.corrected_by_user_id = 1
-- ORDER BY dc.corrected_at DESC;

-- ============================================
-- Миграция завершена
-- ============================================
DO $$
BEGIN
    RAISE NOTICE 'Миграция 018_document_corrections.sql завершена успешно';
    RAISE NOTICE 'Создана таблица document_corrections для аудита исправлений';
END $$;
