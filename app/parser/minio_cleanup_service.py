#!/usr/bin/env python3
"""
MinIO Cleanup Service - автоматическая очистка старых файлов из MinIO

Сервис проверяет свободное место на диске и при нехватке (<10% свободно)
удаляет файлы старше MINIO_RETENTION_DAYS из MinIO, помечая их в БД.

Запуск:
    docker compose --profile cleanup up minio_cleanup
"""

import asyncio
import logging
import os
import shutil
import sys
import time
from datetime import datetime
from typing import List, Dict
from urllib.parse import urlparse

import aioboto3
import psycopg2
from psycopg2.extras import RealDictCursor

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Конфигурация из переменных окружения
MINIO_URL = os.getenv("MINIO_URL", "http://minio:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY", "minioadmin")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY", "minioadmin123")
MINIO_BUCKET = os.getenv("MINIO_BUCKET", "raw-files")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")

# Cleanup-специфичные настройки
RETENTION_DAYS = int(os.getenv("MINIO_RETENTION_DAYS", "30"))
CHECK_INTERVAL = int(os.getenv("CLEANUP_CHECK_INTERVAL", "3600"))
DISK_THRESHOLD_PERCENT = int(os.getenv("CLEANUP_DISK_THRESHOLD_PERCENT", "10"))
DISK_CHECK_PATH = os.getenv("CLEANUP_DISK_CHECK_PATH", "/mnt/minio_data")


