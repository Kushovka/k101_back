"""
Datasets API endpoints
Управление датасетами (multi-file linking)
"""
import logging
from pathlib import Path
from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_current_active_user, get_current_admin_user, get_db_session
from models import WebUser
from config import settings
import httpx

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/datasets", tags=["Datasets"])


@router.post(
    "/upload",
    summary="Загрузить датасет (несколько связанных файлов)",
    description="""
    Загрузка нескольких файлов как единый датасет с автоматическим связыванием по ID-полю.

    **Как это работает:**
    1. Загружаете несколько файлов (минимум 2)
    2. Указываете название датасета и опционально linking column
    3. Система автоматически определяет общее ID-поле (если не указано)
    4. После парсинга файлы объединяются по linking_id
    5. Создаются unified entities из всех файлов

    **Примеры использования:**
    - Файл 1: client_id, name, phone
    - Файл 2: client_id, email, address
    - Результат: unified entity с name, phone, email, address

    **Параметры:**
    - **dataset_name**: Название датасета (обязательно)
    - **description**: Описание (опционально)
    - **linking_column**: Название ID-колонки (опционально, авто-детекция)
    - **files**: Файлы для загрузки (минимум 2)
    """
)
async def upload_dataset(
    request: Request,
    files: List[UploadFile] = File(...),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Загрузить несколько файлов как датасет с автоматическим связыванием
    """
    # Parse form data
    form = await request.form()
    dataset_name = form.get("dataset_name")
    description = form.get("description")
    linking_column = form.get("linking_column")

    if not dataset_name:
        raise HTTPException(status_code=400, detail="dataset_name обязателен")

    if len(files) < 2:
        raise HTTPException(status_code=400, detail="Датасет должен содержать минимум 2 файла")

    logger.info(f"[DATASETS] User {current_user.telegram_id} uploading dataset: {dataset_name} ({len(files)} files)")

    try:
        async with httpx.AsyncClient(timeout=settings.gateway_timeout) as client:
            # Prepare multipart form data for dataset upload
            files_data = []
            for file in files:
                if not file.filename:
                    continue
                file_content = await file.read()
                files_data.append(("files", (file.filename, file_content, file.content_type or "application/octet-stream")))

            # Create dataset with all files in one request
            form_data = {
                "dataset_name": str(dataset_name),
                "description": str(description) if description else "",
                "linking_column": str(linking_column) if linking_column else "",
            }

            resp = await client.post(
                f"{settings.gateway_url}/datasets/upload",
                files=files_data,
                data=form_data
            )
            resp.raise_for_status()
            result = resp.json()

            dataset_id = result.get("dataset_id")
            file_results = result.get("files", [])

            logger.info(f"[DATASETS] Dataset {dataset_id} created with {len(file_results)} files")

            return result

    except httpx.HTTPStatusError as e:
        logger.error(f"[DATASETS] Gateway HTTP error: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при создании датасета")
    except httpx.RequestError as e:
        logger.error(f"[DATASETS] Gateway connection error: {e}")
        raise HTTPException(status_code=503, detail="Gateway сервис временно недоступен")


@router.get(
    "",
    summary="Список всех датасетов",
    description="Получить список всех датасетов пользователя с информацией о статусе парсинга"
)
async def list_datasets(
    limit: int = 100,
    offset: int = 0,
    current_user: WebUser = Depends(get_current_active_user)
):
    """
    Получить список датасетов
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{settings.gateway_url}/datasets",
                params={"limit": limit, "offset": offset},
            )
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        logger.error(f"[DATASETS] Gateway HTTP error: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при получении списка датасетов")
    except httpx.RequestError as e:
        logger.error(f"[DATASETS] Gateway connection error: {e}")
        raise HTTPException(status_code=503, detail="Gateway сервис временно недоступен")


