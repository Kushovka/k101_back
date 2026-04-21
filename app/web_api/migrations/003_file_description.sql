-- 003_file_description.sql
-- Добавление поля file_description для человеко-читаемых описаний файлов

-- ============================================
-- Добавление колонки file_description
-- ============================================
ALTER TABLE raw_files
ADD COLUMN IF NOT EXISTS file_description TEXT;

-- ============================================
-- Комментарий
-- ============================================
COMMENT ON COLUMN raw_files.file_description IS 'Описание базы данных для пользователей (например: "База клиентов 2024"). Если NULL - используется file_name';

-- ============================================
-- Индекс для быстрого поиска по описанию
-- ============================================
CREATE INDEX IF NOT EXISTS idx_raw_files_description
ON raw_files(file_description)
WHERE file_description IS NOT NULL;

-- ============================================
-- Представление: файлы с описаниями
-- ============================================
CREATE OR REPLACE VIEW files_with_descriptions AS
SELECT
    id,
    file_name,
    file_description,
    COALESCE(file_description, file_name) as display_name,  -- Приоритет: описание > имя файла
    file_size,
    file_type,
    processing_status,
    upload_date,
    created_at,
    updated_at
FROM raw_files
ORDER BY created_at DESC;

-- ============================================
-- Пример использования
-- ============================================
-- Обновить описание для файла:
-- UPDATE raw_files SET file_description = 'База клиентов 2024' WHERE id = 'uuid-here';

-- Получить файлы с описаниями:
-- SELECT * FROM files_with_descriptions LIMIT 10;

-- Поиск файлов по описанию:
-- SELECT * FROM files_with_descriptions WHERE file_description ILIKE '%клиент%';

-- ============================================
-- Миграция завершена
-- ============================================
DO $$
BEGIN
    RAISE NOTICE 'Миграция 003_file_description.sql завершена успешно';
    RAISE NOTICE 'Добавлена колонка file_description для описания файлов';
    RAISE NOTICE 'Создано VIEW files_with_descriptions для удобного доступа';
END $$;