class MinIOCleanupService:
    """Автоматическая очистка старых файлов из MinIO при нехватке места"""

    def __init__(
        self,
        minio_url: str = MINIO_URL,
        access_key: str = MINIO_ACCESS_KEY,
        secret_key: str = MINIO_SECRET_KEY,
        bucket: str = MINIO_BUCKET,
        db_url: str = DATABASE_URL,
        retention_days: int = RETENTION_DAYS,
        check_interval: int = CHECK_INTERVAL,
        disk_threshold_percent: int = DISK_THRESHOLD_PERCENT,
        disk_check_path: str = DISK_CHECK_PATH,
    ):
        self.minio_url = minio_url
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        self.retention_days = retention_days
        self.check_interval = check_interval
        self.disk_threshold_percent = disk_threshold_percent
        self.disk_check_path = disk_check_path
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

        logger.info("[CLEANUP] Инициализация:")
        logger.info(f"  MinIO: {self.minio_url}")
        logger.info(f"  Bucket: {self.bucket}")
        logger.info(f"  Retention days: {self.retention_days}")
        logger.info(f"  Check interval: {self.check_interval}s")
        logger.info(f"  Disk threshold: {self.disk_threshold_percent}%")
        logger.info(f"  Disk check path: {self.disk_check_path}")

    def _get_db_connection(self, max_retries=5, initial_delay=1):
        """Получить подключение к PostgreSQL с retry механизмом"""
        delay = initial_delay
        last_error = None

        for attempt in range(max_retries):
            try:
                conn = psycopg2.connect(**self.db_params)
                if attempt > 0:
                    logger.info(f"[CLEANUP] Подключение к PostgreSQL успешно после {attempt + 1} попыток")
                return conn
            except (psycopg2.OperationalError, Exception) as e:
                last_error = e
                if attempt < max_retries - 1:
                    logger.warning(f"[CLEANUP] Ошибка подключения к PostgreSQL (попытка {attempt + 1}/{max_retries}): {e}")
                    time.sleep(delay)
                    delay *= 2
                else:
                    logger.error(f"[CLEANUP] Не удалось подключиться к PostgreSQL после {max_retries} попыток: {e}")

        raise last_error

    def check_disk_usage(self) -> Dict:
        """
        Проверить использование диска.

        Returns:
            Dict с ключами: total, used, free, free_percent, needs_cleanup
        """
        try:
            usage = shutil.disk_usage(self.disk_check_path)
            free_percent = (usage.free / usage.total) * 100

            result = {
                'total': usage.total,
                'used': usage.used,
                'free': usage.free,
                'total_gb': round(usage.total / (1024**3), 2),
                'used_gb': round(usage.used / (1024**3), 2),
                'free_gb': round(usage.free / (1024**3), 2),
                'free_percent': round(free_percent, 2),
                'needs_cleanup': free_percent < self.disk_threshold_percent
            }

            return result

        except OSError as e:
            logger.error(f"[CLEANUP] Ошибка проверки диска ({self.disk_check_path}): {e}")
            # При ошибке проверки диска не запускаем очистку
            return {
                'total': 0, 'used': 0, 'free': 0,
                'total_gb': 0, 'used_gb': 0, 'free_gb': 0,
                'free_percent': 100, 'needs_cleanup': False,
                'error': str(e)
            }

    def get_expired_files(self) -> List[Dict]:
        """
        Получить список файлов старше retention period, которые ещё доступны в MinIO.

        Returns:
            List of dicts: id, s3_key, s3_bucket, file_name, file_size, created_at
        """
        try:
            conn = self._get_db_connection()
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("""
                    SELECT id, s3_key, s3_bucket, file_name, file_size, created_at
                    FROM raw_files
                    WHERE file_available = TRUE
                      AND created_at < NOW() - INTERVAL '%s days'
                      AND s3_key IS NOT NULL
                    ORDER BY created_at ASC
                """, (self.retention_days,))

                rows = cur.fetchall()
            conn.close()

            return [dict(row) for row in rows]

        except Exception as e:
            logger.error(f"[CLEANUP] Ошибка получения списка файлов для очистки: {e}")
            return []

    async def delete_from_minio(self, s3_key: str, s3_bucket: str = None) -> bool:
        """
        Удалить объект из MinIO.

        Args:
            s3_key: Ключ объекта в MinIO
            s3_bucket: Bucket (если None, используется self.bucket)

        Returns:
            True если удаление успешно
        """
        bucket = s3_bucket or self.bucket
        try:
            async with self.session.client(
                's3',
                endpoint_url=self.minio_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                await s3.delete_object(Bucket=bucket, Key=s3_key)
                return True

        except Exception as e:
            logger.error(f"[CLEANUP] Ошибка удаления {s3_key} из MinIO: {e}")
            return False

    def mark_file_deleted(self, file_id: str) -> bool:
        """
        Пометить файл как удалённый в БД.

        Args:
            file_id: UUID файла в raw_files

        Returns:
            True если обновление успешно
        """
        try:
            conn = self._get_db_connection()
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE raw_files
                    SET file_available = FALSE,
                        file_deleted_at = NOW()
                    WHERE id = %s
                """, (str(file_id),))
                conn.commit()
            conn.close()
            return True

        except Exception as e:
            logger.error(f"[CLEANUP] Ошибка обновления БД для файла {file_id}: {e}")
            return False

    async def perform_cleanup(self) -> Dict:
        """
        Выполнить очистку: удалить старые файлы из MinIO и пометить в БД.

        Returns:
            Dict со статистикой: deleted, failed, freed_bytes
        """
        stats = {
            'deleted': 0,
            'failed': 0,
            'freed_bytes': 0,
        }

        expired_files = self.get_expired_files()

        if not expired_files:
            logger.info("[CLEANUP] Нет файлов для очистки (все файлы моложе retention period)")
            return stats

        logger.info(f"[CLEANUP] Найдено {len(expired_files)} файлов старше {self.retention_days} дней")

        for file_info in expired_files:
            file_id = file_info['id']
            s3_key = file_info['s3_key']
            s3_bucket = file_info.get('s3_bucket') or self.bucket
            file_name = file_info.get('file_name', 'unknown')
            file_size = file_info.get('file_size') or 0

            logger.info(f"[CLEANUP] Удаление: {file_name} (s3://{s3_bucket}/{s3_key}, {file_size} bytes)")

            # 1. Удалить из MinIO
            minio_ok = await self.delete_from_minio(s3_key, s3_bucket)
            if not minio_ok:
                stats['failed'] += 1
                continue

            # 2. Пометить в БД
            db_ok = self.mark_file_deleted(file_id)
            if not db_ok:
                stats['failed'] += 1
                logger.warning(f"[CLEANUP] Файл удалён из MinIO, но не помечен в БД: {file_id}")
                continue

            stats['deleted'] += 1
            stats['freed_bytes'] += file_size
            logger.info(f"[CLEANUP] OK: {file_name}")

            # Небольшая задержка между удалениями
            await asyncio.sleep(0.1)

        return stats

    async def check_and_cleanup(self) -> Dict:
        """
        Проверить диск и при необходимости выполнить очистку.

        Returns:
            Dict со статистикой
        """
        disk = self.check_disk_usage()

        logger.info(f"[CLEANUP] Диск: {disk['used_gb']}GB / {disk['total_gb']}GB "
                    f"(свободно: {disk['free_gb']}GB, {disk['free_percent']}%)")

        if not disk['needs_cleanup']:
            logger.info(f"[CLEANUP] Места достаточно ({disk['free_percent']}% >= {self.disk_threshold_percent}%), очистка не требуется")
            return {'disk': disk, 'cleanup': None}

        logger.warning(f"[CLEANUP] Мало места на диске ({disk['free_percent']}% < {self.disk_threshold_percent}%), запуск очистки...")

        cleanup_stats = await self.perform_cleanup()

        freed_mb = round(cleanup_stats['freed_bytes'] / (1024**2), 2)
        logger.info(f"[CLEANUP] Итого: удалено {cleanup_stats['deleted']} файлов, "
                    f"освобождено {freed_mb} MB, ошибок: {cleanup_stats['failed']}")

        return {'disk': disk, 'cleanup': cleanup_stats}

    async def run(self):
        """Запустить сервис очистки"""
        self.running = True
        logger.info("=" * 70)
        logger.info("MINIO CLEANUP SERVICE STARTED")
        logger.info("=" * 70)

        iteration = 0

        try:
            while self.running:
                iteration += 1
                logger.info(f"\n{'='*70}")
                logger.info(f"Проверка #{iteration} - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
                logger.info(f"{'='*70}")

                result = await self.check_and_cleanup()

                if result.get('cleanup'):
                    stats = result['cleanup']
                    logger.info(f"\nСтатистика очистки #{iteration}:")
                    logger.info(f"  Удалено файлов: {stats['deleted']}")
                    logger.info(f"  Ошибок: {stats['failed']}")
                    logger.info(f"  Освобождено: {round(stats['freed_bytes'] / (1024**2), 2)} MB")

                logger.info(f"\nСледующая проверка через {self.check_interval} секунд...")

                await asyncio.sleep(self.check_interval)

        except KeyboardInterrupt:
            logger.info("\nПолучен сигнал остановки (Ctrl+C)")
        except Exception as e:
            logger.error(f"\nКритическая ошибка: {e}", exc_info=True)
        finally:
            self.running = False
            logger.info("\n" + "=" * 70)
            logger.info("MINIO CLEANUP SERVICE STOPPED")
            logger.info("=" * 70)

    def stop(self):
        """Остановить сервис"""
        self.running = False


async def main():
    service = MinIOCleanupService()
    await service.run()


if __name__ == "__main__":
    print("\n" + "=" * 70)
    print("MinIO CLEANUP SERVICE")
    print("=" * 70)
    print(f"\nRetention: {RETENTION_DAYS} days")
    print(f"Check interval: {CHECK_INTERVAL}s")
    print(f"Disk threshold: {DISK_THRESHOLD_PERCENT}%")
    print("=" * 70 + "\n")

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nСервис остановлен пользователем")
        sys.exit(0)
