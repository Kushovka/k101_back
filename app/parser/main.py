from fastapi import FastAPI, UploadFile, File, HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import List, Dict, Any, Optional
import os
import logging
import json
from datetime import datetime
from celery_app import celery_app
from celery.result import AsyncResult
from parser_service.universal_parser.universal_parser import UniversalParser
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="K101 Parser API",
    description="Сервис парсинга файлов с поддержкой Celery",
    version="1.0.0"
)

parser = UniversalParser()

# Failed files directory
FAILED_FILES_DIR = Path(__file__).parent / "failed_files"
FAILED_FILES_DIR.mkdir(exist_ok=True)

# ============================================
# 📋 Pydantic Models
# ============================================

class ImportFromMinIORequest(BaseModel):
    """Запрос на импорт файла из MinIO"""
    s3_key: str = Field(..., description="Путь к файлу в MinIO (например: '2025/01/15/file.csv')")
    original_filename: Optional[str] = Field(None, description="Оригинальное имя файла (если не указано, берется из s3_key)")
    user_id: Optional[int] = Field(None, description="ID пользователя, загрузившего файл")

    class Config:
        json_schema_extra = {
            "example": {
                "s3_key": "2025/01/15/myfile.csv",
                "original_filename": "myfile.csv",
                "user_id": 1
            }
        }

# ============================================
# 📦 FastAPI endpoints
# ============================================


@app.post("/parse")
async def upload_and_parse(file: UploadFile = File(...)):
    """
    Загружает файл, сохраняет на диск и ставит задачу Celery.
    Возвращает task_id для отслеживания статуса.
    """
    tmp_path = None
    try:
        if not file.filename:
            raise HTTPException(status_code=400, detail="Filename is required")

        # Type narrowing: filename is guaranteed to be str after the check
        filename: str = file.filename

        # Сохраняем файл на диск
        with NamedTemporaryFile(delete=False, suffix=Path(filename).suffix) as tmp:
            tmp.write(await file.read())
            tmp_path = tmp.name

        # Отправляем задачу в Celery (worker удалит файл после обработки)
        task = celery_app.send_task("parse_file_task", kwargs={"file_path": tmp_path})
        logger.info(f"[TASK] Task {task.id} queued for {filename}")

        return {
            "status": "queued",
            "filename": filename,
            "task_id": task.id
        }

    except HTTPException:
        # Cleanup temp file on validation error
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
            logger.debug(f"[CLEANUP] Cleaned up temp file after validation error: {tmp_path}")
        raise
    except Exception as e:
        # Cleanup temp file on any other error
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
            logger.error(f"[CLEANUP] Cleaned up temp file after error: {tmp_path}")
        logger.exception(f"[ERROR] Upload error: {e}")
        raise HTTPException(status_code=500, detail="Failed to process file upload. Please try again or contact support.")


@app.post("/files/import-from-minio")
async def import_file_from_minio(request: ImportFromMinIORequest):
    """
    Импортировать файл, который уже загружен в MinIO, и запустить парсинг.

    Этот endpoint полезен для файлов, загруженных напрямую в MinIO
    (минуя обычный upload flow). Он:
    1. Проверяет существование файла в MinIO
    2. Проверяет дубликаты по s3_key и file_hash
    3. Создает запись в raw_files таблице (если не дубликат)
    4. Запускает задачу парсинга через Celery (если не дубликат)

    Returns:
        {
            "status": "success" | "duplicate",
            "raw_file_id": "uuid-файла",
            "task_id": "celery-task-id" (null если дубликат),
            "s3_key": "путь-в-minio",
            "message": "..."
        }
    """
    from import_handler import import_file_from_minio_internal

    try:
        logger.info(f"[IMPORT] Запрос импорта: s3_key={request.s3_key}, filename={request.original_filename}")

        # Используем import_handler который проверяет дубликаты
        result = await import_file_from_minio_internal(
            s3_key=request.s3_key,
            original_filename=request.original_filename,
            user_id=request.user_id
        )

        # Преобразуем результат для совместимости
        if result.get("status") == "error":
            raise HTTPException(
                status_code=400,
                detail=result.get("message", "Import failed")
            )

        # Для дубликатов возвращаем информацию без создания новой задачи
        if result.get("status") == "duplicate":
            logger.info(f"[IMPORT] Дубликат обнаружен: {result.get('raw_file_id')}")
            return {
                "status": "duplicate",
                "raw_file_id": result.get("raw_file_id"),
                "task_id": None,
                "s3_key": request.s3_key,
                "message": result.get("message"),
                "existing_status": result.get("existing_status")
            }

        # Успешный импорт нового файла
        return {
            "status": "success",
            "raw_file_id": result.get("raw_file_id"),
            "task_id": result.get("task_id"),
            "filename": request.original_filename or Path(request.s3_key).name,
            "s3_key": request.s3_key,
            "file_size": result.get("file_size"),
            "file_hash": result.get("file_hash"),
            "message": result.get("message", "Файл успешно импортирован и поставлен в очередь на парсинг")
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[IMPORT] ❌ Ошибка импорта файла: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Не удалось импортировать файл из MinIO: {str(e)}"
        )


class RevokeRequest(BaseModel):
    """Optional body for revoke endpoint"""
    terminate: bool = False


@app.post("/tasks/{task_id}/revoke")
async def revoke_task(task_id: str, body: Optional[RevokeRequest] = None):
    """
    Revoke (cancel) a Celery task by ID.

    Args:
        task_id: Celery task ID to revoke
        body: Optional JSON body with terminate flag

    Returns:
        {"status": "revoked", "task_id": "..."}
    """
    try:
        terminate = body.terminate if body else False
        celery_app.control.revoke(task_id, terminate=terminate)
        logger.info(f"[REVOKE] Task {task_id} revoked (terminate={terminate})")
        return {"status": "revoked", "task_id": task_id}
    except Exception as e:
        logger.error(f"[REVOKE] Error revoking task {task_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to revoke task: {str(e)}")


@app.get("/tasks/{task_id}")
async def get_task_status(task_id: str):
    """
    Получить статус задачи Celery по ID.

    Возможные статусы:
    - PENDING: задача ожидает выполнения
    - STARTED: задача начала выполняться
    - SUCCESS: задача успешно завершена
    - FAILURE: задача завершилась с ошибкой
    - RETRY: задача повторяется после ошибки
    """
    try:
        task_result = AsyncResult(task_id, app=celery_app)

        response = {
            "task_id": task_id,
            "status": task_result.status,
            "result": None,
            "error": None,
            "progress": None
        }

        if task_result.successful():
            response["result"] = task_result.result
        elif task_result.failed():
            response["error"] = str(task_result.info)
        elif task_result.status == "PROGRESS":
            response["progress"] = task_result.info

        return response

    except Exception as e:
        logger.error(f"[ERROR] Error fetching task status: {e}")
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")


# ============================================
# 📁 Failed Files Management
# ============================================

@app.get("/failed-files", response_model=List[Dict[str, Any]])
async def list_failed_files():
    """
    Получить список всех проблемных файлов.

    Возвращает информацию о файлах, которые не удалось обработать,
    включая причину ошибки и метаданные.
    """
    try:
        failed_files = []

        for file_path in FAILED_FILES_DIR.glob("*"):
            # Skip metadata files and README
            if file_path.suffix in [".json", ".md"] or file_path.name == ".gitkeep":
                continue

            metadata_path = FAILED_FILES_DIR / f"{file_path.name}.meta.json"
            metadata = {}

            if metadata_path.exists():
                with open(metadata_path, 'r', encoding='utf-8') as f:
                    metadata = json.load(f)

            file_info = {
                "filename": file_path.name,
                "size_bytes": file_path.stat().st_size,
                "size_mb": round(file_path.stat().st_size / (1024 * 1024), 2),
                "error": metadata.get("error", "Unknown error"),
                "error_type": metadata.get("error_type", "Unknown"),
                "timestamp": metadata.get("timestamp", "Unknown"),
                "task_id": metadata.get("task_id"),
                "records_processed_before_error": metadata.get("records_processed_before_error", 0)
            }
            failed_files.append(file_info)

        # Sort by timestamp descending (newest first)
        failed_files.sort(key=lambda x: x.get("timestamp", ""), reverse=True)

        logger.info(f"[INFO] Found {len(failed_files)} failed files")
        return failed_files

    except Exception as e:
        logger.exception(f"[ERROR] Error listing failed files: {e}")
        raise HTTPException(status_code=500, detail="Failed to list failed files. Please try again or contact support.")


