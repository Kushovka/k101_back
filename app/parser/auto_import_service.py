#!/usr/bin/env python3
"""
Auto Import Service - автоматический импорт файлов из MinIO

Сервис мониторит bucket MinIO и автоматически импортирует новые файлы.
Можно запустить как standalone сервис или как часть docker-compose.

Запуск:
    docker-compose exec parser python /app/auto_import_service.py

Или с кастомными параметрами:
    python auto_import_service.py --interval 60 --bucket raw-files --watch-prefix incoming/
"""

import asyncio
import logging
import os
import sys
import time
from datetime import datetime
from typing import List, Dict, Set, Optional
import aioboto3
import psycopg2
from psycopg2.extras import RealDictCursor
from urllib.parse import urlparse
import argparse

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Конфигурация из переменных окружения
MINIO_URL = os.getenv("MINIO_URL", "http://minio:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY", "")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY", "")
MINIO_BUCKET = os.getenv("MINIO_BUCKET", "raw-files")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
PARSER_API_URL = os.getenv("PARSER_API_URL", "http://localhost:8001")

# Интервал проверки (секунды)
DEFAULT_CHECK_INTERVAL = int(os.getenv("AUTO_IMPORT_INTERVAL", "60"))

# Префикс для автоимпорта (например, "incoming/" - только файлы из этой папки)
DEFAULT_WATCH_PREFIX = os.getenv("AUTO_IMPORT_PREFIX", "")