@router.get(
    "/{dataset_id}",
    summary="Получить информацию о датасете",
    description="""
    Получить детальную информацию о датасете:
    - Список файлов
    - Статус парсинга
    - Автоматически определенная linking column
    - Количество созданных entities
    """
)
async def get_dataset(
    dataset_id: str,
    current_user: WebUser = Depends(get_current_active_user)
):
    """
    Получить информацию о датасете включая автоматически определенную linking column
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{settings.gateway_url}/datasets/{dataset_id}")
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        logger.error(f"[DATASETS] Gateway HTTP error: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при получении датасета")
    except httpx.RequestError as e:
        logger.error(f"[DATASETS] Gateway connection error: {e}")
        raise HTTPException(status_code=503, detail="Gateway сервис временно недоступен")


@router.get(
    "/{dataset_id}/columns",
    summary="Получить колонки каждого файла в датасете",
    description="Возвращает список доступных колонок для каждого файла датасета. Используется для выбора per-file linking columns."
)
async def get_dataset_columns(
    dataset_id: str,
    current_user: WebUser = Depends(get_current_active_user)
):
    """
    Получить колонки каждого файла датасета
    """
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(f"{settings.gateway_url}/datasets/{dataset_id}/columns")
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        logger.error(f"[DATASETS] Gateway HTTP error: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при получении колонок датасета")
    except httpx.RequestError as e:
        logger.error(f"[DATASETS] Gateway connection error: {e}")
        raise HTTPException(status_code=503, detail="Gateway сервис временно недоступен")


@router.post(
    "/{dataset_id}/confirm",
    summary="Подтвердить linking column и запустить merge",
    description="""
    После автоматической детекции linking column можно:
    1. Подтвердить предложенную колонку (linking_column_name=null)
    2. Выбрать другую колонку (linking_column_name="другое_поле")
    3. Задать per-file колонки (per_file_columns={"uuid1": "col1", "uuid2": "col2"})

    После подтверждения автоматически запускается merge записей по linking_id.
    """
)
async def confirm_dataset_linking(
    dataset_id: str,
    request: Request,
    current_user: WebUser = Depends(get_current_active_user)
):
    """
    Подтвердить или изменить linking column, затем запустить merge
    """
    body = {}
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        body = await request.json()

    linking_column_name = body.get("linking_column_name")
    per_file_columns = body.get("per_file_columns")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{settings.gateway_url}/datasets/{dataset_id}/confirm",
                json={
                    "linking_column_name": linking_column_name,
                    "per_file_columns": per_file_columns,
                },
            )
            resp.raise_for_status()
            logger.info(f"[DATASETS] Dataset {dataset_id} linking confirmed, merge started")
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        logger.error(f"[DATASETS] Gateway HTTP error: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при подтверждении linking column")
    except httpx.RequestError as e:
        logger.error(f"[DATASETS] Gateway connection error: {e}")
        raise HTTPException(status_code=503, detail="Gateway сервис временно недоступен")


@router.get(
    "/{dataset_id}/entities",
    summary="Получить entities созданные из датасета",
    description="""
    После успешного merge получить список всех unified entities,
    созданных из записей датасета.

    Каждая entity содержит объединенные данные из всех файлов по linking_id.
    """
)
async def get_dataset_entities(
    dataset_id: str,
    limit: int = 100,
    offset: int = 0,
    current_user: WebUser = Depends(get_current_active_user)
):
    """
    Получить entities созданные из датасета
    """
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{settings.gateway_url}/datasets/{dataset_id}/entities",
                params={"limit": limit, "offset": offset},
            )
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        logger.error(f"[DATASETS] Gateway HTTP error: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при получении entities датасета")
    except httpx.RequestError as e:
        logger.error(f"[DATASETS] Gateway connection error: {e}")
        raise HTTPException(status_code=503, detail="Gateway сервис временно недоступен")


@router.post(
    "/{dataset_id}/add-file",
    summary="Добавить файл в существующий датасет",
    description="Добавить дополнительный файл в уже созданный датасет"
)
async def add_file_to_dataset(
    dataset_id: str,
    file: UploadFile = File(...),
    current_user: WebUser = Depends(get_current_active_user)
):
    """
    Добавить файл в существующий датасет
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="Имя файла отсутствует")

    try:
        file_content = await file.read()
        async with httpx.AsyncClient(timeout=settings.gateway_timeout) as client:
            resp = await client.post(
                f"{settings.gateway_url}/datasets/{dataset_id}/add-file",
                files={"file": (file.filename, file_content, file.content_type or "application/octet-stream")},
                data={"file_role": "secondary"},
            )
            resp.raise_for_status()
            logger.info(f"[DATASETS] File added to dataset {dataset_id}")
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        logger.error(f"[DATASETS] Gateway HTTP error: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при добавлении файла в датасет")
    except httpx.RequestError as e:
        logger.error(f"[DATASETS] Gateway connection error: {e}")
        raise HTTPException(status_code=503, detail="Gateway сервис временно недоступен")