@app.post("/failed-files/{filename}/retry")
async def retry_failed_file(filename: str):
    """
    Повторно обработать проблемный файл.

    Файл из failed_files/ будет повторно отправлен на обработку через Celery.
    """
    try:
        file_path = FAILED_FILES_DIR / filename

        if not file_path.exists():
            raise HTTPException(status_code=404, detail=f"Failed file '{filename}' not found")

        # Create temp copy for processing
        temp_file = Path(f"/tmp/{filename}")
        import shutil
        shutil.copy(str(file_path), str(temp_file))

        # Queue new task
        task = celery_app.send_task("parse_file_task", kwargs={"file_path": str(temp_file)})
        logger.info(f"[RETRY] Retry task {task.id} queued for {filename}")

        # Don't delete the failed file yet - let the task succeed first
        # User can manually delete it after successful retry

        return {
            "status": "queued",
            "filename": filename,
            "task_id": task.id,
            "message": "File queued for retry. If successful, you can delete the failed file manually."
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[ERROR] Error retrying file {filename}: {e}")
        raise HTTPException(status_code=500, detail="Failed to retry file. Please try again or contact support.")


@app.delete("/failed-files/{filename}")
async def delete_failed_file(filename: str):
    """
    Удалить проблемный файл из хранилища.

    Удаляет как сам файл, так и связанные с ним метаданные.
    """
    try:
        file_path = FAILED_FILES_DIR / filename
        metadata_path = FAILED_FILES_DIR / f"{filename}.meta.json"

        if not file_path.exists():
            raise HTTPException(status_code=404, detail=f"Failed file '{filename}' not found")

        # Delete file and metadata
        file_path.unlink()
        if metadata_path.exists():
            metadata_path.unlink()

        logger.info(f"[DELETE] Deleted failed file: {filename}")

        return {
            "status": "deleted",
            "filename": filename,
            "message": "File and metadata deleted successfully"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[ERROR] Error deleting file {filename}: {e}")
        raise HTTPException(status_code=500, detail="Failed to delete file. Please try again or contact support.")


# ============================================
# 🔍 Parse All Rows API
# ============================================

class ParseAllRowsRequest(BaseModel):
    """Запрос на парсинг конкретного файла со всеми строками"""
    filename: str = Field(..., description="Имя файла в MinIO bucket 'raw-files' (ищется рекурсивно)")
    user_id: Optional[int] = Field(None, description="ID пользователя")

    class Config:
        json_schema_extra = {
            "example": {
                "filename": "problematic_file.csv",
                "user_id": 1
            }
        }


@app.post("/files/{raw_file_id}/resume")
async def resume_file_parsing(raw_file_id: str):
    """
    Resume paused file parsing by creating a new Celery task.

    This endpoint is used by the parsing queue service to resume paused files.
    It creates a new Celery task for the file and returns the task_id.

    Args:
        raw_file_id: UUID of the file in raw_files table

    Returns:
        {
            "status": "queued",
            "task_id": "celery-task-id",
            "raw_file_id": "uuid",
            "message": "Parsing task resumed successfully"
        }
    """
    from db_client import PostgresClient
    from uuid import UUID as PyUUID

    postgres = PostgresClient()

    try:
        # Check if file exists in raw_files
        await postgres.connect()

        # Convert string to UUID for asyncpg (asyncpg requires UUID type, not str)
        try:
            file_uuid = PyUUID(raw_file_id)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid UUID format: '{raw_file_id}'"
            )

        raw_file = await postgres.pool.fetchrow("""
            SELECT id, file_name, s3_key, s3_bucket, file_available
            FROM raw_files
            WHERE id = $1
        """, file_uuid)

        if not raw_file:
            raise HTTPException(
                status_code=404,
                detail=f"File with ID '{raw_file_id}' not found in raw_files"
            )

        if not raw_file['file_available']:
            raise HTTPException(
                status_code=400,
                detail=f"File is not available in storage (file_available=false)"
            )

        # Create new Celery task
        logger.info(f"[RESUME] Creating new parsing task for file {raw_file_id} ({raw_file['file_name']})")

        task = celery_app.send_task(
            "parse_file_task",
            kwargs={
                "raw_file_id": str(raw_file_id),
                "filename": raw_file['file_name']
            }
        )

        logger.info(f"[RESUME] ✅ New task created: task_id={task.id}")

        return {
            "status": "queued",
            "task_id": task.id,
            "raw_file_id": str(raw_file_id),
            "filename": raw_file['file_name'],
            "message": "Parsing task resumed successfully"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[RESUME] ❌ Error resuming parsing for file {raw_file_id}: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to resume parsing: {str(e)}"
        )
    finally:
        await postgres.close()


@app.post("/files/bulk-resume")
async def bulk_resume_file_parsing(payload: dict):
    """
    Resume multiple paused files in one request.

    Body: {"file_ids": ["uuid1", "uuid2", ...]}

    Returns:
        {
            "resumed": [{"raw_file_id": "...", "task_id": "..."}],
            "failed": ["uuid3", ...]
        }
    """
    from db_client import PostgresClient
    from uuid import UUID as PyUUID

    file_ids_raw: list = payload.get("file_ids", [])
    if not file_ids_raw:
        return {"resumed": [], "failed": []}

    postgres = PostgresClient()
    try:
        await postgres.connect()

        # Одним запросом получаем все файлы
        try:
            uuids = [PyUUID(fid) for fid in file_ids_raw]
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"Invalid UUID: {e}")

        rows = await postgres.pool.fetch("""
            SELECT id, file_name
            FROM raw_files
            WHERE id = ANY($1::uuid[])
              AND file_available = TRUE
        """, uuids)

        found = {str(row["id"]): row["file_name"] for row in rows}
        not_found = [fid for fid in file_ids_raw if fid not in found]

        resumed = []
        failed = list(not_found)

        for file_id, file_name in found.items():
            try:
                task = celery_app.send_task(
                    "parse_file_task",
                    kwargs={"raw_file_id": file_id, "filename": file_name}
                )
                resumed.append({"raw_file_id": file_id, "task_id": task.id})
            except Exception as e:
                logger.error(f"[BULK_RESUME] Failed to send task for {file_id}: {e}")
                failed.append(file_id)

        logger.info(f"[BULK_RESUME] ✅ Resumed {len(resumed)}, failed {len(failed)} out of {len(file_ids_raw)}")
        return {"resumed": resumed, "failed": failed}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[BULK_RESUME] ❌ Error: {e}")
        raise HTTPException(status_code=500, detail=f"Bulk resume failed: {str(e)}")
    finally:
        await postgres.close()


@app.post("/files/{raw_file_id}/reprocess")
async def reprocess_file_restart(raw_file_id: str):
    """
    Reprocess a file from scratch: delete old parsed data and create a new Celery task.

    This endpoint is called by the web API's /files/{file_id}/restart endpoint.
    It cleans up existing parsed_files records for this file in OpenSearch,
    then creates a new Celery parsing task.

    Args:
        raw_file_id: UUID of the file in raw_files table

    Returns:
        {
            "status": "queued",
            "task_id": "celery-task-id",
            "raw_file_id": "uuid",
            "message": "File reprocessing started"
        }
    """
    from db_client import PostgresClient
    from uuid import UUID as PyUUID

    postgres = PostgresClient()

    try:
        await postgres.connect()

        # Validate UUID format
        try:
            file_uuid = PyUUID(raw_file_id)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid UUID format: '{raw_file_id}'"
            )

        # Check if file exists in raw_files
        raw_file = await postgres.pool.fetchrow("""
            SELECT id, file_name, s3_key, s3_bucket, file_available
            FROM raw_files
            WHERE id = $1
        """, file_uuid)

        if not raw_file:
            raise HTTPException(
                status_code=404,
                detail=f"File with ID '{raw_file_id}' not found in raw_files"
            )

        if not raw_file['file_available']:
            raise HTTPException(
                status_code=400,
                detail=f"File is not available in storage (file_available=false)"
            )

        # Delete existing parsed_files records for this file from OpenSearch
        try:
            from opensearch_client_factory import create_opensearch_client
            os_client = create_opensearch_client(timeout=60)
            try:
                delete_result = await os_client.delete_by_query(
                    index="parsed_files",
                    body={
                        "query": {
                            "term": {
                                "raw_file_id": str(raw_file_id)
                            }
                        }
                    },
                    conflicts="proceed"
                )
                deleted_count = delete_result.get("deleted", 0)
                logger.info(f"[REPROCESS] Deleted {deleted_count} old records from parsed_files for file {raw_file_id}")
            finally:
                await os_client.close()
        except Exception as e:
            logger.warning(f"[REPROCESS] Failed to delete old parsed_files records (non-fatal): {e}")

        # Pre-generate task_id so the parsing_queue entry can be created BEFORE
        # the task is sent to the broker. This avoids the race condition where
        # a worker picks up the task and finishes before the INSERT into parsing_queue,
        # which would cause the queue entry to appear immediately as 'completed'.
        import uuid as _uuid
        task_id = str(_uuid.uuid4())

        # Insert queue entry and update raw_files in a single transaction BEFORE
        # sending the task to Celery. The worker will find the entry ready.
        logger.info(f"[REPROCESS] Creating parsing_queue entry for file {raw_file_id}, task_id={task_id}")
        async with postgres.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("""
                    UPDATE raw_files
                    SET processing_status = 'reprocessing',
                        error_message = NULL,
                        updated_at = NOW()
                    WHERE id = $1
                """, file_uuid)

                await conn.execute("""
                    DELETE FROM parsing_queue WHERE raw_file_id = $1
                """, file_uuid)

                await conn.execute("""
                    INSERT INTO parsing_queue (raw_file_id, celery_task_id, status, priority, queued_at)
                    VALUES ($1, $2, 'queued', 100, NOW())
                """, file_uuid, task_id)

        # Send task to Celery only after DB is committed — queue entry already exists
        logger.info(f"[REPROCESS] Sending task to Celery: task_id={task_id}, file={raw_file['file_name']}")
        task = celery_app.send_task(
            "parse_file_task",
            kwargs={
                "raw_file_id": str(raw_file_id),
                "filename": raw_file['file_name']
            },
            task_id=task_id,
        )
        logger.info(f"[REPROCESS] Task queued: task_id={task.id}")

        return {
            "status": "queued",
            "task_id": task.id,
            "raw_file_id": str(raw_file_id),
            "filename": raw_file['file_name'],
            "message": "File reprocessing started"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[REPROCESS] Error reprocessing file {raw_file_id}: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to reprocess file: {str(e)}"
        )
    finally:
        await postgres.close()


