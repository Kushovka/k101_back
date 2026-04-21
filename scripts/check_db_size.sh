#!/bin/bash
# Проверка размера таблиц в PostgreSQL

echo "=== PostgreSQL Database Size Check ==="
echo ""

# Общий размер БД
echo "Total database size:"
docker exec postgres psql -U postgres -d k101_db -c "SELECT pg_size_pretty(pg_database_size('k101_db'));"

echo ""
echo "Size by table:"
docker exec postgres psql -U postgres -d k101_db -c "
SELECT
    schemaname,
    tablename,
    pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) AS size,
    pg_total_relation_size(schemaname||'.'||tablename) AS size_bytes
FROM pg_tables
WHERE schemaname = 'public'
ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC;
"

echo ""
echo "Row counts:"
docker exec postgres psql -U postgres -d k101_db -c "
SELECT
    'raw_files' as table_name,
    COUNT(*) as row_count
FROM raw_files
UNION ALL
SELECT 'web_users', COUNT(*) FROM web_users
UNION ALL
SELECT 'source_tracking', COUNT(*) FROM source_tracking
UNION ALL
SELECT 'entity_extraction_jobs', COUNT(*) FROM entity_extraction_jobs;
"