@router.post(
    "/{dataset_id}/merge",
    summary="Перезапустить merge для датасета",
    description="Ручной перезапуск процесса объединения записей по linking_id"
)
async def merge_dataset(
    dataset_id: str,
    current_user: WebUser = Depends(get_current_active_user)
):
    """
    Ручной перезапуск merge для датасета
    """
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{settings.gateway_url}/datasets/{dataset_id}/merge")
            resp.raise_for_status()
            logger.info(f"[DATASETS] Merge restarted for dataset {dataset_id}")
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        logger.error(f"[DATASETS] Gateway HTTP error: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при запуске merge")
    except httpx.RequestError as e:
        logger.error(f"[DATASETS] Gateway connection error: {e}")
        raise HTTPException(status_code=503, detail="Gateway сервис временно недоступен")


# ============================================
# Server filesystem dataset upload (admin only)
# ============================================

_ALLOWED_EXTENSIONS = {".csv", ".xls", ".xlsx", ".xlm", ".json", ".txt", ".pdf", ".sql", ".xml"}


class ServerDatasetUploadRequest(BaseModel):
    files: List[str] = Field(..., min_length=2, description="List of absolute file paths on the server (≥2)")
    dataset_name: str = Field(..., description="Dataset name")
    description: Optional[str] = Field(None, description="Dataset description")
    linking_column: Optional[str] = Field(None, description="Global linking column name (auto-detected if omitted)")
    per_file_columns: Optional[Dict[str, str]] = Field(
        None,
        description=(
            "Per-file linking column names when each file uses a different column name for the same ID. "
            "Key = filename (e.g. 'data1.csv') or full path, value = column name in that file. "
            "Example: {'clients.csv': 'client_id', 'orders.csv': 'id_klienta'}"
        ),
    )


class ServerDatasetFileResult(BaseModel):
    file_path: str
    filename: str
    success: bool
    raw_file_id: Optional[str] = None
    task_id: Optional[str] = None
    file_size: Optional[int] = None
    status: str  # "queued" | "duplicate" | "uploaded" | "error"
    message: str = ""
    is_duplicate: bool = False


class ServerDatasetUploadResponse(BaseModel):
    status: str  # "success" | "error"
    dataset_id: Optional[str] = None
    dataset_name: str
    total_files: int
    success_count: int
    failed_count: int
    files: List[ServerDatasetFileResult]
    message: str = ""