@app.post("/files/parse-all-rows")
async def parse_file_all_rows(request: ParseAllRowsRequest):
    """
    🚀 Парсить КОНКРЕТНЫЙ файл со ВСЕМИ строками (parse_all_rows=True)

    Этот endpoint находит файл по имени в MinIO bucket 'raw-files' (рекурсивно)
    и запускает парсинг в режиме PARSE_ALL_ROWS=True, что означает:

    ✅ Создаются записи для ВСЕХ строк (даже без email/phone/snils/ipn)
    ✅ Для строк с только ФИО создается ID по ФИО
    ✅ Для строк без идентификаторов создается ID от хеша всех полей

    Это полезно для:
    - Анализа проблемных файлов
    - Получения полной статистики по файлу
    - Отладки парсера

    Workflow:
    1. Ищет файл в MinIO bucket 'raw-files' по имени (рекурсивно в подпапках)
    2. Создает/обновляет запись в raw_files
    3. Запускает Celery задачу с флагом parse_all_rows=True

    Returns:
        {
            "status": "queued",
            "raw_file_id": "uuid",
            "task_id": "celery-task-id",
            "filename": "file.csv",
            "s3_key": "2025/01/15/hash.csv",
            "file_size": 1024000,
            "parse_all_rows": true,
            "message": "Файл найден и поставлен в очередь на парсинг (режим PARSE_ALL_ROWS)"
        }
    """
    from s3_storage import S3Storage
    from db_client import PostgresClient
    from uuid import uuid4

    s3_storage = S3Storage()
    postgres = PostgresClient()

    try:
        # 1. Найти файл в MinIO по имени
        logger.info(f"[PARSE_ALL] Поиск файла '{request.filename}' в MinIO bucket 'raw-files'...")

        try:
            file_info = await s3_storage.find_file_by_name(request.filename, bucket="raw-files")
        except FileNotFoundError:
            raise HTTPException(
                status_code=404,
                detail=f"Файл '{request.filename}' не найден в MinIO bucket 'raw-files'. Проверьте имя файла."
            )

        s3_key = file_info['s3_key']
        file_size = file_info['file_size']
        logger.info(f"[PARSE_ALL] ✅ Файл найден: s3_key={s3_key}, size={file_size} bytes")

        # 2. Получить дополнительные метаданные
        metadata = await s3_storage.get_file_metadata(s3_key)
        etag = metadata['etag']

        # 3. Вычислить SHA256 хэш (ВСЕГДА требуется, так как file_hash NOT NULL в БД)
        logger.info(f"[PARSE_ALL] Вычисление SHA256 хэша...")
        file_hash = await s3_storage.calculate_hash_from_s3(s3_key)
        logger.info(f"[PARSE_ALL] Hash: {file_hash}")

        # 4. Определить тип файла
        file_ext = Path(request.filename).suffix[1:] if Path(request.filename).suffix else 'unknown'

        # 5. Создать запись в raw_files
        logger.info(f"[PARSE_ALL] Создание записи в raw_files...")
        raw_file_id = await postgres.insert_raw_file(
            file_name=request.filename,
            file_hash=file_hash,
            file_size=file_size,
            file_type=file_ext,
            s3_bucket="raw-files",
            s3_key=s3_key,
            s3_etag=etag,
            uploaded_by_user_id=request.user_id,
            processing_status='uploaded'
        )
        logger.info(f"[PARSE_ALL] raw_file_id={raw_file_id}")

        # 6. Запустить Celery задачу с parse_all_rows=True
        logger.info(f"[PARSE_ALL] 🚀 Запуск парсинга с PARSE_ALL_ROWS=True...")
        task = celery_app.send_task(
            "parse_file_task",
            kwargs={
                "raw_file_id": str(raw_file_id),
                "filename": request.filename,
                "parse_all_rows": True  # 🔥 КЛЮЧЕВОЙ ПАРАМЕТР
            }
        )
        logger.info(f"[PARSE_ALL] ✅ Задача поставлена в очередь: task_id={task.id}")

        return {
            "status": "queued",
            "raw_file_id": str(raw_file_id),
            "task_id": task.id,
            "filename": request.filename,
            "s3_key": s3_key,
            "file_size": file_size,
            "file_hash": file_hash,
            "parse_all_rows": True,
            "message": "Файл найден и поставлен в очередь на парсинг (режим PARSE_ALL_ROWS)"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[PARSE_ALL] ❌ Ошибка парсинга файла: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Не удалось запустить парсинг файла: {str(e)}"
        )


# ============================================
# 🔄 Reprocessing API (Phase 3)
# ============================================

