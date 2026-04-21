-- 021_data_complaints.sql
-- Таблица жалоб пользователей на некорректные данные

-- ============================================
-- Таблица: data_complaints
-- Назначение: Пользователи сообщают об ошибках в данных документов
-- ============================================
CREATE TABLE IF NOT EXISTS data_complaints (
    id SERIAL PRIMARY KEY,

    -- Идентификация документа в OpenSearch
    doc_id VARCHAR(64) NOT NULL,

    -- Конкретное поле (NULL = жалоба на всю запись)
    field_name VARCHAR(255),

    -- Кто пожаловался
    user_id INTEGER NOT NULL REFERENCES web_users(id) ON DELETE CASCADE,

    -- Описание проблемы
    message TEXT NOT NULL,

    -- Статус жалобы
    status VARCHAR(50) NOT NULL DEFAULT 'pending',

    -- Администратор, рассмотревший жалобу
    reviewed_by_admin_id INTEGER REFERENCES web_users(id) ON DELETE SET NULL,

    -- Комментарий администратора
    admin_comment TEXT,

    -- Связь с исправлением (если было)
    correction_id INTEGER REFERENCES document_corrections(id) ON DELETE SET NULL,

    -- Временные метки
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    reviewed_at TIMESTAMP WITH TIME ZONE,

    -- Constraints
    CONSTRAINT valid_complaint_status CHECK (
        status IN ('pending', 'reviewed', 'resolved', 'rejected')
    )
);

-- ============================================
-- Индексы
-- ============================================

-- Поиск по документу
CREATE INDEX IF NOT EXISTS idx_data_complaints_doc_id
ON data_complaints(doc_id);

-- Поиск по пользователю
CREATE INDEX IF NOT EXISTS idx_data_complaints_user_id
ON data_complaints(user_id);

-- Поиск по статусу
CREATE INDEX IF NOT EXISTS idx_data_complaints_status
ON data_complaints(status);

-- Поиск по дате создания
CREATE INDEX IF NOT EXISTS idx_data_complaints_created_at
ON data_complaints(created_at DESC);

-- Поиск по администратору
CREATE INDEX IF NOT EXISTS idx_data_complaints_admin_id
ON data_complaints(reviewed_by_admin_id)
WHERE reviewed_by_admin_id IS NOT NULL;

-- ============================================
-- Комментарии
-- ============================================
COMMENT ON TABLE data_complaints IS 'Жалобы пользователей на некорректные данные в документах';
COMMENT ON COLUMN data_complaints.doc_id IS 'ID документа в OpenSearch parsed_files';
COMMENT ON COLUMN data_complaints.field_name IS 'Конкретное поле (NULL = жалоба на всю запись)';
COMMENT ON COLUMN data_complaints.user_id IS 'Пользователь, подавший жалобу';
COMMENT ON COLUMN data_complaints.message IS 'Описание проблемы';
COMMENT ON COLUMN data_complaints.status IS 'Статус: pending, reviewed, resolved, rejected';
COMMENT ON COLUMN data_complaints.reviewed_by_admin_id IS 'Администратор, рассмотревший жалобу';
COMMENT ON COLUMN data_complaints.admin_comment IS 'Комментарий администратора';
COMMENT ON COLUMN data_complaints.correction_id IS 'Связь с исправлением документа';

-- ============================================
-- Миграция завершена
-- ============================================
DO $$
BEGIN
    RAISE NOTICE 'Миграция 021_data_complaints.sql завершена успешно';
    RAISE NOTICE 'Создана таблица data_complaints для жалоб пользователей';
END $$;