class MinIOAutoImporter:
    """Автоматический импорт файлов из MinIO"""

    def __init__(
        self,
        minio_url: str = MINIO_URL,
        access_key: str = MINIO_ACCESS_KEY,
        secret_key: str = MINIO_SECRET_KEY,
        bucket: str = MINIO_BUCKET,
        db_url: str = DATABASE_URL,
        check_interval: int = DEFAULT_CHECK_INTERVAL,
        watch_prefix: str = DEFAULT_WATCH_PREFIX
    ):
        self.minio_url = minio_url
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        self.check_interval = check_interval
        self.watch_prefix = watch_prefix
        self.session = aioboto3.Session()
        self.running = False

        # Парсим DATABASE_URL для psycopg2
        parsed = urlparse(db_url)
        self.db_params = {
            'host': parsed.hostname,
            'port': parsed.port or 5432,
            'database': parsed.path[1:],
            'user': parsed.username,
            'password': parsed.password
        }

        # Кэш обработанных файлов (s3_key -> timestamp)
        self.processed_files: Set[str] = set()

        logger.info(f"[AUTO-IMPORT] Инициализация:")
        logger.info(f"  MinIO: {self.minio_url}")
        logger.info(f"  Bucket: {self.bucket}")
        logger.info(f"  Watch prefix: '{self.watch_prefix}' (пусто = все файлы)")
        logger.info(f"  Check interval: {self.check_interval}s")

    def _get_db_connection(self, max_retries=5, initial_delay=1):
        """
        Получить подключение к PostgreSQL с retry механизмом

        Args:
            max_retries: Максимальное количество попыток подключения
            initial_delay: Начальная задержка в секундах (удваивается с каждой попыткой)
        """
        delay = initial_delay
        last_error = None

        for attempt in range(max_retries):
            try:
                conn = psycopg2.connect(**self.db_params)
                if attempt > 0:
                    logger.info(f"[AUTO-IMPORT] Подключение к PostgreSQL успешно установлено после {attempt + 1} попыток")
                return conn
            except (psycopg2.OperationalError, Exception) as e:
                last_error = e
                if attempt < max_retries - 1:
                    logger.warning(f"[AUTO-IMPORT] Ошибка подключения к PostgreSQL (попытка {attempt + 1}/{max_retries}): {e}")
                    logger.info(f"[AUTO-IMPORT] Повторная попытка через {delay} секунд...")
                    time.sleep(delay)
                    delay *= 2  # Exponential backoff
                else:
                    logger.error(f"[AUTO-IMPORT] Не удалось подключиться к PostgreSQL после {max_retries} попыток: {e}")

        raise last_error

    async def list_minio_files(self) -> List[Dict]:
        """
        Получить список всех файлов из MinIO bucket

        Returns:
            List of dicts with keys: 's3_key', 'size', 'last_modified', 'etag'
        """
        try:
            async with self.session.client(
                's3',
                endpoint_url=self.minio_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                files = []

                # List objects с пагинацией
                paginator = s3.get_paginator('list_objects_v2')

                params = {'Bucket': self.bucket}
                if self.watch_prefix:
                    params['Prefix'] = self.watch_prefix

                async for page in paginator.paginate(**params):
                    if 'Contents' not in page:
                        continue

                    for obj in page['Contents']:
                        s3_key = obj['Key']

                        # Пропускаем папки (ключи, заканчивающиеся на /)
                        if s3_key.endswith('/'):
                            continue

                        files.append({
                            's3_key': s3_key,
                            'size': obj['Size'],
                            'last_modified': obj['LastModified'],
                            'etag': obj['ETag'].strip('"')
                        })

                return files

        except Exception as e:
            logger.error(f"[AUTO-IMPORT] Ошибка при получении списка файлов из MinIO: {e}")
            return []

    def get_imported_files(self) -> Set[str]:
        """
        Получить список уже импортированных файлов из PostgreSQL

        Returns:
            Set of s3_key strings
        """
        try:
            conn = self._get_db_connection()
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("""
                    SELECT DISTINCT s3_key
                    FROM raw_files
                    WHERE s3_key IS NOT NULL
                """)

                rows = cur.fetchall()
                conn.close()

                return {row['s3_key'] for row in rows}

        except Exception as e:
            logger.error(f"[AUTO-IMPORT] Ошибка при получении списка импортированных файлов: {e}")
            return set()

    async def import_file(self, s3_key: str, file_size: int) -> bool:
        """
        Импортировать файл через внутренний API

        Args:
            s3_key: Ключ файла в MinIO
            file_size: Размер файла (для логов)

        Returns:
            True если успешно импортировано
        """
        try:
            # Используем прямой импорт через функцию вместо HTTP запроса
            # Это быстрее и надежнее внутри одного контейнера
            from import_handler import import_file_from_minio_internal

            logger.info(f"[AUTO-IMPORT] Импорт файла: {s3_key} ({file_size} bytes)")

            # Извлекаем оригинальное имя файла из пути
            original_filename = s3_key.split('/')[-1]

            result = await import_file_from_minio_internal(
                s3_key=s3_key,
                original_filename=original_filename,
                user_id=None  # Системный импорт
            )

            if result and result.get('raw_file_id'):
                logger.info(f"[AUTO-IMPORT] ✅ Успешно импортировано: {s3_key}")
                logger.info(f"  raw_file_id: {result['raw_file_id']}")
                logger.info(f"  task_id: {result.get('task_id', 'N/A')}")
                return True
            else:
                logger.warning(f"[AUTO-IMPORT] ⚠️ Импорт вернул неожиданный результат: {result}")
                return False

        except Exception as e:
            logger.error(f"[AUTO-IMPORT] ❌ Ошибка импорта файла {s3_key}: {e}", exc_info=True)
            return False

    async def check_and_import_new_files(self) -> Dict[str, int]:
        """
        Проверить MinIO и импортировать новые файлы

        Returns:
            Dict со статистикой: {'checked': N, 'new': M, 'imported': K, 'failed': L}
        """
        stats = {
            'checked': 0,
            'new': 0,
            'imported': 0,
            'failed': 0,
            'skipped': 0
        }

        try:
            # 1. Получить список файлов из MinIO
            minio_files = await self.list_minio_files()
            stats['checked'] = len(minio_files)

            if not minio_files:
                logger.info(f"[AUTO-IMPORT] Нет файлов в bucket '{self.bucket}' с префиксом '{self.watch_prefix}'")
                return stats

            logger.info(f"[AUTO-IMPORT] Найдено {len(minio_files)} файлов в MinIO")

            # 2. Получить список уже импортированных файлов
            imported_keys = self.get_imported_files()
            logger.info(f"[AUTO-IMPORT] Уже импортировано: {len(imported_keys)} файлов")

            # 2.5. Очистить кэш от файлов, которые были удалены из БД
            removed_from_db = self.processed_files - imported_keys
            if removed_from_db:
                logger.info(f"[AUTO-IMPORT] 🔄 Обнаружено {len(removed_from_db)} файлов удалённых из БД, будут повторно импортированы")
                for key in removed_from_db:
                    logger.info(f"  - {key}")
                self.processed_files -= removed_from_db

            # 3. Найти новые файлы
            new_files = [
                f for f in minio_files
                if f['s3_key'] not in imported_keys and f['s3_key'] not in self.processed_files
            ]

            stats['new'] = len(new_files)

            if not new_files:
                logger.info("[AUTO-IMPORT] Новых файлов не найдено")
                return stats

            logger.info(f"[AUTO-IMPORT] 🆕 Найдено {len(new_files)} новых файлов для импорта")

            # 4. Импортировать каждый новый файл
            for file_info in new_files:
                s3_key = file_info['s3_key']

                # Проверяем расширение файла (только CSV/Excel)
                if not any(s3_key.lower().endswith(ext) for ext in ['.csv', '.xlsx', '.xls']):
                    logger.info(f"[AUTO-IMPORT] ⏭️ Пропуск файла (неподдерживаемый формат): {s3_key}")
                    stats['skipped'] += 1
                    self.processed_files.add(s3_key)
                    continue

                success = await self.import_file(s3_key, file_info['size'])

                if success:
                    stats['imported'] += 1
                    self.processed_files.add(s3_key)
                else:
                    stats['failed'] += 1

                # Небольшая задержка между импортами
                await asyncio.sleep(1)

            return stats

        except Exception as e:
            logger.error(f"[AUTO-IMPORT] Ошибка при проверке и импорте: {e}", exc_info=True)
            return stats

    async def run(self):
        """Запустить сервис автоимпорта"""
        self.running = True
        logger.info("=" * 70)
        logger.info("🚀 AUTO-IMPORT SERVICE STARTED")
        logger.info("=" * 70)

        iteration = 0

        try:
            while self.running:
                iteration += 1
                logger.info(f"\n{'='*70}")
                logger.info(f"🔄 Проверка #{iteration} - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
                logger.info(f"{'='*70}")

                stats = await self.check_and_import_new_files()

                logger.info(f"\n📊 Статистика проверки #{iteration}:")
                logger.info(f"  Проверено файлов: {stats['checked']}")
                logger.info(f"  Новых файлов: {stats['new']}")
                logger.info(f"  Успешно импортировано: {stats['imported']}")
                logger.info(f"  Пропущено: {stats['skipped']}")
                logger.info(f"  Ошибок: {stats['failed']}")

                logger.info(f"\n⏳ Следующая проверка через {self.check_interval} секунд...")
                logger.info("   (Нажмите Ctrl+C для остановки)")

                await asyncio.sleep(self.check_interval)

        except KeyboardInterrupt:
            logger.info("\n⚠️ Получен сигнал остановки (Ctrl+C)")
        except Exception as e:
            logger.error(f"\n❌ Критическая ошибка в цикле автоимпорта: {e}", exc_info=True)
        finally:
            self.running = False
            logger.info("\n" + "=" * 70)
            logger.info("🛑 AUTO-IMPORT SERVICE STOPPED")
            logger.info("=" * 70)

    def stop(self):
        """Остановить сервис"""
        self.running = False


async def main():
    """Главная функция"""
    parser = argparse.ArgumentParser(description='MinIO Auto Import Service')
    parser.add_argument('--interval', type=int, default=DEFAULT_CHECK_INTERVAL,
                       help='Интервал проверки в секундах (по умолчанию: 60)')
    parser.add_argument('--bucket', type=str, default=MINIO_BUCKET,
                       help=f'MinIO bucket (по умолчанию: {MINIO_BUCKET})')
    parser.add_argument('--watch-prefix', type=str, default=DEFAULT_WATCH_PREFIX,
                       help='Префикс для отслеживания, например "incoming/" (по умолчанию: все файлы)')
    parser.add_argument('--minio-url', type=str, default=MINIO_URL,
                       help=f'MinIO URL (по умолчанию: {MINIO_URL})')

    args = parser.parse_args()

    importer = MinIOAutoImporter(
        minio_url=args.minio_url,
        bucket=args.bucket,
        check_interval=args.interval,
        watch_prefix=args.watch_prefix
    )

    await importer.run()


if __name__ == "__main__":
    print("\n" + "=" * 70)
    print("MinIO AUTO-IMPORT SERVICE")
    print("=" * 70)
    print("\nОписание:")
    print("  Автоматически импортирует новые файлы из MinIO bucket")
    print("\nИспользование:")
    print("  python auto_import_service.py [опции]")
    print("\nОпции:")
    print("  --interval N        Интервал проверки в секундах (по умолчанию: 60)")
    print("  --bucket NAME       MinIO bucket (по умолчанию: raw-files)")
    print("  --watch-prefix DIR  Отслеживать только файлы с префиксом (например: incoming/)")
    print("  --minio-url URL     MinIO URL")
    print("\nПримеры:")
    print("  python auto_import_service.py")
    print("  python auto_import_service.py --interval 30")
    print("  python auto_import_service.py --watch-prefix incoming/ --interval 120")
    print("=" * 70 + "\n")

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n✅ Сервис остановлен пользователем")
        sys.exit(0)
