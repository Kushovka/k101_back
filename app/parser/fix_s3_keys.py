"""
Скрипт для исправления s3_key в raw_files таблице.

Проблемы:
1. Chunked upload использует temp_hash (16 символов) вместо file_hash (64)
2. Некоторые файлы имеют s3_key как имя файла вместо пути
3. Файлы без file_hash не могут быть найдены по хэшу

Решение: Сканируем MinIO и находим правильный s3_key по:
- file_hash (64 символа) - для обычных загрузок
- metadata.original_filename - для chunked uploads
- проверяем существование текущего s3_key

Использование:
    python fix_s3_keys.py --dry-run  # Только показать что будет исправлено
    python fix_s3_keys.py            # Исправить s3_key в базе данных
"""

import asyncio
import os
import logging
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote
import asyncpg
import aioboto3
from botocore.config import Config

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


class S3KeyFixer:
    """Исправление s3_key в raw_files таблице"""

    def __init__(self, dry_run: bool = True):
        self.dry_run = dry_run
        self.db_url = os.getenv("DB_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")

        # MinIO config
        self.s3_endpoint = os.getenv("MINIO_ENDPOINT", "http://minio:9000")
        self.s3_access_key = os.getenv("MINIO_ACCESS_KEY", "")
        self.s3_secret_key = os.getenv("MINIO_SECRET_KEY", "")
        self.s3_bucket = os.getenv("MINIO_BUCKET", "raw-files")

        self.pool: Optional[asyncpg.Pool] = None

        # Индексы для поиска файлов в MinIO
        self.s3_objects_by_hash: Dict[str, str] = {}  # file_hash (64) -> s3_key
        self.s3_objects_by_short_hash: Dict[str, str] = {}  # short_hash (16) -> s3_key
        self.s3_objects_by_filename: Dict[str, List[str]] = {}  # original_filename -> [s3_keys]
        self.s3_existing_keys: set = set()  # Все существующие ключи

    async def connect_db(self):
        """Подключение к PostgreSQL"""
        self.pool = await asyncpg.create_pool(self.db_url, min_size=1, max_size=5)
        logger.info(f"[DB] Connected to PostgreSQL")

    async def close_db(self):
        """Закрытие соединения"""
        if self.pool:
            await self.pool.close()

    async def scan_minio_bucket(self):
        """
        Сканирование MinIO bucket и создание индексов для поиска файлов.

        Создаёт три индекса:
        1. По file_hash (64 символа) - из имени файла
        2. По short_hash (16 символов) - из имени файла (chunked uploads)
        3. По original_filename - из метаданных S3
        """
        logger.info(f"[S3] Scanning bucket '{self.s3_bucket}'...")

        session = aioboto3.Session()
        config = Config(
            signature_version='s3v4',
            s3={'addressing_style': 'path'}
        )

        total_objects = 0

        async with session.client(
            's3',
            endpoint_url=self.s3_endpoint,
            aws_access_key_id=self.s3_access_key,
            aws_secret_access_key=self.s3_secret_key,
            config=config
        ) as s3:
            paginator = s3.get_paginator('list_objects_v2')

            async for page in paginator.paginate(Bucket=self.s3_bucket):
                if 'Contents' not in page:
                    continue

                for obj in page['Contents']:
                    s3_key = obj['Key']
                    total_objects += 1

                    # Добавляем в set существующих ключей
                    self.s3_existing_keys.add(s3_key)

                    # Пропускаем директории
                    if s3_key.endswith('/'):
                        continue

                    # Извлекаем имя файла из ключа
                    filename = s3_key.split('/')[-1]
                    if not filename:
                        continue

                    # Извлекаем hash из имени файла (часть до расширения)
                    name_parts = filename.rsplit('.', 1)
                    file_hash_part = name_parts[0]

                    # Проверяем длину - 64 символа = полный SHA256, 16 = temp_hash
                    if len(file_hash_part) == 64 and all(c in '0123456789abcdef' for c in file_hash_part.lower()):
                        self.s3_objects_by_hash[file_hash_part.lower()] = s3_key
                    elif len(file_hash_part) == 16 and all(c in '0123456789abcdef' for c in file_hash_part.lower()):
                        self.s3_objects_by_short_hash[file_hash_part.lower()] = s3_key

                    # Получаем метаданные для original_filename
                    try:
                        head = await s3.head_object(Bucket=self.s3_bucket, Key=s3_key)
                        metadata = head.get('Metadata', {})

                        # Support both old (plain) and new (base64) filename formats
                        original_filename = None
                        if 'original_filename_b64' in metadata:
                            # New format: base64 encoded
                            import base64
                            try:
                                original_filename = base64.b64decode(metadata['original_filename_b64']).decode('utf-8')
                            except Exception:
                                pass

                        # Fallback to old format
                        if not original_filename:
                            original_filename = metadata.get('original_filename') or metadata.get('original-filename')
                            if original_filename:
                                # URL decode for old format
                                original_filename = unquote(original_filename)

                        if original_filename:
                            if original_filename not in self.s3_objects_by_filename:
                                self.s3_objects_by_filename[original_filename] = []
                            self.s3_objects_by_filename[original_filename].append(s3_key)
                    except Exception as e:
                        # Пропускаем ошибки метаданных
                        pass

        logger.info(f"[S3] Scan complete:")
        logger.info(f"     Total objects: {total_objects}")
        logger.info(f"     By full hash (64): {len(self.s3_objects_by_hash)}")
        logger.info(f"     By short hash (16): {len(self.s3_objects_by_short_hash)}")
        logger.info(f"     By filename: {len(self.s3_objects_by_filename)}")

    async def find_correct_s3_key(self, file_info: Dict) -> Tuple[Optional[str], str]:
        """
        Найти правильный s3_key для файла.

        Args:
            file_info: Dict с полями id, file_name, file_hash, current_s3_key

        Returns:
            Tuple[correct_s3_key или None, reason]
        """
        file_hash = file_info.get('file_hash')
        file_name = file_info.get('file_name')
        current_key = file_info.get('current_s3_key')

        # 1. Проверяем, существует ли текущий ключ в MinIO
        if current_key and current_key in self.s3_existing_keys:
            return current_key, "current_key_exists"

        # 2. Ищем по полному file_hash (64 символа)
        if file_hash and len(file_hash) == 64:
            correct_key = self.s3_objects_by_hash.get(file_hash.lower())
            if correct_key:
                return correct_key, "found_by_hash_64"

        # 3. Ищем по original_filename в метаданных
        if file_name:
            keys_by_name = self.s3_objects_by_filename.get(file_name, [])
            if len(keys_by_name) == 1:
                return keys_by_name[0], "found_by_filename"
            elif len(keys_by_name) > 1:
                # Несколько файлов с таким именем - берём последний (самый новый)
                # Сортируем по дате в пути (YYYY/MM/DD)
                sorted_keys = sorted(keys_by_name, reverse=True)
                return sorted_keys[0], f"found_by_filename_multiple({len(keys_by_name)})"

        # 4. Не найден
        return None, "not_found_in_minio"

    async def get_all_files(self) -> List[Dict]:
        """Получить все файлы из raw_files"""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT id, file_name, file_hash, s3_key, s3_bucket, processing_status
                FROM raw_files
                ORDER BY created_at DESC
            """)

        return [dict(row) for row in rows]

    async def fix_s3_keys(self):
        """Основная функция исправления"""

        # 1. Подключаемся к БД
        await self.connect_db()

        try:
            # 2. Сканируем MinIO
            await self.scan_minio_bucket()

            if not self.s3_existing_keys:
                logger.error("[FIX] No objects found in MinIO bucket!")
                return

            # 3. Получаем все файлы из БД
            all_files = await self.get_all_files()
            logger.info(f"[DB] Found {len(all_files)} files in raw_files table")

            # 4. Анализируем каждый файл
            stats = {
                'total': len(all_files),
                'ok': 0,
                'fixed': 0,
                'not_found': 0,
                'no_hash': 0
            }

            files_to_fix = []
            files_not_found = []

            for file_info in all_files:
                current_key = file_info['s3_key']
                file_hash = file_info['file_hash']

                correct_key, reason = await self.find_correct_s3_key({
                    'file_hash': file_hash,
                    'file_name': file_info['file_name'],
                    'current_s3_key': current_key
                })

                if reason == "current_key_exists":
                    stats['ok'] += 1
                    continue

                if correct_key:
                    if correct_key != current_key:
                        files_to_fix.append({
                            'id': file_info['id'],
                            'file_name': file_info['file_name'],
                            'file_hash': file_hash,
                            'current_s3_key': current_key,
                            'correct_s3_key': correct_key,
                            'reason': reason,
                            'status': file_info['processing_status']
                        })
                    else:
                        stats['ok'] += 1
                else:
                    if not file_hash:
                        stats['no_hash'] += 1
                    files_not_found.append({
                        'id': file_info['id'],
                        'file_name': file_info['file_name'],
                        'file_hash': file_hash,
                        'current_s3_key': current_key,
                        'status': file_info['processing_status']
                    })

            # 5. Выводим результаты
            logger.info("=" * 70)
            logger.info("[ANALYSIS RESULTS]")
            logger.info(f"  Total files: {stats['total']}")
            logger.info(f"  OK (key exists in MinIO): {stats['ok']}")
            logger.info(f"  Need fix: {len(files_to_fix)}")
            logger.info(f"  Not found in MinIO: {len(files_not_found)}")
            logger.info(f"    - Without file_hash: {stats['no_hash']}")
            logger.info("=" * 70)

            # 6. Показываем файлы для исправления
            if files_to_fix:
                logger.info("\n[FILES TO FIX]")
                for f in files_to_fix[:20]:  # Первые 20
                    logger.info(
                        f"\n  File: {f['file_name']}\n"
                        f"  ID: {f['id']}\n"
                        f"  Status: {f['status']}\n"
                        f"  Current key: {f['current_s3_key']}\n"
                        f"  Correct key: {f['correct_s3_key']}\n"
                        f"  Found by: {f['reason']}"
                    )

                if len(files_to_fix) > 20:
                    logger.info(f"\n  ... and {len(files_to_fix) - 20} more files")

            # 7. Показываем файлы не найденные в MinIO
            if files_not_found:
                logger.info("\n[FILES NOT FOUND IN MINIO]")
                for f in files_not_found[:10]:  # Первые 10
                    logger.info(
                        f"\n  File: {f['file_name']}\n"
                        f"  ID: {f['id']}\n"
                        f"  Status: {f['status']}\n"
                        f"  Current key: {f['current_s3_key']}\n"
                        f"  File hash: {f['file_hash'] or 'NULL'}"
                    )

                if len(files_not_found) > 10:
                    logger.info(f"\n  ... and {len(files_not_found) - 10} more files")

            # 8. Исправляем если не dry-run
            if files_to_fix:
                if not self.dry_run:
                    logger.info("\n[APPLYING FIXES]")
                    fixed_count = 0

                    async with self.pool.acquire() as conn:
                        for f in files_to_fix:
                            await conn.execute("""
                                UPDATE raw_files
                                SET s3_key = $1, updated_at = NOW()
                                WHERE id = $2
                            """, f['correct_s3_key'], f['id'])
                            fixed_count += 1

                    logger.info(f"  ✅ Fixed {fixed_count} files")
                    stats['fixed'] = fixed_count
                else:
                    logger.info("\n[DRY-RUN] No changes made. Run without --dry-run to apply fixes.")

            # 9. Итоговая статистика
            logger.info("\n" + "=" * 70)
            logger.info("[SUMMARY]")
            logger.info(f"  Total files in DB: {stats['total']}")
            logger.info(f"  OK: {stats['ok']}")
            logger.info(f"  Fixed: {stats['fixed']}")
            logger.info(f"  Not found in MinIO: {len(files_not_found)}")

            if self.dry_run:
                logger.info("\n  THIS WAS A DRY RUN - no changes were made!")
                logger.info("  Run without --dry-run to apply fixes")

        finally:
            await self.close_db()


async def check_minio_existence():
    """Проверить какие файлы реально существуют в MinIO"""
    db_url = os.getenv("DB_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
    s3_endpoint = os.getenv("MINIO_ENDPOINT", "http://minio:9000")
    s3_access_key = os.getenv("MINIO_ACCESS_KEY", "")
    s3_secret_key = os.getenv("MINIO_SECRET_KEY", "")
    s3_bucket = os.getenv("MINIO_BUCKET", "raw-files")

    pool = await asyncpg.create_pool(db_url, min_size=1, max_size=2)
    session = aioboto3.Session()
    config = Config(signature_version='s3v4', s3={'addressing_style': 'path'})

    try:
        # Получаем файлы с нестандартным s3_key
        async with pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT id, file_name, file_hash, s3_key, s3_bucket, processing_status
                FROM raw_files
                WHERE s3_key NOT LIKE '%/%/%/%'
                ORDER BY created_at DESC
            """)

        logger.info(f"[CHECK] Found {len(rows)} files with non-standard s3_key format")

        exists_count = 0
        missing_count = 0
        missing_files = []

        async with session.client(
            's3',
            endpoint_url=s3_endpoint,
            aws_access_key_id=s3_access_key,
            aws_secret_access_key=s3_secret_key,
            config=config
        ) as s3:
            for row in rows:
                s3_key = row['s3_key']
                bucket = row['s3_bucket'] or s3_bucket

                try:
                    await s3.head_object(Bucket=bucket, Key=s3_key)
                    exists_count += 1
                except Exception:
                    missing_count += 1
                    missing_files.append({
                        'id': row['id'],
                        'file_name': row['file_name'],
                        's3_key': s3_key,
                        'status': row['processing_status'],
                        'file_hash': row['file_hash']
                    })

        logger.info("=" * 80)
        logger.info("[MINIO CHECK RESULTS]")
        logger.info(f"  Files with non-standard s3_key: {len(rows)}")
        logger.info(f"  Exist in MinIO: {exists_count}")
        logger.info(f"  MISSING from MinIO: {missing_count}")
        logger.info("=" * 80)

        if missing_files:
            logger.info("\n[MISSING FILES - cannot be restarted!]")
            for f in missing_files[:30]:
                logger.info(f"""
  File: {f['file_name'][:60]}
  ID: {f['id']}
  Status: {f['status']}
  s3_key: {f['s3_key']}
""")
            if len(missing_files) > 30:
                logger.info(f"\n  ... and {len(missing_files) - 30} more missing files")

            # Предложение удалить недоступные записи
            logger.info("\n" + "=" * 80)
            logger.info("[ACTION REQUIRED]")
            logger.info(f"  {missing_count} files are missing from MinIO and cannot be restarted.")
            logger.info("  Options:")
            logger.info("  1. Delete these records: python fix_s3_keys.py --delete-missing")
            logger.info("  2. Re-upload the files to MinIO with the same s3_key")

    finally:
        await pool.close()