@router.post(
    "/upload-from-server",
    response_model=ServerDatasetUploadResponse,
    summary="Создать датасет из файлов на сервере",
    description="""
    Создаёт датасет из файлов, расположенных на файловой системе сервера.
    Аналог POST /datasets/upload, но вместо HTTP-загрузки принимает пути к файлам.

    **Ограничения:**
    - Только для администраторов
    - Пути должны быть под /mnt
    - Пути должны быть в списке разрешённых (POST /api/v1/files/server/paths)
    - Минимум 2 файла

    **Параметры:**
    - **files**: Список абсолютных путей к файлам на сервере (≥2)
    - **dataset_name**: Название датасета
    - **description**: Описание (опционально)
    - **linking_column**: Linking column (опционально, авто-детекция)
    """
)
async def upload_dataset_from_server(
    request: ServerDatasetUploadRequest,
    current_user: WebUser = Depends(get_current_admin_user),
):
    from api.v1.server_files import _validate_path, ALLOWED_EXTENSIONS as SERVER_ALLOWED_EXTENSIONS
    from services.s3_storage import S3Storage

    s3_storage = S3Storage()
    file_results: List[ServerDatasetFileResult] = []
    s3_files = []

    # --- Phase 1: validate paths and upload to MinIO ---
    for path_str in request.files:
        try:
            resolved = _validate_path(path_str)
        except HTTPException as e:
            file_results.append(ServerDatasetFileResult(
                file_path=path_str, filename=Path(path_str).name,
                success=False, status="error", message=e.detail
            ))
            continue

        if not resolved.exists() or not resolved.is_file():
            file_results.append(ServerDatasetFileResult(
                file_path=path_str, filename=resolved.name,
                success=False, status="error", message="File not found"
            ))
            continue

        ext = resolved.suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            file_results.append(ServerDatasetFileResult(
                file_path=path_str, filename=resolved.name,
                success=False, status="error",
                message=f"Unsupported extension: {ext}"
            ))
            continue

        try:
            file_size = resolved.stat().st_size
            upload_result = await s3_storage.upload_file(
                file_path=resolved,
                original_filename=resolved.name,
            )
            s3_files.append({
                "s3_key": upload_result["s3_key"],
                "filename": resolved.name,
                "file_size": file_size,
                "user_id": current_user.id,
                "_path": path_str,
                "_is_duplicate": upload_result.get("already_exists", False),
            })
            file_results.append(ServerDatasetFileResult(
                file_path=path_str, filename=resolved.name,
                file_size=file_size,
                success=True, status="uploaded",
                message="Uploaded to MinIO",
                is_duplicate=upload_result.get("already_exists", False),
            ))
        except Exception as e:
            logger.error(f"[DATASETS_SERVER] MinIO upload failed for {path_str}: {e}")
            file_results.append(ServerDatasetFileResult(
                file_path=path_str, filename=resolved.name,
                success=False, status="error", message=str(e)
            ))

    failed_so_far = [r for r in file_results if not r.success]
    if len(s3_files) < 2:
        return ServerDatasetUploadResponse(
            status="error",
            dataset_name=request.dataset_name,
            total_files=len(file_results),
            success_count=0,
            failed_count=len(file_results),
            files=file_results,
            message=(
                f"Need ≥2 valid files for a dataset. "
                f"Errors: {'; '.join(r.message for r in failed_so_far)}"
            ),
        )

    # --- Phase 2: create dataset via gateway ---
    # Build per_file_columns keyed by filename (accept both full path and filename as key)
    per_file_cols_by_filename: Optional[Dict[str, str]] = None
    if request.per_file_columns:
        per_file_cols_by_filename = {}
        for s3f in s3_files:
            fname = s3f["filename"]
            fpath = s3f["_path"]
            if fpath in request.per_file_columns:
                per_file_cols_by_filename[fname] = request.per_file_columns[fpath]
            elif fname in request.per_file_columns:
                per_file_cols_by_filename[fname] = request.per_file_columns[fname]

    try:
        async with httpx.AsyncClient(timeout=settings.gateway_timeout) as client:
            resp = await client.post(
                f"{settings.gateway_url}/datasets/upload-from-server",
                json={
                    "dataset_name": request.dataset_name,
                    "description": request.description,
                    "linking_column": request.linking_column,
                    "per_file_columns_by_filename": per_file_cols_by_filename,
                    "s3_files": [
                        {"s3_key": f["s3_key"], "filename": f["filename"], "user_id": f["user_id"]}
                        for f in s3_files
                    ],
                }
            )
            resp.raise_for_status()
            gw_result = resp.json()

        dataset_id = gw_result.get("dataset_id")
        gw_files = gw_result.get("files", [])

        # Merge task_id / raw_file_id back into file_results
        for s3f, gw_f in zip(s3_files, gw_files):
            for r in file_results:
                if r.file_path == s3f["_path"]:
                    r.raw_file_id = gw_f.get("raw_file_id")
                    r.task_id = gw_f.get("task_id")
                    r.status = gw_f.get("status", "queued")
                    r.message = "Queued for parsing"
                    break

        success_count = sum(1 for r in file_results if r.success)
        failed_count = len(file_results) - success_count

        logger.info(
            f"[DATASETS_SERVER] Admin {current_user.username} created dataset {dataset_id} "
            f"from {len(s3_files)} server files"
        )

        return ServerDatasetUploadResponse(
            status="success",
            dataset_id=dataset_id,
            dataset_name=request.dataset_name,
            total_files=len(file_results),
            success_count=success_count,
            failed_count=failed_count,
            files=file_results,
            message=gw_result.get("message", f"Dataset created with {len(s3_files)} files."),
        )

    except httpx.HTTPStatusError as e:
        logger.error(f"[DATASETS_SERVER] Gateway error: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при создании датасета через gateway")
    except httpx.RequestError as e:
        logger.error(f"[DATASETS_SERVER] Gateway connection error: {e}")
        raise HTTPException(status_code=503, detail="Gateway сервис временно недоступен")
