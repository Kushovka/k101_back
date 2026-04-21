#!/bin/bash

# ===========================================
# Мониторинг Dual Processing (Mini-ELT Phase 1)
# ===========================================

echo "=========================================="
echo " МОНИТОРИНГ DUAL PROCESSING"
echo " Дата: $(date)"
echo "=========================================="
echo ""

# 1. Файлы по статусу (PostgreSQL)
echo "📊 1. ФАЙЛЫ ПО СТАТУСУ (PostgreSQL):"
echo "--------------------------------------"
docker exec postgres psql -U postgres -d k101_db -t -c "SELECT * FROM files_by_status;" 2>/dev/null || echo "⚠️  Представление files_by_status не найдено (миграция не применена)"
echo ""

# 2. Последние 5 обработанных файлов
echo "📄 2. ПОСЛЕДНИЕ 5 ОБРАБОТАННЫХ ФАЙЛОВ:"
echo "--------------------------------------"
docker exec postgres psql -U postgres -d k101_db -t -c "
SELECT
    file_name,
    processing_status,
    extracted_entities,
    pg_size_pretty(file_size) as size,
    to_char(created_at, 'YYYY-MM-DD HH24:MI') as uploaded
FROM raw_files
ORDER BY created_at DESC
LIMIT 5;
" 2>/dev/null || echo "⚠️  Таблица raw_files не найдена (миграция не применена)"
echo ""

# 3. MinIO Storage Usage
echo "💾 3. ИСПОЛЬЗОВАНИЕ MINIO:"
echo "--------------------------------------"
docker exec minio mc du local/raw-files/ 2>/dev/null || echo "⚠️  MinIO недоступен или bucket не создан"
echo ""

# 4. Количество объектов в MinIO
echo "📦 4. КОЛИЧЕСТВО ФАЙЛОВ В MINIO:"
echo "--------------------------------------"
docker exec minio mc ls local/raw-files/ --recursive 2>/dev/null | wc -l || echo "⚠️  MinIO недоступен"
echo ""

# 5. OpenSearch индекс
echo "🔍 5. OPENSEARCH ИНДЕКС parsed_files:"
echo "--------------------------------------"
curl -s "http://localhost:19200/parsed_files/_count" | jq '.count' 2>/dev/null || echo "⚠️  OpenSearch недоступен"
echo ""

# 6. Статус сервисов
echo "🏥 6. СТАТУС СЕРВИСОВ:"
echo "--------------------------------------"
docker-compose ps | grep -E "minio|postgres|opensearch|redis|celery" || echo "⚠️  Не удалось получить статус сервисов"
echo ""

# 7. Ошибки в логах Celery (последние 10 минут)
echo "⚠️  7. ОШИБКИ В ЛОГАХ CELERY:"
echo "--------------------------------------"
docker logs celery_worker --since 10m 2>&1 | grep -i "ERROR\|FAILED" | tail -n 10 || echo "✅ Ошибок не найдено"
echo ""

# 8. Статистика обработки (последние 7 дней)
echo "📈 8. СТАТИСТИКА ОБРАБОТКИ (7 ДНЕЙ):"
echo "--------------------------------------"
docker exec postgres psql -U postgres -d k101_db -t -c "
SELECT * FROM processing_stats
WHERE date >= CURRENT_DATE - INTERVAL '7 days'
ORDER BY date DESC;
" 2>/dev/null || echo "⚠️  Представление processing_stats не найдено"
echo ""

echo "=========================================="
echo " МОНИТОРИНГ ЗАВЕРШЕН"
echo "=========================================="