async def delete_missing_files():
    """Удалить записи о файлах которых нет в MinIO"""
    db_url = os.getenv("DB_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
    s3_endpoint = os.getenv("MINIO_ENDPOINT", "http://minio:9000")
    s3_access_key = os.getenv("MINIO_ACCESS_KEY", "")
    s3_secret_key = os.getenv("MINIO_SECRET_KEY", "")
    s3_bucket = os.getenv("MINIO_BUCKET", "raw-files")

    pool = await asyncpg.create_pool(db_url, min_size=1, max_size=2)
    session = aioboto3.Session()
    config = Config(signature_version='s3v4', s3={'addressing_style': 'path'})

    try:
        # Получаем ВСЕ файлы (проверим все на существование)
        async with pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT id, file_name, s3_key, s3_bucket
                FROM raw_files
            """)

        logger.info(f"[DELETE] Checking {len(rows)} files in MinIO...")

        missing_ids = []

        async with session.client(
            's3',
            endpoint_url=s3_endpoint,
            aws_access_key_id=s3_access_key,
            aws_secret_access_key=s3_secret_key,
            config=config
        ) as s3:
            for i, row in enumerate(rows):
                if i % 1000 == 0:
                    logger.info(f"  Checked {i}/{len(rows)}...")

                s3_key = row['s3_key']
                bucket = row['s3_bucket'] or s3_bucket

                try:
                    await s3.head_object(Bucket=bucket, Key=s3_key)
                except Exception:
                    missing_ids.append(row['id'])

        logger.info(f"[DELETE] Found {len(missing_ids)} files missing from MinIO")

        if missing_ids:
            logger.info(f"[DELETE] Deleting {len(missing_ids)} records from raw_files...")

            async with pool.acquire() as conn:
                # Удаляем связанные записи из parsing_queue
                await conn.execute("""
                    DELETE FROM parsing_queue
                    WHERE raw_file_id = ANY($1::uuid[])
                """, missing_ids)

                # Удаляем из raw_files
                result = await conn.execute("""
                    DELETE FROM raw_files
                    WHERE id = ANY($1::uuid[])
                """, missing_ids)

            logger.info(f"[DELETE] ✅ Deleted {len(missing_ids)} records")
        else:
            logger.info("[DELETE] No missing files to delete")

    finally:
        await pool.close()


async def diagnose_db():
    """Диагностика: показать примеры записей в БД"""
    db_url = os.getenv("DB_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
    pool = await asyncpg.create_pool(db_url, min_size=1, max_size=2)

    try:
        async with pool.acquire() as conn:
            # Получаем примеры файлов
            rows = await conn.fetch("""
                SELECT id, file_name, file_hash, s3_key, processing_status, created_at
                FROM raw_files
                ORDER BY created_at DESC
                LIMIT 20
            """)

            logger.info("=" * 80)
            logger.info("[DIAGNOSIS] Sample records from raw_files table:")
            logger.info("=" * 80)

            for row in rows:
                file_hash = row['file_hash']
                s3_key = row['s3_key']

                # Анализ file_hash
                hash_analysis = "NULL"
                if file_hash:
                    if len(file_hash) == 64 and all(c in '0123456789abcdef' for c in file_hash.lower()):
                        hash_analysis = "OK (SHA256 64 chars)"
                    elif len(file_hash) == 16 and all(c in '0123456789abcdef' for c in file_hash.lower()):
                        hash_analysis = "TEMP (16 chars)"
                    else:
                        # Проверяем на нелатинские символы
                        non_ascii = [c for c in file_hash if ord(c) > 127]
                        if non_ascii:
                            hash_analysis = f"INVALID (contains non-ASCII: {non_ascii[:5]}...)"
                        else:
                            hash_analysis = f"INVALID (length={len(file_hash)})"

                # Анализ s3_key
                key_analysis = "MISSING"
                if s3_key:
                    parts = s3_key.split('/')
                    non_ascii = [c for c in s3_key if ord(c) > 127]
                    if non_ascii:
                        key_analysis = f"INVALID (contains non-ASCII: {''.join(non_ascii[:10])}...)"
                    elif len(parts) >= 4 and parts[0].isdigit() and len(parts[0]) == 4:
                        key_analysis = "OK (YYYY/MM/DD/...)"
                    else:
                        key_analysis = f"SUSPECT (format: {s3_key[:50]}...)"

                logger.info(f"""
  File: {row['file_name'][:50]}...
  ID: {row['id']}
  Status: {row['processing_status']}
  Created: {row['created_at']}
  file_hash: {file_hash[:30] if file_hash else 'NULL'}... [{hash_analysis}]
  s3_key: {s3_key[:50] if s3_key else 'NULL'}... [{key_analysis}]
""")

            # Показать файлы с неправильным s3_key форматом
            bad_keys = await conn.fetch("""
                SELECT id, file_name, file_hash, s3_key, processing_status
                FROM raw_files
                WHERE s3_key NOT LIKE '%/%/%/%'
                ORDER BY created_at DESC
                LIMIT 30
            """)

            if bad_keys:
                logger.info("\n" + "=" * 80)
                logger.info("[FILES WITH INVALID S3_KEY FORMAT]")
                logger.info("=" * 80)
                for row in bad_keys:
                    logger.info(f"""
  File: {row['file_name'][:60]}
  ID: {row['id']}
  Status: {row['processing_status']}
  s3_key: {row['s3_key']}
  file_hash: {row['file_hash'][:40] if row['file_hash'] else 'NULL'}...
""")

            # Статистика
            stats = await conn.fetch("""
                SELECT
                    COUNT(*) as total,
                    COUNT(file_hash) as with_hash,
                    COUNT(*) FILTER (WHERE LENGTH(file_hash) = 64) as hash_64,
                    COUNT(*) FILTER (WHERE LENGTH(file_hash) = 16) as hash_16,
                    COUNT(*) FILTER (WHERE file_hash IS NULL) as hash_null,
                    COUNT(*) FILTER (WHERE s3_key LIKE '%/%/%/%') as key_date_format,
                    COUNT(*) FILTER (WHERE s3_key NOT LIKE '%/%/%/%') as key_other_format
                FROM raw_files
            """)

            s = stats[0]
            logger.info("=" * 80)
            logger.info("[STATISTICS]")
            logger.info(f"  Total files: {s['total']}")
            logger.info(f"  With file_hash: {s['with_hash']}")
            logger.info(f"    - 64 chars (SHA256): {s['hash_64']}")
            logger.info(f"    - 16 chars (temp): {s['hash_16']}")
            logger.info(f"    - NULL: {s['hash_null']}")
            logger.info(f"  s3_key format:")
            logger.info(f"    - YYYY/MM/DD/...: {s['key_date_format']}")
            logger.info(f"    - Other format: {s['key_other_format']}")
            logger.info("=" * 80)

    finally:
        await pool.close()


async def main():
    import argparse

    parser = argparse.ArgumentParser(description='Fix s3_key in raw_files table')
    parser.add_argument('--dry-run', action='store_true', help='Only show what would be fixed')
    parser.add_argument('--diagnose', action='store_true', help='Show diagnosis of DB records')
    parser.add_argument('--check-minio', action='store_true', help='Check which files exist in MinIO')
    parser.add_argument('--delete-missing', action='store_true', help='Delete records for files missing from MinIO')
    args = parser.parse_args()

    if args.diagnose:
        await diagnose_db()
    elif args.check_minio:
        await check_minio_existence()
    elif args.delete_missing:
        await delete_missing_files()
    else:
        fixer = S3KeyFixer(dry_run=args.dry_run)
        await fixer.fix_s3_keys()


if __name__ == "__main__":
    asyncio.run(main())
