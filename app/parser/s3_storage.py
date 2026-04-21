"""
Клиент S3 Storage для интеграции с MinIO
Обрабатывает загрузку файлов в MinIO с дедупликацией и метаданными
"""
import aioboto3
import asyncio
from pathlib import Path
from hashlib import sha256
from datetime import datetime
from typing import Dict, Any
import logging
import os
import time
import base64

logger = logging.getLogger(__name__)

class S3Storage:
    """Клиент хранилища S3-совместимый для MinIO"""

    def __init__(
        self,
        endpoint_url: str = None,
        access_key: str = None,
        secret_key: str = None,
        bucket: str = None
    ):
        self.endpoint_url = endpoint_url or os.getenv("MINIO_URL", "http://minio:9000")
        self.access_key = access_key or os.getenv("MINIO_ACCESS_KEY", "")
        self.secret_key = secret_key or os.getenv("MINIO_SECRET_KEY", "")
        if not self.access_key or not self.secret_key:
            logger.warning("MINIO_ACCESS_KEY or MINIO_SECRET_KEY not set! S3 operations will fail.")
        self.bucket = bucket or os.getenv("MINIO_BUCKET", "raw-files")

        self.session = aioboto3.Session()

    async def upload_file(self, file_path: Path, original_filename: str) -> Dict[str, Any]:
        """
        Загрузить файл в MinIO

        Args:
            file_path: Локальный путь к файлу
            original_filename: Оригинальное имя файла (для расширения)

        Returns:
            Dict с метаданными загрузки:
            {
                "s3_bucket": "raw-files",
                "s3_key": "2025/01/15/abc123...def.csv",
                "s3_etag": "\"abc123...\"",
                "file_hash": "abc123...",
                "file_size": 1024000
            }
        """
        try:
            # Вычислить хэш файла
            file_hash = await self._calculate_hash(file_path)
            file_size = file_path.stat().st_size

            # Генерировать ключ S3 с иерархией по датам
            s3_key = self._generate_key(original_filename, file_hash)

            logger.info(f"[S3] Загрузка {original_filename} ({file_size} байт) в {s3_key}")

            # Загрузить в S3
            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                # Проверить, существует ли файл (дедупликация)
                try:
                    head = await s3.head_object(Bucket=self.bucket, Key=s3_key)
                    logger.info(f"[S3] Файл уже существует: {s3_key}, пропуск загрузки")
                    return {
                        "s3_bucket": self.bucket,
                        "s3_key": s3_key,
                        "s3_etag": head.get('ETag'),
                        "file_hash": file_hash,
                        "file_size": file_size,
                        "already_exists": True
                    }
                except Exception:
                    # Файл не существует, продолжить загрузку
                    pass

                # Загрузить файл
                # Encode filename to base64 to support non-ASCII characters in S3 metadata
                filename_b64 = base64.b64encode(original_filename.encode('utf-8')).decode('ascii')

                with open(file_path, 'rb') as f:
                    response = await s3.upload_fileobj(
                        f,
                        self.bucket,
                        s3_key,
                        ExtraArgs={
                            'Metadata': {
                                'original_filename_b64': filename_b64,  # Base64 encoded for S3 metadata compatibility
                                'file_hash': file_hash,
                                'upload_date': datetime.utcnow().isoformat()
                            }
                        }
                    )

                # Получить ETag
                head = await s3.head_object(Bucket=self.bucket, Key=s3_key)
                etag = head.get('ETag', '')

                logger.info(f"[S3] Загрузка успешна: {s3_key}, ETag: {etag}")

                return {
                    "s3_bucket": self.bucket,
                    "s3_key": s3_key,
                    "s3_etag": etag,
                    "file_hash": file_hash,
                    "file_size": file_size,
                    "already_exists": False
                }

        except Exception as e:
            logger.error(f"[S3] Загрузка не удалась для {original_filename}: {e}", exc_info=True)
            raise

    async def download_file(
        self,
        key: str = None,
        local_path: str = None,
        bucket: str = None,
        s3_key: str = None
    ) -> Path:
        """
        Скачать файл из MinIO

        Args:
            key: Ключ объекта S3 (новый стиль)
            local_path: Куда сохранить файл
            bucket: Bucket name (опционально, по умолчанию self.bucket)
            s3_key: Ключ объекта S3 (старый стиль, для совместимости)

        Returns:
            Путь к скачанному файлу
        """
        # Support both old and new calling styles
        # Old style: download_file(s3_key, local_path)
        # New style: download_file(key=..., local_path=..., bucket=...)
        if s3_key is not None:
            # Old style
            key = s3_key

        if key is None:
            raise ValueError("Either 'key' or 's3_key' must be provided")

        if local_path is None:
            raise ValueError("local_path must be provided")

        # Use provided bucket or default
        target_bucket = bucket or self.bucket

        # Convert to Path if string
        if isinstance(local_path, str):
            local_path = Path(local_path)

        try:
            # 🔧 FIX: Проверяем, что директория существует
            local_path.parent.mkdir(parents=True, exist_ok=True)

            logger.info(f"[S3] Скачивание {key} из bucket={target_bucket} в {local_path}")

            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                # 🔧 FIX: Сначала проверяем, что файл существует в S3
                try:
                    await s3.head_object(Bucket=target_bucket, Key=key)
                except Exception as head_error:
                    logger.error(f"[S3] File does not exist in S3: bucket={target_bucket}, key={key}")
                    raise FileNotFoundError(f"File not found in S3: bucket={target_bucket}, key={key}") from head_error

                with open(local_path, 'wb') as f:
                    await s3.download_fileobj(target_bucket, key, f)

            # 🔧 FIX: Проверяем, что файл действительно скачан и не пустой
            if not local_path.exists():
                raise FileNotFoundError(f"Downloaded file does not exist: {local_path}")

            file_size = local_path.stat().st_size
            if file_size == 0:
                logger.warning(f"[S3] Downloaded file is empty: {local_path}")

            # 🔧 FIX: Обновляем время модификации файла на текущее
            # Это защищает файл от немедленного удаления cleanup функцией
            # которая проверяет st_mtime для определения возраста файла
            now = time.time()
            os.utime(local_path, (now, now))
            logger.debug(f"[S3] Updated file modification time to current time")

            logger.info(f"[S3] Скачивание успешно: {local_path} (size: {file_size} bytes)")
            return local_path

        except Exception as e:
            logger.error(f"[S3] Скачивание не удалось для {key}: {e}", exc_info=True)
            # 🔧 FIX: Удаляем частично скачанный файл
            if local_path.exists():
                try:
                    local_path.unlink()
                    logger.info(f"[S3] Удален частично скачанный файл: {local_path}")
                except Exception as cleanup_error:
                    logger.warning(f"[S3] Не удалось удалить частично скачанный файл: {cleanup_error}")
            raise

    async def file_exists(self, s3_key: str) -> bool:
        """Проверить, существует ли файл в MinIO"""
        try:
            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                await s3.head_object(Bucket=self.bucket, Key=s3_key)
                return True
        except Exception:
            return False

    async def get_file_metadata(self, s3_key: str) -> Dict[str, Any]:
        """
        Получить метаданные файла из MinIO

        Args:
            s3_key: Ключ объекта S3

        Returns:
            Dict с метаданными:
            {
                "content_length": 1024000,
                "content_type": "text/csv",
                "etag": "\"abc123...\"",
                "last_modified": datetime,
                "metadata": {...}
            }
        """
        try:
            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                response = await s3.head_object(Bucket=self.bucket, Key=s3_key)

                return {
                    "content_length": response.get('ContentLength', 0),
                    "content_type": response.get('ContentType', 'application/octet-stream'),
                    "etag": response.get('ETag', ''),
                    "last_modified": response.get('LastModified'),
                    "metadata": response.get('Metadata', {})
                }
        except Exception as e:
            logger.error(f"[S3] Не удалось получить метаданные для {s3_key}: {e}", exc_info=True)
            raise

    async def calculate_hash_from_s3(self, s3_key: str) -> str:
        """
        Вычислить SHA256 хэш файла напрямую из MinIO

        Args:
            s3_key: Ключ объекта S3

        Returns:
            SHA256 хэш файла
        """
        try:
            hash_sha256 = sha256()

            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                # Stream file from S3 and calculate hash
                response = await s3.get_object(Bucket=self.bucket, Key=s3_key)

                # aioboto3 returns StreamingBody, use read() without arguments
                stream = response['Body']
                while True:
                    chunk = await stream.read(65536)
                    if not chunk:
                        break
                    hash_sha256.update(chunk)

                return hash_sha256.hexdigest()

        except Exception as e:
            logger.error(f"[S3] Не удалось вычислить хэш для {s3_key}: {e}", exc_info=True)
            raise

    def _generate_key(self, filename: str, file_hash: str) -> str:
        """
        Генерировать ключ S3 с иерархией по датам
        Формат: YYYY/MM/DD/{hash}.{ext}
        """
        now = datetime.utcnow()
        date_path = now.strftime("%Y/%m/%d")
        ext = Path(filename).suffix or '.bin'
        return f"{date_path}/{file_hash}{ext}"

    async def _calculate_hash(self, file_path: Path) -> str:
        """Вычислить SHA256 хэш файла"""
        hash_sha256 = sha256()

        loop = asyncio.get_event_loop()

        def _hash_file():
            with open(file_path, 'rb') as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    hash_sha256.update(chunk)
            return hash_sha256.hexdigest()

        return await loop.run_in_executor(None, _hash_file)

    async def find_file_by_name(self, filename: str, bucket: str = None) -> Dict[str, Any]:
        """
        Найти файл в MinIO bucket по имени (рекурсивно во всех подпапках)

        Args:
            filename: Имя файла для поиска (например, "file.csv")
            bucket: Bucket name (опционально, по умолчанию self.bucket)

        Returns:
            Dict с информацией о файле:
            {
                "s3_bucket": "raw-files",
                "s3_key": "2025/01/15/abc123...def.csv",
                "file_size": 1024000,
                "last_modified": datetime,
                "found": True
            }

        Raises:
            FileNotFoundError: Если файл не найден
        """
        target_bucket = bucket or self.bucket

        try:
            logger.info(f"[S3] Поиск файла '{filename}' в bucket={target_bucket}")

            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                # Список всех объектов в bucket
                paginator = s3.get_paginator('list_objects_v2')

                async for page in paginator.paginate(Bucket=target_bucket):
                    if 'Contents' not in page:
                        continue

                    # Ищем файл по имени (проверяем последнюю часть пути)
                    for obj in page['Contents']:
                        s3_key = obj['Key']
                        # Получаем имя файла из ключа (последняя часть пути)
                        obj_filename = s3_key.split('/')[-1]

                        # Проверяем точное совпадение имени
                        if obj_filename == filename:
                            logger.info(f"[S3] Файл найден: {s3_key}")
                            return {
                                "s3_bucket": target_bucket,
                                "s3_key": s3_key,
                                "file_size": obj.get('Size', 0),
                                "last_modified": obj.get('LastModified'),
                                "found": True
                            }

                # Файл не найден
                logger.warning(f"[S3] Файл '{filename}' не найден в bucket={target_bucket}")
                raise FileNotFoundError(f"File '{filename}' not found in bucket '{target_bucket}'")

        except FileNotFoundError:
            raise
        except Exception as e:
            logger.error(f"[S3] Ошибка поиска файла '{filename}': {e}", exc_info=True)
            raise

    async def close(self):
        """Close S3 client sessions (placeholder for cleanup)"""
        pass