@app.get("/reprocess/files")
async def get_reprocessable_files(
    status: str = None,
    limit: int = 100,
    offset: int = 0
):
    """
    Получить список файлов доступных для reprocessing

    Query параметры:
    - status: Фильтр по статусу (extracted, failed, uploaded, и т.д.)
    - limit: Максимальное количество результатов (default: 100)
    - offset: Offset для пагинации (default: 0)
    """
    from reprocess_service import ReprocessingService

    service = ReprocessingService()
    try:
        files = await service.get_reprocessable_files(
            status_filter=status,
            limit=limit,
            offset=offset
        )

        return {
            "total": len(files),
            "files": files,
            "pagination": {
                "limit": limit,
                "offset": offset
            }
        }
    except Exception as e:
        logger.error(f"[REPROCESS] Error getting files: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await service.close()


@app.post("/reprocess/batch")
async def reprocess_batch(
    file_ids: List[str],
    reparse: bool = True,
    re_extract_entities: bool = True,
    dry_run: bool = False,
    max_concurrent: int = 3
):
    """
    Reprocess множества файлов параллельно

    Body (JSON):
    - file_ids: Список UUIDs файлов для reprocessing

    Query параметры:
    - reparse: Re-parse файлы (default: true)
    - re_extract_entities: Re-extract entities (default: true)
    - dry_run: Тестовый режим (default: false)
    - max_concurrent: Максимум параллельных задач (default: 3, max: 10)
    """
    from reprocess_service import ReprocessingService

    # Validate
    if not file_ids:
        raise HTTPException(status_code=400, detail="file_ids list cannot be empty")

    if max_concurrent > 10:
        raise HTTPException(status_code=400, detail="max_concurrent cannot exceed 10")

    service = ReprocessingService()
    try:
        logger.info(f"[REPROCESS_BATCH] Starting batch reprocess: {len(file_ids)} files")

        results = await service.reprocess_batch(
            raw_file_ids=file_ids,
            reparse=reparse,
            re_extract_entities=re_extract_entities,
            dry_run=dry_run,
            max_concurrent=max_concurrent
        )

        # Calculate summary
        success_count = sum(1 for r in results if r.get('status') == 'success')
        failed_count = len(results) - success_count

        return {
            "status": "completed",
            "summary": {
                "total": len(results),
                "success": success_count,
                "failed": failed_count
            },
            "results": results
        }
    except Exception as e:
        logger.error(f"[REPROCESS_BATCH] Error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await service.close()


@app.post("/reprocess/{raw_file_id}")
async def reprocess_file(
    raw_file_id: str,
    reparse: bool = True,
    re_extract_entities: bool = True,
    dry_run: bool = False
):
    """
    Reprocess конкретного файла из MinIO

    Path параметры:
    - raw_file_id: UUID файла в таблице raw_files

    Query параметры:
    - reparse: Re-parse файл в parsed_files index (default: true)
    - re_extract_entities: Re-extract entities в entities index (default: true)
    - dry_run: Тестовый режим - не обновлять данные (default: false)
    """
    from reprocess_service import ReprocessingService

    service = ReprocessingService()
    try:
        logger.info(f"[REPROCESS] Starting reprocess for file {raw_file_id}")

        result = await service.reprocess_file(
            raw_file_id=raw_file_id,
            reparse=reparse,
            re_extract_entities=re_extract_entities,
            dry_run=dry_run
        )

        return {
            "status": "success",
            "result": result
        }
    except ValueError as e:
        logger.error(f"[REPROCESS] Invalid file ID: {e}")
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[REPROCESS] Error reprocessing file: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await service.close()


# ============================================
# Health Check Endpoint
# ============================================

@app.get("/entities/merged")
async def get_merged_entities(
    limit: int = 100,
    offset: int = 0
):
    """
    Получить список entities, смерженных из множества источников (для отчетности).

    Возвращает entities, которые были объединены из 2+ файлов.
    Это нужно для демонстрации работы системы мерджинга.

    Параметры:
    - limit: Максимальное количество merged entities (default: 100, max: 1000)
    - offset: Смещение для пагинации (default: 0)

    Пример результата:
    {
      "total": 500,
      "count": 100,
      "merged_entities": [
        {
          "entity_id": "sha1_hash_here",
          "source_count": 3,
          "first_seen": "2025-01-01T10:00:00",
          "last_merged": "2025-01-05T15:00:00",
          "sources": [
            {
              "file_name": "employees.xlsx",
              "row_number": 15,
              "extracted_fields": {"first_name": "Дима", "phone": "+79001234567"},
              "tracked_at": "2025-01-01T10:00:00"
            },
            {
              "file_name": "cars.csv",
              "row_number": 42,
              "extracted_fields": {"first_name": "Дима", "additional_data": {"машина": "BMW X5"}},
              "tracked_at": "2025-01-05T15:00:00"
            }
          ]
        }
      ]
    }
    """
    from source_tracking import SourceTracker

    if limit > 1000:
        raise HTTPException(status_code=400, detail="limit не может быть больше 1000")

    tracker = SourceTracker()
    try:
        await tracker.connect()

        # Get merged entities
        result = await tracker.get_merged_entities(limit, offset)

        logger.info(f"[MERGED_ENTITIES] Returning {result['count']} merged entities (total: {result['total']})")

        return result
    finally:
        await tracker.close()


@app.get("/entities/{entity_id}/sources")
async def get_entity_sources(entity_id: str):
    """
    Получить все источники entity из PostgreSQL source_tracking.

    Возвращает список файлов с метаданными:
    - Имя файла
    - Дата загрузки
    - Размер файла
    - Номер строки где была найдена сущность
    - S3 информация для скачивания
    """
    from source_tracking import SourceTracker

    tracker = SourceTracker()
    try:
        # Connect to database
        await tracker.connect()

        # Get sources
        sources = await tracker.get_entity_sources(entity_id)

        if not sources:
            raise HTTPException(
                status_code=404,
                detail=f"Источники для entity {entity_id} не найдены. Возможно, entity extraction еще не завершена."
            )

        return {
            "entity_id": entity_id,
            "total_sources": len(sources),
            "sources": sources
        }
    finally:
        await tracker.close()


@app.get("/values/search")
async def search_value(
    value: str,
    value_type: Optional[str] = None,
    show_details: bool = False
):
    """
    Поиск значения во всех документах.

    Показывает сколько раз значение встречается в документах
    БЕЗ раскрытия названий файлов (для безопасности).

    Args:
        value: Значение для поиска (например: "+79991234567", "ivan@mail.ru")
        value_type: Тип значения ('phone', 'email', 'name', 'inn', 'license_plate')
        show_details: Показать детали (только с правами доступа)

    Returns:
        Статистика по вхождениям значения
    """
    from value_tracker import ValueTracker

    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
    tracker = ValueTracker(db_url)

    try:
        occurrences = tracker.find_value(value, value_type)

        if not occurrences:
            return {
                "value": value,
                "value_type": value_type,
                "found": False,
                "total_documents": 0,
                "total_occurrences": 0,
                "entity_types": []
            }

        # Группируем по документам
        documents = {}
        entity_types_set = set()

        for occ in occurrences:
            file_id = occ['file_id']
            if file_id not in documents:
                documents[file_id] = {
                    "document_id": file_id,
                    "occurrences_count": 0,
                    "entity_types": set(),
                    "contexts": []
                }

            documents[file_id]["occurrences_count"] += 1
            if occ['entity_type']:
                documents[file_id]["entity_types"].add(occ['entity_type'])
                entity_types_set.add(occ['entity_type'])

            # Добавляем контекст (без чувствительных данных)
            if occ.get('context'):
                # Показываем только типы полей, без значений
                context_fields = list(occ['context'].keys())
                documents[file_id]["contexts"].append({
                    "row": occ.get('row_number'),
                    "fields_available": context_fields
                })

        # Преобразуем set в list для JSON
        for doc in documents.values():
            doc["entity_types"] = list(doc["entity_types"])

        return {
            "value": value,
            "value_type": value_type or "auto-detected",
            "found": True,
            "total_documents": len(documents),
            "total_occurrences": len(occurrences),
            "entity_types": list(entity_types_set),
            "documents": list(documents.values()) if not show_details else None,
            "message": f"Значение найдено в {len(documents)} документах. Используйте /values/search/{{document_id}} для просмотра деталей.",
            "details_available": show_details
        }
    except Exception as e:
        logger.error(f"Error searching value: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/values/document/{document_id}")
async def get_document_details(document_id: str):
    """
    Просмотр деталей конкретного документа по его ID.

    Показывает все значения, найденные в этом документе.

    Args:
        document_id: UUID документа (raw_file_id)

    Returns:
        Детальная информация о документе и его содержимом
    """
    from value_tracker import ValueTracker

    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
    tracker = ValueTracker(db_url)

    try:
        # Получаем все значения из документа
        import psycopg2
        from psycopg2.extras import RealDictCursor

        conn = tracker._get_connection()

        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                # Информация о файле
                cur.execute("""
                    SELECT
                        id,
                        file_name,
                        file_type,
                        file_size,
                        processing_status,
                        total_rows,
                        valid_rows,
                        upload_date
                    FROM raw_files
                    WHERE id = %s
                """, (document_id,))

                file_info = cur.fetchone()

                if not file_info:
                    raise HTTPException(status_code=404, detail="Документ не найден")

                # Значения из документа (группируем по типам)
                cur.execute("""
                    SELECT
                        value_type,
                        value_normalized,
                        COUNT(*) as occurrences,
                        array_agg(DISTINCT entity_type) FILTER (WHERE entity_type IS NOT NULL) as entity_types,
                        MIN(row_number) as first_row,
                        MAX(row_number) as last_row
                    FROM value_occurrences
                    WHERE raw_file_id = %s
                    GROUP BY value_type, value_normalized
                    ORDER BY value_type, occurrences DESC
                """, (document_id,))

                values = cur.fetchall()

                # Группируем по типам
                values_by_type = {}
                for row in values:
                    vtype = row['value_type']
                    if vtype not in values_by_type:
                        values_by_type[vtype] = []

                    values_by_type[vtype].append({
                        "value": row['value_normalized'],
                        "occurrences": row['occurrences'],
                        "entity_types": row['entity_types'] or [],
                        "row_range": f"{row['first_row']}-{row['last_row']}" if row['first_row'] != row['last_row'] else str(row['first_row'])
                    })

                return {
                    "document_id": str(file_info['id']),
                    "file_name": file_info['file_name'],
                    "file_type": file_info['file_type'],
                    "file_size": file_info['file_size'],
                    "processing_status": file_info['processing_status'],
                    "total_rows": file_info['total_rows'],
                    "valid_rows": file_info['valid_rows'],
                    "upload_date": file_info['upload_date'].isoformat() if file_info['upload_date'] else None,
                    "extracted_values": values_by_type,
                    "total_unique_values": len(values)
                }

        finally:
            conn.close()

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting document details: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/values/suspicious")
async def get_suspicious_values(
    min_files: int = 2,
    value_type: Optional[str] = None
):
    """
    Получить "подозрительные" значения, которые встречаются в нескольких файлах.

    Полезно для поиска дубликатов и связанных записей.

    Args:
        min_files: Минимальное количество файлов (по умолчанию 2)
        value_type: Фильтр по типу значения (опционально)

    Returns:
        Список значений с статистикой вхождений
    """
    from value_tracker import ValueTracker

    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
    tracker = ValueTracker(db_url)

    try:
        stats = tracker.get_value_statistics(min_occurrences=min_files)

        # Фильтр по типу значения
        if value_type:
            stats = [s for s in stats if s['value_type'] == value_type]

        return {
            "total_suspicious_values": len(stats),
            "min_files_threshold": min_files,
            "value_type_filter": value_type,
            "values": stats
        }
    except Exception as e:
        logger.error(f"Error getting suspicious values: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/values/refresh-statistics")
async def refresh_value_statistics():
    """
    Вручную обновить материализованное представление value_statistics.

    Используйте этот эндпоинт после массовой загрузки файлов
    или когда нужно обновить статистику подозрительных значений.

    ⚠️ Внимание: может занять несколько минут для больших объёмов данных!

    Returns:
        Статистика обновления
    """
    from value_tracker import ValueTracker
    import time

    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
    tracker = ValueTracker(db_url)

    try:
        logger.info("[REFRESH] Starting value_statistics refresh...")
        start_time = time.time()

        # Получаем подключение и обновляем представление
        conn = tracker._get_connection()
        try:
            with conn.cursor() as cur:
                # Пробуем CONCURRENTLY (не блокирует чтение)
                try:
                    cur.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY value_statistics")
                    conn.commit()
                    concurrent = True
                except Exception as e:
                    logger.warning(f"CONCURRENTLY failed: {e}, trying regular refresh...")
                    # Fallback на обычный refresh
                    cur.execute("REFRESH MATERIALIZED VIEW value_statistics")
                    conn.commit()
                    concurrent = False

                # Получаем статистику после обновления
                cur.execute("SELECT COUNT(*) FROM value_statistics")
                total_values = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM value_statistics WHERE files_count >= 2")
                suspicious_values = cur.fetchone()[0]

        finally:
            tracker._put_connection(conn)

        elapsed = time.time() - start_time
        logger.info(f"[REFRESH] Completed in {elapsed:.2f}s")

        return {
            "status": "success",
            "concurrent": concurrent,
            "duration_seconds": round(elapsed, 2),
            "total_unique_values": total_values,
            "suspicious_values": suspicious_values,
            "message": f"Материализованное представление обновлено за {elapsed:.1f}s"
        }

    except Exception as e:
        logger.error(f"Error refreshing value_statistics: {e}")
        raise HTTPException(status_code=500, detail=f"Ошибка обновления: {str(e)}")


# ============================================
# File Classification Endpoints
# ============================================

@app.get("/files/{file_id}/classification")
async def get_file_classification(file_id: str):
    """
    Получить классификацию файла

    Returns:
        {
            "file_id": "uuid",
            "file_name": "data.csv",
            "file_group": "Личная информация",
            "ai_classified": true,
            "manually_verified": false,
            "classification_details": {...},
            "classification_status": "needs_review"
        }
    """
    from db_client import PostgresClient

    postgres = PostgresClient()

    try:
        await postgres.connect()
        row = await postgres.pool.fetchrow("""
            SELECT * FROM files_with_classification
            WHERE id = $1
        """, file_id)

        if not row:
            raise HTTPException(status_code=404, detail="File not found")

        return dict(row)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting file classification: {e}")
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
    finally:
        await postgres.close()


@app.put("/files/{file_id}/classification")
async def update_file_classification(
    file_id: str,
    file_group: str,
    manually_verified: bool = True
):
    """
    Обновить группу файла вручную

    При обновлении группы вручную автоматически устанавливается:
    - manually_verified = true
    - ai_classified остается без изменений

    Args:
        file_id: UUID файла
        file_group: Новая группа (например: "Личная информация")
        manually_verified: Отметить как проверенную (default: true)

    Returns:
        {"status": "success", "file_id": "...", "file_group": "..."}
    """
    from db_client import PostgresClient

    postgres = PostgresClient()

    try:
        await postgres.connect()

        # Обновить классификацию
        success = await postgres.update_file_classification(
            file_id=file_id,
            file_group=file_group,
            manually_verified=manually_verified
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to update classification")

        logger.info(f"[API] Обновлена группа файла {file_id}: {file_group}")

        return {"status": "success", "file_id": file_id, "file_group": file_group}

    except Exception as e:
        logger.error(f"Error updating file classification: {e}")
        raise HTTPException(status_code=500, detail=f"Update error: {str(e)}")
    finally:
        await postgres.close()


@app.put("/files/{file_id}/verify-classification")
async def verify_classification(file_id: str):
    """
    Подтвердить автоклассификацию (отметить как проверенную)

    Устанавливает manually_verified = true БЕЗ изменения группы

    Returns:
        {"status": "success", "file_id": "...", "manually_verified": true}
    """
    from db_client import PostgresClient

    postgres = PostgresClient()

    try:
        await postgres.connect()

        # Проверяем что файл существует и имеет ai_classified
        row = await postgres.pool.fetchrow("""
            SELECT id, ai_classified FROM raw_files
            WHERE id = $1
        """, file_id)

        if not row:
            raise HTTPException(status_code=404, detail="File not found")

        if not row['ai_classified']:
            raise HTTPException(
                status_code=400,
                detail="File was not auto-classified, nothing to verify"
            )

        # Обновить manually_verified
        success = await postgres.update_file_classification(
            file_id=file_id,
            manually_verified=True
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to verify classification")

        logger.info(f"[API] Классификация файла {file_id} подтверждена")

        return {"status": "success", "file_id": file_id, "manually_verified": True}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error verifying classification: {e}")
        raise HTTPException(status_code=500, detail=f"Verification error: {str(e)}")
    finally:
        await postgres.close()


@app.get("/files/groups")
async def get_file_groups():
    """
    Получить список всех групп файлов со статистикой

    Returns:
        [
            {
                "name": "Личная информация",
                "description": "ФИО, телефоны, адреса",
                "total_files": 42,
                "total_size_bytes": 1024000000,
                "ai_classified_count": 40,
                "manually_verified_count": 10,
                "needs_review_count": 30
            },
            ...
        ]
    """
    from db_client import PostgresClient
    from file_classifier import FileGroup

    postgres = PostgresClient()

    try:
        # Получить статистику из VIEW
        stats = await postgres.get_classification_stats()

        stats_by_group = {row['file_group']: row for row in stats}

        # Все доступные группы (включая пустые)
        groups = []
        for group in FileGroup:
            if group == FileGroup.CUSTOM:
                continue  # Пропускаем CUSTOM группу

            stat = stats_by_group.get(group.value, {})
            groups.append({
                "name": group.value,
                "description": FileGroup.get_description(group),
                "total_files": stat.get('total_files', 0),
                "total_size_bytes": stat.get('total_size_bytes', 0),
                "ai_classified_count": stat.get('ai_classified_count', 0),
                "manually_verified_count": stat.get('manually_verified_count', 0),
                "needs_review_count": stat.get('needs_review_count', 0)
            })

        return groups

    except Exception as e:
        logger.error(f"Error getting file groups: {e}")
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
    finally:
        await postgres.close()


@app.get("/files/by-group/{file_group}")
async def get_files_by_group(
    file_group: str,
    limit: int = 100,
    offset: int = 0
):
    """
    Получить файлы определенной группы

    Args:
        file_group: Название группы (например: "Личная информация")
        limit: Максимум файлов (default: 100)
        offset: Смещение (default: 0)

    Returns:
        List of files with classification info
    """
    from db_client import PostgresClient

    postgres = PostgresClient()

    try:
        files = await postgres.get_files_by_group(file_group, limit, offset)
        return files

    except Exception as e:
        logger.error(f"Error getting files by group: {e}")
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
    finally:
        await postgres.close()


@app.get("/files/needs-review")
async def get_files_needing_review(limit: int = 100, offset: int = 0):
    """
    Получить файлы с автоклассификацией, требующие проверки

    Returns:
        List of files where ai_classified=true AND manually_verified=false
    """
    from db_client import PostgresClient

    postgres = PostgresClient()

    try:
        files = await postgres.get_unverified_classifications(limit, offset)
        return files

    except Exception as e:
        logger.error(f"Error getting files needing review: {e}")
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
    finally:
        await postgres.close()


# ============================================
# 📦 Dataset Endpoints (Multi-File Linking)
# ============================================

class CreateDatasetRequest(BaseModel):
    """Request to create a new dataset"""
    dataset_name: str = Field(..., description="Name of the dataset")
    description: Optional[str] = Field(None, description="Dataset description")
    linking_column: Optional[str] = Field(None, description="Linking column name (auto-detected if not provided)")


class ConfirmLinkingRequest(BaseModel):
    """Request to confirm/change linking column"""
    linking_column_name: Optional[str] = Field(None, description="Linking column name to use")
    per_file_columns: Optional[Dict[str, str]] = Field(None, description="Per-file linking columns {raw_file_id: column_name}")


@app.post("/datasets")
async def create_dataset(request: CreateDatasetRequest):
    """
    Create a new dataset for multi-file linking.

    Returns:
        {"dataset_id": "uuid", "status": "pending"}
    """
    from db_client import PostgresClient
    from uuid import UUID as PyUUID

    postgres = PostgresClient()

    try:
        await postgres.connect()

        dataset_id = await postgres.create_dataset(
            dataset_name=request.dataset_name,
            description=request.description,
        )

        # If linking_column was provided upfront, store it
        if request.linking_column:
            await postgres.update_dataset_linking_column(
                dataset_id=dataset_id,
                linking_column_name=request.linking_column,
                confirmed=True,
            )

        logger.info(f"[DATASET] Created dataset {dataset_id}: {request.dataset_name}")

        return {
            "dataset_id": str(dataset_id),
            "dataset_name": request.dataset_name,
            "status": "pending",
        }

    except Exception as e:
        logger.exception(f"[DATASET] Error creating dataset: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create dataset: {str(e)}")
    finally:
        await postgres.close()


@app.post("/datasets/{dataset_id}/files")
async def add_file_to_dataset(
    dataset_id: str,
    file: UploadFile = File(...),
    upload_order: int = 0,
    file_role: str = "secondary",
):
    """
    Upload a file, register it in raw_files, add to dataset, and start parsing.

    Args:
        dataset_id: UUID of the dataset
        file: File to upload
        upload_order: Order in dataset (0-based)
        file_role: 'primary' or 'secondary'

    Returns:
        {"raw_file_id": "uuid", "task_id": "celery-task-id", ...}
    """
    from db_client import PostgresClient
    from s3_storage import S3Storage
    from uuid import UUID as PyUUID
    from tempfile import NamedTemporaryFile

    postgres = PostgresClient()
    s3_storage = S3Storage()
    tmp_path = None

    try:
        await postgres.connect()

        # Validate dataset exists
        try:
            ds_uuid = PyUUID(dataset_id)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid dataset UUID: {dataset_id}")

        dataset = await postgres.get_dataset(ds_uuid)
        if not dataset:
            raise HTTPException(status_code=404, detail=f"Dataset {dataset_id} not found")

        if not file.filename:
            raise HTTPException(status_code=400, detail="Filename is required")

        filename: str = file.filename

        # Save to temp file for S3 upload
        with NamedTemporaryFile(delete=False, suffix=Path(filename).suffix) as tmp:
            tmp.write(await file.read())
            tmp_path = tmp.name

        # Upload to S3 (returns dict with s3_key, file_hash, file_size, etc.)
        s3_result = await s3_storage.upload_file(
            file_path=Path(tmp_path),
            original_filename=filename,
        )

        file_ext = Path(filename).suffix[1:] if Path(filename).suffix else 'unknown'

        # Insert into raw_files
        raw_file_id = await postgres.insert_raw_file(
            file_name=filename,
            file_hash=s3_result["file_hash"],
            file_size=s3_result["file_size"],
            file_type=file_ext,
            s3_bucket=s3_result["s3_bucket"],
            s3_key=s3_result["s3_key"],
            s3_etag=s3_result.get("s3_etag"),
            processing_status='uploaded',
        )

        # Add file to dataset
        dataset_file_id = await postgres.add_file_to_dataset(
            dataset_id=ds_uuid,
            raw_file_id=raw_file_id,
            upload_order=upload_order,
            file_role=file_role,
        )

        # Start parsing via Celery with dataset_id
        task = celery_app.send_task(
            "parse_file_task",
            kwargs={
                "raw_file_id": str(raw_file_id),
                "filename": filename,
                "dataset_id": dataset_id,
            }
        )

        logger.info(f"[DATASET] Added file {filename} to dataset {dataset_id}, task_id={task.id}")

        return {
            "raw_file_id": str(raw_file_id),
            "dataset_file_id": str(dataset_file_id),
            "filename": filename,
            "file_size": s3_result["file_size"],
            "task_id": task.id,
            "status": "queued",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[DATASET] Error adding file to dataset: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to add file to dataset: {str(e)}")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
        await postgres.close()


class DatasetFileFromS3Request(BaseModel):
    """Request to add a file already in MinIO to a dataset"""
    s3_key: str = Field(..., description="S3 key of the file in MinIO")
    filename: str = Field(..., description="Original filename")
    user_id: Optional[int] = Field(None, description="ID of the user who uploaded")
    upload_order: int = Field(0, description="Order in dataset (0-based)")
    file_role: str = Field("secondary", description="'primary' or 'secondary'")


@app.post("/datasets/{dataset_id}/files-from-s3")
async def add_dataset_file_from_s3(dataset_id: str, request: DatasetFileFromS3Request):
    """
    Register a file already in MinIO as part of a dataset and start parsing.

    Unlike /datasets/{dataset_id}/files which requires a file upload,
    this endpoint accepts an s3_key for a file that has already been
    uploaded to MinIO (e.g. via server filesystem upload).

    Returns:
        {"raw_file_id": "uuid", "task_id": "celery-task-id", ...}
    """
    from db_client import PostgresClient
    from s3_storage import S3Storage
    from uuid import UUID as PyUUID

    postgres = PostgresClient()
    s3_storage = S3Storage()

    try:
        await postgres.connect()

        try:
            ds_uuid = PyUUID(dataset_id)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid dataset UUID: {dataset_id}")

        dataset = await postgres.get_dataset(ds_uuid)
        if not dataset:
            raise HTTPException(status_code=404, detail=f"Dataset {dataset_id} not found")

        # Verify file exists in MinIO
        if not await s3_storage.file_exists(request.s3_key):
            raise HTTPException(status_code=404, detail=f"File not found in MinIO: {request.s3_key}")

        # Get file metadata from MinIO (no re-upload needed)
        metadata = await s3_storage.get_file_metadata(request.s3_key)
        file_size = metadata["content_length"]
        s3_etag = metadata["etag"].strip('"')
        file_hash = await s3_storage.calculate_hash_from_s3(request.s3_key)

        file_ext = Path(request.filename).suffix[1:] if Path(request.filename).suffix else "unknown"

        # Insert into raw_files; ON CONFLICT (file_hash) DO UPDATE returns existing id
        raw_file_id = await postgres.insert_raw_file(
            file_name=request.filename,
            file_hash=file_hash,
            file_size=file_size,
            file_type=file_ext,
            s3_bucket=s3_storage.bucket,
            s3_key=request.s3_key,
            s3_etag=s3_etag,
            processing_status="uploaded",
        )

        # Associate file with dataset
        dataset_file_id = await postgres.add_file_to_dataset(
            dataset_id=ds_uuid,
            raw_file_id=raw_file_id,
            upload_order=request.upload_order,
            file_role=request.file_role,
        )

        # Start parsing via Celery with dataset_id so entities are linked
        task = celery_app.send_task(
            "parse_file_task",
            kwargs={
                "raw_file_id": str(raw_file_id),
                "filename": request.filename,
                "dataset_id": dataset_id,
            }
        )

        logger.info(
            f"[DATASET_S3] Added s3_key={request.s3_key} to dataset {dataset_id}, "
            f"raw_file_id={raw_file_id}, task_id={task.id}"
        )

        return {
            "raw_file_id": str(raw_file_id),
            "dataset_file_id": str(dataset_file_id),
            "filename": request.filename,
            "file_size": file_size,
            "task_id": task.id,
            "status": "queued",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[DATASET_S3] Error adding file from S3 to dataset: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to add file to dataset: {str(e)}")
    finally:
        await postgres.close()


@app.get("/datasets/{dataset_id}")
async def get_dataset_details(dataset_id: str):
    """
    Get dataset details including files and linking column info.
    """
    from db_client import PostgresClient
    from uuid import UUID as PyUUID

    postgres = PostgresClient()

    try:
        await postgres.connect()

        try:
            ds_uuid = PyUUID(dataset_id)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid UUID: {dataset_id}")

        dataset = await postgres.get_dataset(ds_uuid)
        if not dataset:
            raise HTTPException(status_code=404, detail=f"Dataset {dataset_id} not found")

        files = await postgres.get_dataset_files(ds_uuid)

        # Serialize
        result = {}
        for k, v in dataset.items():
            if hasattr(v, 'isoformat'):
                result[k] = v.isoformat()
            elif isinstance(v, PyUUID):
                result[k] = str(v)
            else:
                result[k] = v

        serialized_files = []
        for f in files:
            sf = {}
            for k, v in f.items():
                if hasattr(v, 'isoformat'):
                    sf[k] = v.isoformat()
                elif isinstance(v, PyUUID):
                    sf[k] = str(v)
                else:
                    sf[k] = v
            serialized_files.append(sf)

        result["files"] = serialized_files
        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[DATASET] Error getting dataset: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get dataset: {str(e)}")
    finally:
        await postgres.close()


@app.get("/datasets")
async def list_datasets(limit: int = 100, offset: int = 0):
    """
    List all datasets with pagination.
    """
    from db_client import PostgresClient
    from uuid import UUID as PyUUID

    postgres = PostgresClient()

    try:
        await postgres.connect()
        datasets = await postgres.get_datasets(limit=limit, offset=offset)

        results = []
        for ds in datasets:
            row = {}
            for k, v in ds.items():
                if hasattr(v, 'isoformat'):
                    row[k] = v.isoformat()
                elif isinstance(v, PyUUID):
                    row[k] = str(v)
                else:
                    row[k] = v
            results.append(row)

        return {"datasets": results, "total": len(results)}

    except Exception as e:
        logger.exception(f"[DATASET] Error listing datasets: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list datasets: {str(e)}")
    finally:
        await postgres.close()


@app.get("/datasets/{dataset_id}/columns")
async def get_dataset_columns(dataset_id: str):
    """
    Get columns available in each file of the dataset.
    Samples up to 50 records per file from parsed_files index.
    Returns {"dataset_id": ..., "files": [{"raw_file_id", "file_name", "file_role", "columns": [...]}]}
    """
    from db_client import PostgresClient
    from uuid import UUID as PyUUID
    from opensearch_client_factory import create_opensearch_client

    try:
        ds_uuid = PyUUID(dataset_id)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid UUID: {dataset_id}")

    postgres = PostgresClient()
    os_client = create_opensearch_client(timeout=30)

    STANDARD_FIELDS = [
        "first_name", "last_name", "middle_name", "email", "phone",
        "birthday", "address", "city", "snils", "ipn", "age", "gender",
    ]

    try:
        await postgres.connect()
        dataset = await postgres.get_dataset(ds_uuid)
        if not dataset:
            raise HTTPException(status_code=404, detail=f"Dataset {dataset_id} not found")

        dataset_files = await postgres.get_dataset_files(ds_uuid)

        files_result = []
        for df in dataset_files:
            raw_file_id = str(df["raw_file_id"])
            file_name = df.get("file_name") or raw_file_id
            file_role = df.get("file_role") or "secondary"

            # Sample up to 50 records for this file
            query = {
                "query": {"term": {"raw_file_id": raw_file_id}},
                "size": 50,
                "_source": True,
            }
            try:
                resp = await os_client.search(index="parsed_files_*", body=query)
                hits = resp["hits"]["hits"]
            except Exception as search_err:
                logger.warning(f"[DATASET] OpenSearch search failed for file {raw_file_id}: {search_err}")
                hits = []

            columns = set()
            for hit in hits:
                src = hit.get("_source", {})
                for field in STANDARD_FIELDS:
                    if src.get(field) is not None:
                        columns.add(field)
                additional = src.get("additional_data") or {}
                if isinstance(additional, dict):
                    columns.update(additional.keys())

            files_result.append({
                "raw_file_id": raw_file_id,
                "file_name": file_name,
                "file_role": file_role,
                "columns": sorted(columns),
            })

        return {
            "dataset_id": dataset_id,
            "files": files_result,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[DATASET] Error getting dataset columns: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get dataset columns: {str(e)}")
    finally:
        await postgres.close()
        await os_client.close()


@app.post("/datasets/{dataset_id}/confirm")
async def confirm_linking_column(dataset_id: str, request: ConfirmLinkingRequest):
    """
    Confirm or change the linking column and trigger merge.
    """
    from db_client import PostgresClient
    from uuid import UUID as PyUUID

    postgres = PostgresClient()

    try:
        await postgres.connect()

        try:
            ds_uuid = PyUUID(dataset_id)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid UUID: {dataset_id}")

        dataset = await postgres.get_dataset(ds_uuid)
        if not dataset:
            raise HTTPException(status_code=404, detail=f"Dataset {dataset_id} not found")

        linking_column = request.linking_column_name or dataset.get("linking_column_name")
        per_file_columns = request.per_file_columns or {}

        # Save per-file linking columns to DB
        if per_file_columns:
            from uuid import UUID as _UUID
            for raw_file_id_str, col_name in per_file_columns.items():
                try:
                    await postgres.set_file_linking_column(
                        raw_file_id=_UUID(raw_file_id_str),
                        linking_column_name=col_name,
                    )
                except Exception as e:
                    logger.warning(f"[DATASET] Could not set linking_column for file {raw_file_id_str}: {e}")

        # If global linking column is provided, update it
        if linking_column:
            await postgres.update_dataset_linking_column(
                dataset_id=ds_uuid,
                linking_column_name=linking_column,
                confirmed=True,
            )

        # Trigger merge via Celery (will auto-detect linking column if not provided)
        task = celery_app.send_task(
            "merge_dataset_task",
            kwargs={
                "dataset_id": dataset_id,
                "linking_column_name": linking_column,  # Can be None - auto-detect
                "per_file_columns": per_file_columns or None,
            }
        )

        await postgres.update_dataset_status(
            dataset_id=ds_uuid,
            status="merging",
            merge_celery_task_id=task.id,
        )

        logger.info(f"[DATASET] {'Confirmed' if linking_column else 'Starting merge with auto-detect for'} linking column for dataset {dataset_id}, merge task={task.id}")

        return {
            "status": "merging",
            "dataset_id": dataset_id,
            "linking_column": linking_column or "auto-detect",
            "merge_task_id": task.id,
            "message": f"Merge started. Linking column: {linking_column or 'will be auto-detected'}"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[DATASET] Error confirming linking column: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to confirm linking column: {str(e)}")
    finally:
        await postgres.close()


@app.post("/datasets/{dataset_id}/merge")
async def trigger_merge(dataset_id: str):
    """
    Manually re-trigger merge for a dataset.
    """
    from db_client import PostgresClient
    from uuid import UUID as PyUUID

    postgres = PostgresClient()

    try:
        await postgres.connect()

        try:
            ds_uuid = PyUUID(dataset_id)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid UUID: {dataset_id}")

        dataset = await postgres.get_dataset(ds_uuid)
        if not dataset:
            raise HTTPException(status_code=404, detail=f"Dataset {dataset_id} not found")

        linking_column = dataset.get("linking_column_name")

        # Trigger merge via Celery (auto-detect if no linking column)
        task = celery_app.send_task(
            "merge_dataset_task",
            kwargs={
                "dataset_id": dataset_id,
                "linking_column_name": linking_column,
            }
        )

        await postgres.update_dataset_status(
            dataset_id=ds_uuid,
            status="merging",
            merge_celery_task_id=task.id,
        )

        logger.info(f"[DATASET] Manual merge triggered for dataset {dataset_id}, task={task.id}")

        return {
            "status": "merging",
            "dataset_id": dataset_id,
            "linking_column": linking_column,
            "merge_task_id": task.id,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[DATASET] Error triggering merge: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to trigger merge: {str(e)}")
    finally:
        await postgres.close()


@app.get("/datasets/{dataset_id}/entities")
async def get_dataset_entities(
    dataset_id: str,
    limit: int = 100,
    offset: int = 0,
):
    """
    Get entities created from a specific dataset by querying OpenSearch.
    """
    from opensearchpy import AsyncOpenSearch
    from uuid import UUID as PyUUID

    # Validate UUID
    try:
        ds_uuid = PyUUID(dataset_id)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid UUID: {dataset_id}")

    os_host = os.environ.get("OPENSEARCH_HOST", "opensearch")
    os_port = int(os.environ.get("OPENSEARCH_PORT", "9200"))

    os_client = AsyncOpenSearch(
        hosts=[{"host": os_host, "port": os_port}],
        use_ssl=False,
        verify_certs=False,
    )

    try:
        # Search entities that have source_files with raw_file_ids from this dataset
        # First get file_ids from the dataset
        from db_client import PostgresClient
        postgres = PostgresClient()
        try:
            await postgres.connect()
            dataset = await postgres.get_dataset(ds_uuid)
            if not dataset:
                raise HTTPException(status_code=404, detail=f"Dataset {dataset_id} not found")

            files = await postgres.get_dataset_files(ds_uuid)
            file_ids = [str(f["raw_file_id"]) for f in files]
        finally:
            await postgres.close()

        if not file_ids:
            return {"entities": [], "total": 0}

        # Query entities index for records linked to these files
        query = {
            "query": {
                "nested": {
                    "path": "source_files",
                    "query": {
                        "terms": {
                            "source_files.raw_file_id": file_ids
                        }
                    }
                }
            },
            "size": limit,
            "from": offset,
            "sort": [{"last_updated": {"order": "desc"}}],
        }

        response = await os_client.search(index="entities", body=query)
        hits = response["hits"]["hits"]
        total = response["hits"]["total"]["value"] if isinstance(response["hits"]["total"], dict) else response["hits"]["total"]

        entities = []
        for hit in hits:
            entity = hit["_source"]
            entity["_id"] = hit["_id"]
            entities.append(entity)

        return {
            "entities": entities,
            "total": total,
            "dataset_id": dataset_id,
            "limit": limit,
            "offset": offset,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[DATASET] Error getting dataset entities: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get dataset entities: {str(e)}")
    finally:
        await os_client.close()



# ============================================
# 🔄 Reclassification of ungrouped files
# ============================================

_RECLASSIFY_JOB_PREFIX = "reclassify_job:"
_RECLASSIFY_JOB_TTL = 86400  # 24 hours
_RECLASSIFY_CACHE_DIR = Path(os.getenv("SSD_CACHE_DIR", "/app/ssd_cache"))


def _get_reclassify_redis():
    import redis as _redis
    return _redis.from_url(
        os.getenv("REDIS_URL", "redis://redis:6379/0"),
        decode_responses=True,
    )


async def _run_reclassification_job(job_id: str, files: list):
    """
    Background coroutine: download each file from S3, classify via Ollama, update DB.
    Runs as asyncio task — independent of the HTTP request lifecycle.
    """
    import asyncio as _asyncio
    from file_classifier import create_file_classifier
    from db_client import PostgresClient
    from s3_storage import S3Storage

    r = _get_reclassify_redis()
    job_key = f"{_RECLASSIFY_JOB_PREFIX}{job_id}"

    classifier = create_file_classifier()
    if not classifier.enabled:
        r.hset(job_key, mapping={
            "status": "failed",
            "error": "Ollama недоступен",
            "completed_at": datetime.utcnow().isoformat() + "Z",
        })
        r.expire(job_key, _RECLASSIFY_JOB_TTL)
        logger.error(f"[RECLASSIFY] Job {job_id} aborted: Ollama unavailable")
        return

    s3_storage = S3Storage()
    postgres = PostgresClient()
    classified = 0
    failed = 0

    _RECLASSIFY_CACHE_DIR.mkdir(parents=True, exist_ok=True)

    try:
        await postgres.connect()

        for i, file_info in enumerate(files):
            file_id = str(file_info["id"])
            file_name = file_info.get("file_name", "unknown")
            file_type = str(file_info.get("file_type") or "").lstrip(".")
            s3_key = file_info.get("s3_key")
            s3_bucket = file_info.get("s3_bucket")
            temp_path = None

            try:
                if not s3_key:
                    logger.warning(f"[RECLASSIFY] No s3_key for file {file_id} ({file_name}), skipping")
                    failed += 1
                    continue

                # Download to SSD cache
                ext = Path(file_name).suffix or (f".{file_type}" if file_type else ".tmp")
                temp_path = str(_RECLASSIFY_CACHE_DIR / f"rcls_{file_id}{ext}")

                await s3_storage.download_file(
                    key=s3_key,
                    local_path=temp_path,
                    bucket=s3_bucket,
                )

                if not Path(temp_path).exists():
                    raise FileNotFoundError(f"File not downloaded: {temp_path}")

                # Classify via Ollama
                result = await classifier.classify_file(
                    file_path=Path(temp_path),
                    file_type=file_type or Path(file_name).suffix.lstrip("."),
                    raw_file_id=file_id,
                )

                if result:
                    await postgres.update_file_classification(
                        file_id=file_id,
                        file_group=result["group"],
                        ai_classified=True,
                        classification_details=result,
                    )
                    classified += 1
                    logger.info(
                        f"[RECLASSIFY] [{i+1}/{len(files)}] {file_name} → "
                        f"'{result['group']}' (conf={result['confidence']:.2f})"
                    )
                else:
                    failed += 1
                    logger.warning(f"[RECLASSIFY] [{i+1}/{len(files)}] Failed to classify {file_name}")

            except Exception as exc:
                failed += 1
                logger.error(f"[RECLASSIFY] Error classifying {file_name}: {exc}", exc_info=True)

            finally:
                if temp_path and Path(temp_path).exists():
                    try:
                        os.unlink(temp_path)
                    except Exception:
                        pass

            # Update Redis progress every 10 files or on last iteration
            if (i + 1) % 10 == 0 or (i + 1) == len(files):
                r.hset(job_key, mapping={
                    "processed": i + 1,
                    "classified": classified,
                    "failed": failed,
                })
                r.expire(job_key, _RECLASSIFY_JOB_TTL)

    except Exception as exc:
        logger.error(f"[RECLASSIFY] Job {job_id} crashed: {exc}", exc_info=True)
        r.hset(job_key, mapping={
            "status": "failed",
            "error": str(exc),
            "completed_at": datetime.utcnow().isoformat() + "Z",
        })
        r.expire(job_key, _RECLASSIFY_JOB_TTL)
        return

    finally:
        await postgres.close()

    r.hset(job_key, mapping={
        "status": "completed",
        "processed": len(files),
        "classified": classified,
        "failed": failed,
        "completed_at": datetime.utcnow().isoformat() + "Z",
    })
    r.expire(job_key, _RECLASSIFY_JOB_TTL)
    logger.info(f"[RECLASSIFY] Job {job_id} done: classified={classified}, failed={failed}")


@app.post("/files/reclassify-ungrouped")
async def reclassify_ungrouped_files(
    limit: int = 1000,
    skip_already_classified: bool = True,
):
    """
    Найти все файлы без группы (file_group IS NULL) и запустить классификацию через Ollama.

    Запускает фоновую задачу и сразу возвращает job_id для отслеживания прогресса.

    Args:
        limit: Максимальное количество файлов за один запуск (default: 1000)
        skip_already_classified: Пропускать файлы с ai_classified=TRUE (default: True)
    """
    import asyncio as _asyncio
    import uuid as _uuid
    from db_client import PostgresClient

    postgres = PostgresClient()
    try:
        await postgres.connect()

        # Условие выборки
        extra = "AND ai_classified = FALSE" if skip_already_classified else ""
        rows = await postgres.pool.fetch(f"""
            SELECT id, file_name, file_type, s3_key, s3_bucket
            FROM raw_files
            WHERE file_group IS NULL
              {extra}
              AND processing_status IN ('extracted', 'reprocessed')
              AND file_available = TRUE
            ORDER BY upload_date DESC
            LIMIT $1
        """, limit)

    finally:
        await postgres.close()

    if not rows:
        return {
            "status": "nothing_to_do",
            "total": 0,
            "message": "Все файлы уже имеют группу или нет подходящих файлов.",
        }

    files_to_process = [dict(row) for row in rows]
    total = len(files_to_process)

    # Создать запись в Redis
    r = _get_reclassify_redis()
    job_id = str(_uuid.uuid4())
    job_key = f"{_RECLASSIFY_JOB_PREFIX}{job_id}"
    r.hset(job_key, mapping={
        "status": "running",
        "total": total,
        "processed": 0,
        "classified": 0,
        "failed": 0,
        "started_at": datetime.utcnow().isoformat() + "Z",
        "completed_at": "",
    })
    r.expire(job_key, _RECLASSIFY_JOB_TTL)

    # Запустить фоновую корутину
    _asyncio.create_task(_run_reclassification_job(job_id, files_to_process))

    logger.info(f"[RECLASSIFY] Job {job_id} started: {total} ungrouped files to process")

    return {
        "job_id": job_id,
        "status": "running",
        "total": total,
        "message": (
            f"Запущена классификация {total} файлов без группы. "
            f"Отслеживание: GET /files/reclassify-ungrouped/status/{job_id}"
        ),
    }


@app.get("/files/reclassify-ungrouped/status/{job_id}")
async def get_reclassify_job_status(job_id: str):
    """Получить статус и прогресс задачи переклассификации."""
    r = _get_reclassify_redis()
    job_key = f"{_RECLASSIFY_JOB_PREFIX}{job_id}"
    data = r.hgetall(job_key)

    if not data:
        raise HTTPException(
            status_code=404,
            detail=f"Job {job_id} не найден или истёк TTL (24ч)",
        )

    total = int(data.get("total", 0))
    processed = int(data.get("processed", 0))

    return {
        "job_id": job_id,
        "status": data.get("status", "unknown"),
        "total": total,
        "processed": processed,
        "classified": int(data.get("classified", 0)),
        "failed": int(data.get("failed", 0)),
        "progress_pct": round(processed / total * 100, 1) if total > 0 else 0.0,
        "started_at": data.get("started_at") or None,
        "completed_at": data.get("completed_at") or None,
        "error": data.get("error") or None,
    }


class ReindexFieldsRequest(BaseModel):
    """Request to reindex field mappings for a file."""
    field_mappings: List[Dict[str, Any]]
    user_id: int


@app.post("/files/{raw_file_id}/reindex-fields")
async def reindex_file_fields(raw_file_id: str, request: ReindexFieldsRequest):
    """
    Запустить Celery-задачу переименования/продвижения полей из additional_data.

    Используется web_api при сохранении настроек полей (PUT /files/{id}/field-settings).
    """
    from parser_service.worker.tasks import reindex_file_fields_task

    task = reindex_file_fields_task.apply_async(
        kwargs={
            "raw_file_id": raw_file_id,
            "field_mappings": request.field_mappings,
            "user_id": request.user_id,
        }
    )
    logger.info(f"[REINDEX_FIELDS] Queued task {task.id} for file {raw_file_id}")
    return {"task_id": task.id, "status": "queued", "raw_file_id": raw_file_id}


@app.get("/health")
async def health_check():
    """
    Health check endpoint.
    Returns service status and connectivity to Redis/OpenSearch.
    """
    try:
        # Check Redis connectivity
        redis_healthy = False
        try:
            celery_app.backend.client.ping()
            redis_healthy = True
        except Exception as e:
            logger.warning(f"Redis health check failed: {e}")

        return {
            "status": "healthy" if redis_healthy else "degraded",
            "service": "parser",
            "version": "1.0.0",
            "dependencies": {
                "redis": "healthy" if redis_healthy else "unhealthy"
            }
        }
    except Exception as e:
        logger.error(f"Health check error: {e}")
        return {
            "status": "unhealthy",
            "service": "parser",
            "error": str(e)
        }