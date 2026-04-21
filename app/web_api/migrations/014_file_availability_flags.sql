-- Migration 014: File Availability and OpenSearch Verification Flags
-- Цель: Добавить флаги для отслеживания доступности файлов и верификации данных в OpenSearch
-- Дата создания: 2026-01-16

-- ============================================
-- Добавление флагов доступности файлов
-- ============================================

ALTER TABLE raw_files
ADD COLUMN IF NOT EXISTS file_available BOOLEAN DEFAULT TRUE,
ADD COLUMN IF NOT EXISTS file_deleted_at TIMESTAMP NULL,
ADD COLUMN IF NOT EXISTS opensearch_verified BOOLEAN DEFAULT FALSE;

-- ============================================
-- Комментарии к колонкам
-- ============================================

COMMENT ON COLUMN raw_files.file_available IS 'Доступен ли файл в MinIO для preview из исходника';
COMMENT ON COLUMN raw_files.file_deleted_at IS 'Дата удаления файла из MinIO (для cleanup)';
COMMENT ON COLUMN raw_files.opensearch_verified IS 'Проверено ли что данные попали в OpenSearch после парсинга';

-- ============================================
-- Индексы для быстрой фильтрации
-- ============================================

CREATE INDEX IF NOT EXISTS idx_file_available ON raw_files(file_available);
CREATE INDEX IF NOT EXISTS idx_opensearch_verified ON raw_files(opensearch_verified);
CREATE INDEX IF NOT EXISTS idx_file_deleted_at ON raw_files(file_deleted_at) WHERE file_deleted_at IS NOT NULL;

-- ============================================
-- Обновление существующих записей
-- ============================================

-- Для всех существующих файлов:
-- - Считаем что файлы доступны (file_available = TRUE)
-- - OpenSearch не верифицирован (opensearch_verified = FALSE)
-- Это заставит систему проверить наличие данных в OpenSearch

UPDATE raw_files
SET
    file_available = TRUE,
    opensearch_verified = FALSE
WHERE file_available IS NULL;

-- ============================================
-- Информация о миграции
-- ============================================

-- Эта миграция добавляет:
-- 1. file_available - флаг доступности файла в MinIO (для preview из исходника)
-- 2. file_deleted_at - timestamp удаления файла (для cleanup старых файлов)
-- 3. opensearch_verified - флаг проверки что данные в OpenSearch (для надёжности preview)

-- После применения миграции:
-- 1. Preview будет работать из MinIO (если file_available = TRUE)
-- 2. После парсинга нужно проверять OpenSearch и выставлять opensearch_verified = TRUE
-- 3. Можно настроить cleanup: удалять файлы из MinIO если opensearch_verified = TRUE и прошло N дней
