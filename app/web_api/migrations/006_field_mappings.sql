-- 006_field_mappings.sql
-- Таблица для маппинга реквизитов файлов на читаемые названия

-- ============================================
-- Таблица: field_mappings
-- Назначение: Хранение маппингов полей для удобного отображения
-- ============================================
CREATE TABLE IF NOT EXISTS field_mappings (
    id SERIAL PRIMARY KEY,

    -- Связь с файлом (опционально - может быть глобальным маппингом)
    raw_file_id UUID REFERENCES raw_files(id) ON DELETE CASCADE,

    -- Оригинальное имя поля в файле
    original_field_name TEXT NOT NULL,

    -- Алиас (читаемое название)
    display_name TEXT NOT NULL,

    -- Тип данных (для валидации и форматирования)
    field_type TEXT,
    -- Возможные значения: string, number, date, phone, email, etc.

    -- Описание поля (опционально)
    description TEXT,

    -- Является ли это глобальным маппингом (для всех файлов)
    is_global BOOLEAN DEFAULT FALSE,

    -- Метаданные
    created_by_user_id INTEGER,  -- Who created this mapping
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),

    -- Уникальность: одно поле = один маппинг на файл
    UNIQUE(raw_file_id, original_field_name)
);

-- Индексы
CREATE INDEX IF NOT EXISTS idx_field_mappings_file_id ON field_mappings(raw_file_id);
CREATE INDEX IF NOT EXISTS idx_field_mappings_original_field ON field_mappings(original_field_name);
CREATE INDEX IF NOT EXISTS idx_field_mappings_global ON field_mappings(is_global) WHERE is_global = TRUE;
CREATE INDEX IF NOT EXISTS idx_field_mappings_created_by ON field_mappings(created_by_user_id);

-- Partial unique index для глобальных маппингов
-- Гарантирует уникальность original_field_name для глобальных маппингов (where is_global = TRUE AND raw_file_id IS NULL)
CREATE UNIQUE INDEX IF NOT EXISTS idx_field_mappings_global_unique
    ON field_mappings(original_field_name)
    WHERE is_global = TRUE AND raw_file_id IS NULL;

-- Триггер для обновления updated_at
CREATE OR REPLACE FUNCTION update_field_mappings_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS update_field_mappings_updated_at ON field_mappings;
CREATE TRIGGER update_field_mappings_updated_at
    BEFORE UPDATE ON field_mappings
    FOR EACH ROW
    EXECUTE FUNCTION update_field_mappings_updated_at();

-- ============================================
-- Представление: field_mappings с информацией о файлах
-- ============================================
CREATE OR REPLACE VIEW field_mappings_with_files AS
SELECT
    fm.id,
    fm.raw_file_id,
    fm.original_field_name,
    fm.display_name,
    fm.field_type,
    fm.description,
    fm.is_global,
    fm.created_by_user_id,
    fm.created_at,
    fm.updated_at,
    rf.file_name,
    rf.file_description
FROM field_mappings fm
LEFT JOIN raw_files rf ON fm.raw_file_id = rf.id
ORDER BY fm.is_global DESC, rf.file_name, fm.original_field_name;

-- ============================================
-- Комментарии
-- ============================================
COMMENT ON TABLE field_mappings IS 'Маппинги полей файлов на читаемые названия';
COMMENT ON COLUMN field_mappings.original_field_name IS 'Оригинальное имя поля в файле (например: "phone_number")';
COMMENT ON COLUMN field_mappings.display_name IS 'Читаемое название для отображения (например: "Телефон")';
COMMENT ON COLUMN field_mappings.is_global IS 'Глобальный маппинг (применяется ко всем файлам, если нет специфичного)';
COMMENT ON COLUMN field_mappings.field_type IS 'Тип данных: string, number, date, phone, email, etc.';

-- ============================================
-- Примеры использования
-- ============================================
-- Создать глобальный маппинг (для всех файлов):
-- INSERT INTO field_mappings (original_field_name, display_name, field_type, is_global)
-- VALUES ('phone_number', 'Телефон', 'phone', TRUE);

-- Создать маппинг для конкретного файла:
-- INSERT INTO field_mappings (raw_file_id, original_field_name, display_name, field_type, created_by_user_id)
-- VALUES ('uuid-file-id', 'email_address', 'Email', 'email', 1);

-- Получить маппинги для файла (с учетом глобальных):
-- SELECT * FROM field_mappings
-- WHERE raw_file_id = 'uuid-file-id' OR (is_global = TRUE AND raw_file_id IS NULL);

-- Получить маппинги с информацией о файлах:
-- SELECT * FROM field_mappings_with_files LIMIT 10;

-- ============================================
-- Предустановленные глобальные маппинги
-- ============================================
-- Вставляем предустановленные глобальные маппинги
-- Используем DO блок для игнорирования дубликатов
DO $$
BEGIN
    INSERT INTO field_mappings (original_field_name, display_name, field_type, is_global, raw_file_id)
    VALUES
        ('first_name', 'Имя', 'string', TRUE, NULL),
        ('last_name', 'Фамилия', 'string', TRUE, NULL),
        ('middle_name', 'Отчество', 'string', TRUE, NULL),
        ('phone', 'Телефон', 'phone', TRUE, NULL),
        ('phone_number', 'Телефон', 'phone', TRUE, NULL),
        ('email', 'Email', 'email', TRUE, NULL),
        ('email_address', 'Email', 'email', TRUE, NULL),
        ('age', 'Возраст', 'number', TRUE, NULL),
        ('birthday', 'Дата рождения', 'date', TRUE, NULL),
        ('birthdate', 'Дата рождения', 'date', TRUE, NULL),
        ('address', 'Адрес', 'string', TRUE, NULL),
        ('city', 'Город', 'string', TRUE, NULL),
        ('gender', 'Пол', 'string', TRUE, NULL),
        ('snils', 'СНИЛС', 'string', TRUE, NULL),
        ('ipn', 'ИПН', 'string', TRUE, NULL);
EXCEPTION
    WHEN unique_violation THEN
        -- Ignore duplicate key errors (if mappings already exist)
        RAISE NOTICE 'Some global mappings already exist, skipping duplicates';
END $$;

-- ============================================
-- Миграция завершена
-- ============================================
DO $$
BEGIN
    RAISE NOTICE 'Миграция 006_field_mappings.sql завершена успешно';
    RAISE NOTICE 'Создана таблица field_mappings для маппинга полей';
    RAISE NOTICE 'Добавлены предустановленные глобальные маппинги';
END $$;
