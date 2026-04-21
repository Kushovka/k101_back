"""
API Gateway - refactored with clean architecture.
Provides file upload and search endpoints.
"""
import logging
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from fastapi import Request
from typing import List
from opensearchpy import AsyncOpenSearch

from config import settings
from models import (
    SearchRequest, SearchResponse, FileUploadResult, HealthCheckResponse, TaskStatusResponse,
    CreateUploadSessionRequest, CreateUploadSessionResponse, UploadChunkResponse,
    SessionStatusResponse, AssembleFileResponse, CreateEntityRequest, CreateEntityResponse
)
from dependencies import get_opensearch_client, check_opensearch_health
from services.file_service import FileUploadService
from services.search_service import SearchService
from services.entity_service import EntityService
from services.chunked_upload_service import ChunkedUploadService
from services.manual_entity_service import ManualEntityService
from services.unified_search_service import UnifiedSearchService

# Import cascade router
from api.v1 import cascade

# Configure logging
logging.basicConfig(
    level=settings.log_level,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# FastAPI app with metadata
_debug_mode = settings.log_level == "DEBUG"

app = FastAPI(
    title="K101 API Gateway",
    description="Центральный шлюз для парсинга файлов и поиска данных в OpenSearch",
    version="1.0.0",
    docs_url="/docs" if _debug_mode else None,
    redoc_url="/redoc" if _debug_mode else None,
)

# Templates setup
templates_dir = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))

# Add CORS middleware for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,  # Настраивается через .env
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# Register cascade router
app.include_router(
    cascade.router,
    prefix="/cascade",
    tags=["Cascade Search"]
)


# ============================================
# Health Check Endpoints
# ============================================

@app.get("/health", response_model=HealthCheckResponse, tags=["Health"])
async def health_check():
    """
    Health check endpoint.
    Returns service status and dependencies health.
    """
    opensearch_healthy = await check_opensearch_health()

    return HealthCheckResponse(
        status="healthy" if opensearch_healthy else "degraded",
        service="gateway",
        dependencies={
            "opensearch": "healthy" if opensearch_healthy else "unhealthy",
            "parser": "unknown"  # Could add parser health check here
        }
    )


@app.get("/", tags=["Health"])
async def root():
    """Root endpoint with service info"""
    return {
        "service": "K101 API Gateway",
        "version": "1.0.0",
        "status": "running",
        "docs": "/docs",
        "upload_ui": "/upload"
    }


# ============================================
# File Upload Endpoints
# ============================================

@app.post(
    "/files/parse",
    response_model=List[FileUploadResult],
    tags=["Files"],
    summary="Загрузить и обработать файлы",
    description="""
    Загружает один или несколько файлов для парсинга.

    Поддерживаемые форматы: CSV, Excel (.xls, .xlsx), JSON, TXT, PDF, XML (.xml, .xlm)

    Максимальный размер файла: {} MB (настраивается через MAX_FILE_SIZE_MB)

    Файлы обрабатываются асинхронно через Celery.
    """.format(settings.max_file_size_mb)
)
async def upload_files(
    files: List[UploadFile] = File(None),
    file: UploadFile = File(None)
):
    """
    Принимает файлы и отправляет на парсинг.
    Поддерживает как одиночные файлы (file), так и множественные (files).
    """
    if not files and not file:
        raise HTTPException(status_code=400, detail="Файл(ы) не переданы")

    # Combine single and multiple files
    to_process = []
    if files:
        to_process.extend(files)
    if file:
        to_process.append(file)

    # Process files using service layer
    file_service = FileUploadService()
    results = await file_service.process_files(to_process)

    return results


@app.get(
    "/tasks/{task_id}",
    response_model=TaskStatusResponse,
    tags=["Tasks"],
    summary="Проверить статус обработки файла",
    description="""
    Проверяет статус задачи Celery по ее ID.

    Возможные статусы:
    - **PENDING**: Задача ожидает выполнения
    - **STARTED**: Задача начала выполняться
    - **SUCCESS**: Задача успешно завершена
    - **FAILURE**: Задача завершилась с ошибкой
    - **RETRY**: Задача повторяется после ошибки
    """
)
async def get_task_status(task_id: str):
    """
    Получить статус задачи обработки файла по task_id.
    """
    import httpx

    # Запрашиваем статус задачи у Parser сервиса
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{settings.parser_url}/tasks/{task_id}")
            response.raise_for_status()
            task_data = response.json()

            return TaskStatusResponse(
                task_id=task_id,
                status=task_data.get("status", "UNKNOWN"),
                result=task_data.get("result"),
                error=task_data.get("error"),
                progress=task_data.get("progress")
            )
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Задача с ID {task_id} не найдена")
        logger.error(f"Parser HTTP error for task {task_id}: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при получении статуса задачи. Попробуйте позже.")
    except httpx.RequestError as e:
        logger.error(f"Parser connection error for task {task_id}: {e}")
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен. Попробуйте позже.")


@app.get(
    "/upload/status/{task_id}",
    response_model=TaskStatusResponse,
    tags=["Files"],
    summary="Проверить статус загрузки файла",
    description="""
    Проверяет статус загруженного файла по ID задачи.

    Возможные статусы:
    - **PENDING**: Файл в очереди на обработку
    - **STARTED**: Обработка файла начата
    - **SUCCESS**: Файл успешно обработан
    - **FAILURE**: Ошибка при обработке файла
    - **RETRY**: Повторная попытка обработки

    Используется для отслеживания прогресса обработки файлов в админке.
    """
)
async def get_upload_status(task_id: str):
    """
    Получить статус загруженного файла по task_id.
    Alias для /tasks/{task_id} с более понятным URL для администраторов.
    """
    return await get_task_status(task_id)


# ============================================
# Chunked Upload Endpoints (для больших файлов 44GB+)
# ============================================

@app.post(
    "/upload/create-session",
    response_model=CreateUploadSessionResponse,
    tags=["Chunked Upload"],
    summary="Создать сессию для загрузки большого файла",
    description="""
    Создает сессию для загрузки большого файла по частям (chunked upload).

    Для файлов размером более 2GB рекомендуется использовать chunked upload:
    1. Создать сессию (этот endpoint)
    2. Загрузить каждый чанк через PUT /upload/session/{session_id}/chunk/{chunk_number}
    3. Когда все чанки загружены, запустить сборку POST /upload/session/{session_id}/assemble

    Сессия действительна 24 часа.
    Рекомендуемый размер чанка: 100MB - 500MB.
    """
)
async def create_upload_session(request: CreateUploadSessionRequest):
    """
    Создать новую сессию для chunked upload.
    """
    service = ChunkedUploadService()
    result = await service.create_upload_session(
        file_name=request.file_name,
        file_size=request.file_size,
        file_type=request.file_type,
        total_chunks=request.total_chunks,
        chunk_size=request.chunk_size,
        file_hash=request.file_hash
    )
    return result


@app.put(
    "/upload/session/{session_id}/chunk/{chunk_number}",
    response_model=UploadChunkResponse,
    tags=["Chunked Upload"],
    summary="Загрузить один чанк файла",
    description="""
    Загружает один чанк (часть) файла в рамках существующей сессии.

    - **session_id**: ID сессии (получен из create-session)
    - **chunk_number**: Номер части (0-indexed, от 0 до total_chunks-1)
    - **file**: Бинарные данные части файла

    Чанки можно загружать в любом порядке.
    Повторная загрузка одного и того же чанка вернет статус "already_uploaded".
    """
)
async def upload_chunk(
    session_id: str,
    chunk_number: int,
    file: UploadFile = File(...)
):
    """
    Загрузить один чанк файла.
    """
    service = ChunkedUploadService()
    result = await service.upload_chunk(session_id, chunk_number, file)
    return result


@app.get(
    "/upload/session/{session_id}",
    response_model=SessionStatusResponse,
    tags=["Chunked Upload"],
    summary="Проверить статус сессии загрузки",
    description="""
    Получить информацию о сессии загрузки:
    - Прогресс загрузки (сколько чанков загружено)
    - Список загруженных чанков
    - Список недостающих чанков
    - Статус сессии
    """
)
async def get_session_status(session_id: str):
    """
    Получить статус сессии загрузки.
    """
    service = ChunkedUploadService()
    result = await service.get_session_status(session_id)
    return result


@app.post(
    "/upload/session/{session_id}/assemble",
    response_model=AssembleFileResponse,
    tags=["Chunked Upload"],
    summary="Собрать файл из чанков и начать обработку",
    description="""
    Собирает файл из всех загруженных чанков и запускает обработку.

    Требования:
    - Все чанки должны быть загружены (uploaded_chunks == total_chunks)
    - Сессия должна быть в статусе 'active'

    После успешной сборки:
    - Файл загружается в MinIO
    - Создается запись в raw_files
    - Запускается Celery задача на парсинг
    - Временные чанки удаляются
    """
)
async def assemble_file(session_id: str):
    """
    Собрать файл из всех чанков и начать обработку.
    """
    service = ChunkedUploadService()
    result = await service.assemble_file(session_id)
    return result


@app.delete(
    "/upload/session/{session_id}",
    tags=["Chunked Upload"],
    summary="Удалить сессию загрузки",
    description="""
    Удаляет сессию загрузки и все связанные чанки.

    Используется для отмены загрузки или очистки после ошибок.
    """
)
async def delete_upload_session(session_id: str):
    """
    Удалить сессию и все чанки.
    """
    service = ChunkedUploadService()
    await service.delete_session(session_id)
    return {
        "status": "deleted",
        "session_id": session_id,
        "message": "Upload session deleted successfully"
    }


# ============================================
# Search Endpoints
# ============================================

@app.post(
    "/search",
    response_model=SearchResponse,
    tags=["Search"],
    summary="Поиск людей в базе данных",
    description="""
    Поиск людей по различным параметрам:
    - **name**: ФИО (можно передать как полное имя, так и частичное)
    - **phone**: Телефон
    - **email**: Email адрес
    - **person_id**: ID документа в OpenSearch
    - **page**: Номер страницы (по умолчанию 1)
    - **page_size**: Количество результатов на странице (по умолчанию 10, макс. 100)

    Необходимо передать хотя бы один параметр поиска.
    """
)
async def search_people(
    request: SearchRequest,
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Поиск людей в OpenSearch с поддержкой пагинации.
    Поддерживает поиск по имени, телефону или ID.
    """
    search_service = SearchService(opensearch_client)
    count, results, page, page_size, total_pages = await search_service.search_people(request)

    return SearchResponse(
        count=count,
        results=results,
        page=page,
        page_size=page_size,
        total_pages=total_pages
    )


# ============================================
# Entity Search Endpoints (Phase 2 - Mini-ELT)
# ============================================

@app.get(
    "/search/entities",
    tags=["Entities"],
    summary="Поиск уникальных сущностей (дедуплицированный)",
    description="""
    Поиск уникальных людей в индексе entities (без дублей).

    В отличие от /search, который ищет в parsed_files (с дублями),
    этот endpoint ищет в entities индексе где каждый человек представлен один раз.

    Параметры:
    - **query**: Поисковый запрос (имя, email, телефон)
    - **entity_type**: Тип сущности (по умолчанию "person")
    - **limit**: Количество результатов (макс 100)
    - **offset**: Смещение для пагинации
    """
)
async def search_entities(
    query: str,
    entity_type: str = "person",
    limit: int = 20,
    offset: int = 0,
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Поиск уникальных сущностей (дедуплицированный поиск)
    """
    if limit > 100:
        raise HTTPException(status_code=400, detail="limit не может быть больше 100")

    entity_service = EntityService(opensearch_client)
    results = await entity_service.search_entities(query, entity_type, limit, offset)

    return results


@app.post(
    "/search/unified",
    tags=["Search"],
    summary="🔍 Умный поиск с fallback (entities + parsed_files)",
    description="""
    **НОВЫЙ ENDPOINT** - Поиск с перестраховкой и fallback механизмом.

    ## Как это работает:

    1. **Сначала ищем в entities** (дедуплицированные данные, основной индекс)
    2. **Если нашли мало (<3) или не нашли** → автоматически ищем в **parsed_files** (все записи без дедупликации)
    3. Можно **принудительно включить** поиск в parsed_files через `include_raw=true`

    ## Зачем это нужно?

    - ✅ **Перестраховка**: если entity не смогла смерджиться, найдем в parsed_files
    - ✅ **Полнота данных**: даже если в entities нет, найдем в сырых данных
    - ✅ **Поиск по любым полям**: email, phone, name работают в обоих индексах
    - ✅ **Telegram Bot приоритет**: вся информация отображается корректно

    ## Параметры:

    - **phone**: Поиск по телефону (поддерживает разные форматы: 89001234567, +79001234567)
    - **email**: Поиск по email
    - **name**: Поиск по имени/фамилии
    - **person_id**: Поиск по ID
    - **include_raw**: Принудительно включить поиск в parsed_files (по умолчанию false)
    - **fallback_threshold**: Порог для fallback (по умолчанию 3)

    ## Результат:

    ```json
    {
        "entities": {
            "total": 1,
            "results": [...],
            "page": 1,
            "page_size": 20,
            "total_pages": 1
        },
        "parsed_files": {  // Опционально, если был fallback
            "total": 5,
            "results": [...],
            "page": 1,
            "page_size": 20,
            "total_pages": 1
        },
        "source": "both" | "entities" | "parsed_files_only" | "none"
    }
    ```

    ## Примеры:

    ### Поиск по телефону:
    ```bash
    POST /search/unified
    {
        "phone": "+79001234567"
    }
    ```

    ### Поиск по email с принудительным fallback:
    ```bash
    POST /search/unified
    {
        "email": "ivan@mail.ru",
        "include_raw": true
    }
    ```

    ### Поиск по имени:
    ```bash
    POST /search/unified
    {
        "name": "Иванов Иван"
    }
    ```
    """
)
async def search_unified(
    phone: str = None,
    email: str = None,
    name: str = None,
    person_id: str = None,
    include_raw: bool = False,
    fallback_threshold: int = 3,
    page: int = 1,
    page_size: int = 20,
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Умный поиск с fallback от entities к parsed_files.

    Приоритет для Telegram бота - вся информация отображается корректно.
    """
    # Создаем SearchRequest
    request = SearchRequest(
        phone=phone,
        email=email,
        name=name,
        person_id=person_id,
        page=page,
        page_size=page_size
    )

    # Используем UnifiedSearchService
    unified_service = UnifiedSearchService(opensearch_client)
    result = await unified_service.search_unified(
        request=request,
        include_raw=include_raw,
        fallback_threshold=fallback_threshold
    )

    return result


@app.get(
    "/search/dynamic",
    tags=["Search"],
    summary="Поиск с динамическими entities",
    description="""
    Умный поиск который ВСЕГДА возвращает данные в формате entity.

    Логика работы:
    1. Сначала ищет в индексе entities (реальные сущности)
    2. Если не найдено - ищет в parsed_files
    3. Группирует записи из parsed_files по идентификаторам (phone, email, snils, ipn)
    4. Создает "динамические entities" на лету
    5. Возвращает единый формат entity с флагом is_dynamic_entity: true/false

    **Параметры поиска:**
    - **phone**: Номер телефона
    - **email**: Email адрес
    - **name**: ФИО (точный поиск, порядок слов не важен)
    - **person_id**: entity_id для точного поиска
    - **address**: Адрес (ищет только в parsed_files, НЕ в entities)

    **Дополнительные параметры:**
    - **max_results**: Максимум записей из parsed_files для группировки (по умолчанию 100)
    - **page**: Номер страницы (по умолчанию 1)
    - **page_size**: Размер страницы (по умолчанию 10)

    **Отличие от /search/unified:**
    - /search/unified - показывает сырые записи из parsed_files если нет entity
    - /search/dynamic - всегда группирует и создает entity-подобные объекты
    """
)
async def search_dynamic(
    phone: str = None,
    email: str = None,
    name: str = None,
    person_id: str = None,
    address: str = None,
    snils: str = None,
    ipn: str = None,
    birthday: str = None,
    birthday_from: str = None,
    birthday_to: str = None,
    passport: str = None,
    gender: str = None,
    city: str = None,
    telegram_username: str = None,
    vin: str = None,
    license_plate: str = None,
    page: int = 1,
    page_size: int = 10,
    max_results: int = 100,
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Поиск с динамическим созданием entities из parsed_files
    """
    request = SearchRequest(
        phone=phone,
        email=email,
        name=name,
        person_id=person_id,
        address=address,
        snils=snils,
        ipn=ipn,
        birthday=birthday,
        birthday_from=birthday_from,
        birthday_to=birthday_to,
        passport=passport,
        gender=gender,
        city=city,
        telegram_username=telegram_username,
        vin=vin,
        license_plate=license_plate,
        page=page,
        page_size=page_size
    )

    unified_service = UnifiedSearchService(opensearch_client)
    result = await unified_service.search_with_dynamic_entities(
        request=request,
        max_results=max_results
    )

    return result


@app.get(
    "/entities/stats",
    tags=["Entities"],
    summary="Статистика по сущностям",
    description="""
    Получить статистику по индексу entities:
    - Общее количество уникальных сущностей
    - Среднее количество источников на сущность
    - Максимальное количество источников
    - Распределение по типам сущностей
    """
)
async def get_entity_stats(
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Получить статистику по entities индексу
    """
    entity_service = EntityService(opensearch_client)
    stats = await entity_service.get_entity_stats()

    return stats


@app.get(
    "/entities/by/{field}/{value}",
    tags=["Entities"],
    summary="Поиск по конкретному полю",
    description="""
    Точный поиск сущностей по конкретному полю.

    Поддерживаемые поля:
    - **email**: Поиск по email (точное совпадение)
    - **phone**: Поиск по телефону (точное совпадение)
    - **first_name**: Поиск по имени
    - **last_name**: Поиск по фамилии

    Примеры:
    - /entities/by/email/ivan@mail.ru
    - /entities/by/phone/+79001234567
    """
)
async def search_entity_by_field(
    field: str,
    value: str,
    entity_type: str = "person",
    limit: int = 20,
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Точный поиск по конкретному полю
    """
    allowed_fields = ["email", "phone", "first_name", "last_name", "middle_name"]
    if field not in allowed_fields:
        raise HTTPException(
            status_code=400,
            detail=f"Поле '{field}' не поддерживается. Доступные: {allowed_fields}"
        )

    entity_service = EntityService(opensearch_client)
    results = await entity_service.search_by_field(field, value, entity_type, limit)

    return {
        "field": field,
        "value": value,
        "count": len(results),
        "results": results
    }


@app.get(
    "/entities/{entity_id}",
    tags=["Entities"],
    summary="Получить сущность по ID",
    description="""
    Получение информации о конкретной сущности по её ID.

    ID сущности - это SHA1 хеш от email/phone/name.
    Возвращает полную информацию включая список всех источников (source_files).
    """
)
async def get_entity(
    entity_id: str,
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Получить сущность по ID с историей источников
    """
    entity_service = EntityService(opensearch_client)
    entity = await entity_service.get_entity(entity_id)

    if not entity:
        raise HTTPException(status_code=404, detail=f"Entity с ID {entity_id} не найдена")

    return entity


@app.get(
    "/entities/{entity_id}/sources",
    tags=["Entities"],
    summary="Получить источники entity из PostgreSQL",
    description="""
    Получить все файлы-источники, из которых была извлечена эта сущность.

    Возвращает список файлов с метаданными:
    - Имя файла
    - Дата загрузки
    - Размер файла
    - Номер строки где была найдена сущность
    - S3 информация для скачивания
    """
)
async def get_entity_sources(entity_id: str):
    """
    Получить все источники entity из PostgreSQL source_tracking через Parser API
    """
    import httpx

    # Формируем URL Parser API
    parser_api_url = f"{settings.parser_url}/entities/{entity_id}/sources"

    logger.info(f"[GATEWAY] Requesting entity sources from Parser: {parser_api_url}")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(parser_api_url)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Источники для entity {entity_id} не найдены")
        logger.error(f"Parser HTTP error for entity {entity_id}: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при получении источников из Parser")
    except httpx.RequestError as e:
        logger.error(f"Parser connection error for entity {entity_id}: {e}")
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


@app.get(
    "/entities/merged",
    tags=["Entities"],
    summary="Получить список смерженных записей (для отчетности)",
    description="""
    Возвращает entities, которые были смержены из 2+ источников.

    **Пример использования:**
    Показать, что система мерджинга работает - когда один и тот же человек
    был найден в разных файлах (например, Дима с телефоном в одном файле,
    и Дима с датой рождения и номером машины в другом файле).

    **Параметры:**
    - **limit**: Количество merged entities (по умолчанию 100, макс 1000)
    - **offset**: Смещение для пагинации

    **Что возвращается:**
    - entity_id: ID смерженной сущности
    - source_count: Количество файлов-источников
    - first_seen: Когда впервые обнаружена
    - last_merged: Когда последний раз добавлен новый источник
    - sources: Список всех файлов с извлеченными полями

    **Пример ответа:**
    ```json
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
              "extracted_fields": {"first_name": "Дима", "birthday": "1990-05-20", "additional_data": {"машина": "BMW X5"}},
              "tracked_at": "2025-01-05T15:00:00"
            }
          ]
        }
      ]
    }
    ```

    **Для чего это нужно:**
    - Отчетность о работе системы мерджинга
    - Демонстрация объединения данных из разных источников
    - Мониторинг качества дедупликации
    """
)
async def get_merged_entities(
    limit: int = 100,
    offset: int = 0
):
    """
    Получить список entities, смерженных из нескольких источников
    """
    import httpx

    if limit > 1000:
        raise HTTPException(status_code=400, detail="limit не может быть больше 1000")

    # Формируем URL Parser API
    parser_api_url = f"{settings.parser_url}/entities/merged"

    logger.info(f"[GATEWAY] Requesting merged entities from Parser: {parser_api_url}")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                parser_api_url,
                params={"limit": limit, "offset": offset}
            )
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as e:
        logger.error(f"Parser HTTP error for merged entities: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при получении merged entities из Parser")
    except httpx.RequestError as e:
        logger.error(f"Parser connection error for merged entities: {e}")
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


# ============================================
# Manual Entity Creation Endpoints
# ============================================

@app.post(
    "/entities/manual",
    response_model=CreateEntityResponse,
    tags=["Entities"],
    summary="Создать entity вручную",
    description="""
    Мануальное создание сущности (entity) в индексе entities.

    **Особенности:**
    - Автоматическая генерация entity_id (SHA1 hash) по тому же алгоритму, что и при парсинге файлов
    - Автоматическое объединение (merge) с существующей сущностью если она уже есть
    - Нормализация телефона к формату +7XXXXXXXXXX
    - Нормализация email к lowercase
    - Поддержка дополнительных полей в additional_data
    - Мгновенная доступность для поиска (refresh=True)

    **Требования:**
    - Необходимо указать хотя бы один идентификатор: телефон, email или имя+фамилию

    **Приоритет генерации ID:**
    1. Phone (самый стабильный идентификатор)
    2. Email (хороший идентификатор)
    3. Full Name (может быть не уникальным)

    **Примеры использования:**

    1. Создание нового пользователя с телефоном:
    ```json
    {
      "first_name": "Иван",
      "last_name": "Иванов",
      "phone": "+79001234567",
      "age": 35,
      "additional_data": {
        "occupation": "Программист"
      }
    }
    ```

    2. Добавление данных к существующему пользователю:
    ```json
    {
      "phone": "+79001234567",
      "additional_data": {
        "car": "BMW X5",
        "passport": "1234 567890"
      },
      "source_description": "Данные из другой базы"
    }
    ```

    **Что происходит:**
    - Если entity с таким ID не существует → создается новая
    - Если entity уже существует → данные объединяются (merge)
    - В обоих случаях entity сразу доступна для поиска через телеграм-бот
    """
)
async def create_manual_entity(
    request: CreateEntityRequest,
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Создать entity вручную в индексе entities
    """
    try:
        # Convert Pydantic model to dict
        data = request.model_dump(exclude_none=True, exclude={"source_description"})
        source_description = request.source_description or "Добавлено вручную"

        # Create entity using service
        service = ManualEntityService(opensearch_client, settings.parser_url)
        result = await service.create_entity(data, source_description)

        # Track source in PostgreSQL (best effort - don't fail if it doesn't work)
        # await service.track_manual_entity_source(
        #     result["entity_id"],
        #     data,
        #     source_description
        # )

        return CreateEntityResponse(**result)

    except ValueError as e:
        logger.error(f"[MANUAL_ENTITY] Validation error: {e}")
        raise HTTPException(status_code=400, detail="Invalid entity data.")
    except Exception as e:
        logger.error(f"[MANUAL_ENTITY] Error creating entity: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Ошибка при создании entity")


# ============================================
# Dataset Endpoints (Multi-File Linking)
# ============================================

@app.post(
    "/datasets/upload",
    tags=["Datasets"],
    summary="Загрузить несколько файлов как датасет",
    description="""
    Загружает несколько файлов, объединённых общим ID-полем (например client_id).

    Файлы группируются в датасет. После парсинга всех файлов система:
    1. Автоматически определяет linking column (общее ID-поле)
    2. Объединяет записи из разных файлов по linking_id
    3. Создаёт entity из объединённых данных

    **Параметры:**
    - **dataset_name**: Название датасета (обязательно)
    - **description**: Описание (опционально)
    - **linking_column**: Название linking column (опционально, авто-детекция если не указано)
    - **files**: Файлы для загрузки (минимум 2)
    """
)
async def upload_dataset(
    request: Request,
    files: List[UploadFile] = File(...),
):
    """Upload multiple files as a linked dataset"""
    import httpx
    from fastapi import Form

    # Parse form data
    form = await request.form()
    dataset_name = form.get("dataset_name", "Unnamed Dataset")
    description = form.get("description")
    linking_column = form.get("linking_column")

    if len(files) < 2:
        raise HTTPException(status_code=400, detail="Датасет должен содержать минимум 2 файла")

    try:
        async with httpx.AsyncClient(timeout=settings.parser_timeout_seconds) as client:
            # 1. Create dataset via parser
            create_resp = await client.post(
                f"{settings.parser_url}/datasets",
                json={
                    "dataset_name": str(dataset_name),
                    "description": str(description) if description else None,
                    "linking_column": str(linking_column) if linking_column else None,
                }
            )
            create_resp.raise_for_status()
            dataset_data = create_resp.json()
            dataset_id = dataset_data["dataset_id"]

            # 2. Upload each file to parser and add to dataset
            file_results = []
            for idx, file in enumerate(files):
                if not file.filename:
                    continue

                # Send file to parser
                file_content = await file.read()
                resp = await client.post(
                    f"{settings.parser_url}/datasets/{dataset_id}/files",
                    files={"file": (file.filename, file_content, file.content_type or "application/octet-stream")},
                    data={"upload_order": str(idx), "file_role": "primary" if idx == 0 else "secondary"},
                )
                resp.raise_for_status()
                file_results.append(resp.json())

            return {
                "status": "success",
                "dataset_id": dataset_id,
                "dataset_name": str(dataset_name),
                "files": file_results,
                "message": f"Dataset created with {len(file_results)} files. Parsing started.",
            }

    except httpx.HTTPStatusError as e:
        logger.error(f"Parser HTTP error during dataset upload: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при создании датасета")
    except httpx.RequestError as e:
        logger.error(f"Parser connection error during dataset upload: {e}")
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


@app.post(
    "/datasets/upload-from-server",
    tags=["Datasets"],
    summary="Создать датасет из файлов уже загруженных в MinIO",
    description="""
    Создаёт датасет из файлов, которые уже находятся в MinIO (загружены через
    server filesystem upload). Не требует повторной загрузки файлов.

    **Параметры:**
    - **dataset_name**: Название датасета (обязательно)
    - **description**: Описание (опционально)
    - **linking_column**: Linking column (опционально, авто-детекция)
    - **s3_files**: Список файлов [{s3_key, filename, user_id}] (минимум 2)
    """
)
async def upload_dataset_from_server(body: dict):
    """Create a dataset from files already uploaded to MinIO"""
    import httpx

    dataset_name = body.get("dataset_name", "Unnamed Dataset")
    description = body.get("description")
    linking_column = body.get("linking_column")
    s3_files = body.get("s3_files", [])
    # {filename: col_name} — different column names per file
    per_file_columns_by_filename: dict = body.get("per_file_columns_by_filename") or {}

    if len(s3_files) < 2:
        raise HTTPException(status_code=400, detail="Датасет должен содержать минимум 2 файла")

    try:
        async with httpx.AsyncClient(timeout=settings.parser_timeout_seconds) as client:
            # 1. Create dataset in parser
            create_resp = await client.post(
                f"{settings.parser_url}/datasets",
                json={
                    "dataset_name": str(dataset_name),
                    "description": str(description) if description else None,
                    "linking_column": str(linking_column) if linking_column else None,
                }
            )
            create_resp.raise_for_status()
            dataset_id = create_resp.json()["dataset_id"]

            # 2. Register each file (already in MinIO) with the dataset
            file_results = []
            for idx, s3_file in enumerate(s3_files):
                resp = await client.post(
                    f"{settings.parser_url}/datasets/{dataset_id}/files-from-s3",
                    json={
                        "s3_key": s3_file["s3_key"],
                        "filename": s3_file["filename"],
                        "user_id": s3_file.get("user_id"),
                        "upload_order": idx,
                        "file_role": "primary" if idx == 0 else "secondary",
                    }
                )
                resp.raise_for_status()
                file_results.append(resp.json())

            # 3. If per-file linking columns specified, confirm them immediately.
            #    The actual merge waits until all files finish parsing (callback in parse_file_task).
            if per_file_columns_by_filename:
                per_file_cols_mapped: dict = {}
                canonical_col: str = linking_column or ""
                for s3_file, result in zip(s3_files, file_results):
                    fname = s3_file["filename"]
                    raw_file_id = result.get("raw_file_id")
                    if fname in per_file_columns_by_filename and raw_file_id:
                        col_name = per_file_columns_by_filename[fname]
                        per_file_cols_mapped[raw_file_id] = col_name
                        if not canonical_col:
                            canonical_col = col_name

                if per_file_cols_mapped:
                    global_col = linking_column or f"additional:{canonical_col}"
                    try:
                        confirm_resp = await client.post(
                            f"{settings.parser_url}/datasets/{dataset_id}/confirm",
                            json={
                                "linking_column_name": global_col,
                                "per_file_columns": per_file_cols_mapped,
                            },
                        )
                        confirm_resp.raise_for_status()
                        logger.info(
                            f"[DATASETS] Per-file linking columns confirmed for dataset {dataset_id}: "
                            f"{per_file_cols_mapped}"
                        )
                    except Exception as e:
                        logger.warning(
                            f"[DATASETS] Could not pre-confirm per-file columns for dataset {dataset_id}: {e}"
                        )

            return {
                "status": "success",
                "dataset_id": dataset_id,
                "dataset_name": str(dataset_name),
                "files": file_results,
                "message": f"Dataset created with {len(file_results)} files. Parsing started.",
            }

    except httpx.HTTPStatusError as e:
        logger.error(f"Parser HTTP error during server dataset upload: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при создании датасета")
    except httpx.RequestError as e:
        logger.error(f"Parser connection error during server dataset upload: {e}")
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


@app.get(
    "/datasets",
    tags=["Datasets"],
    summary="Список датасетов",
)
async def list_datasets(
    limit: int = 100,
    offset: int = 0,
):
    """Get list of all datasets"""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{settings.parser_url}/datasets",
                params={"limit": limit, "offset": offset},
            )
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        logger.error(f"Parser HTTP error listing datasets: {e}")
        raise HTTPException(status_code=502, detail="Ошибка при получении списка датасетов")
    except httpx.RequestError as e:
        logger.error(f"Parser connection error listing datasets: {e}")
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


@app.get(
    "/datasets/{dataset_id}",
    tags=["Datasets"],
    summary="Получить информацию о датасете",
)
async def get_dataset(dataset_id: str):
    """Get dataset details including files and linking column info"""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{settings.parser_url}/datasets/{dataset_id}")
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        raise HTTPException(status_code=502, detail="Ошибка при получении датасета")
    except httpx.RequestError as e:
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


@app.post(
    "/datasets/{dataset_id}/add-file",
    tags=["Datasets"],
    summary="Добавить файл в существующий датасет",
)
async def add_file_to_dataset(
    dataset_id: str,
    file: UploadFile = File(...),
):
    """Add a single file to an existing dataset"""
    import httpx

    if not file.filename:
        raise HTTPException(status_code=400, detail="Имя файла отсутствует")

    try:
        file_content = await file.read()
        async with httpx.AsyncClient(timeout=settings.parser_timeout_seconds) as client:
            resp = await client.post(
                f"{settings.parser_url}/datasets/{dataset_id}/files",
                files={"file": (file.filename, file_content, file.content_type or "application/octet-stream")},
                data={"file_role": "secondary"},
            )
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        raise HTTPException(status_code=502, detail="Ошибка при добавлении файла в датасет")
    except httpx.RequestError as e:
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


@app.get(
    "/datasets/{dataset_id}/columns",
    tags=["Datasets"],
    summary="Получить колонки каждого файла в датасете",
)
async def get_dataset_columns(dataset_id: str):
    """Get columns available in each file of the dataset"""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(f"{settings.parser_url}/datasets/{dataset_id}/columns")
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        raise HTTPException(status_code=502, detail="Ошибка при получении колонок датасета")
    except httpx.RequestError as e:
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


@app.post(
    "/datasets/{dataset_id}/confirm",
    tags=["Datasets"],
    summary="Подтвердить или изменить linking column и запустить merge",
)
async def confirm_dataset_linking(
    dataset_id: str,
    request: Request,
):
    """Confirm or change the linking column, then trigger merge"""
    import httpx

    try:
        # Parse JSON body
        body = await request.json() if request.headers.get("content-type") == "application/json" else {}
        linking_column_name = body.get("linking_column_name")
        per_file_columns = body.get("per_file_columns")

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{settings.parser_url}/datasets/{dataset_id}/confirm",
                json={
                    "linking_column_name": linking_column_name,
                    "per_file_columns": per_file_columns,
                },
            )
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        logger.error(f"Parser HTTP error confirming dataset linking: {e.response.text if hasattr(e.response, 'text') else e}")
        raise HTTPException(status_code=502, detail="Ошибка при подтверждении linking column")
    except httpx.RequestError as e:
        logger.error(f"Parser connection error confirming dataset linking: {e}")
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


@app.post(
    "/datasets/{dataset_id}/merge",
    tags=["Datasets"],
    summary="Ручной перезапуск merge для датасета",
)
async def merge_dataset(dataset_id: str):
    """Manually re-trigger merge for a dataset"""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{settings.parser_url}/datasets/{dataset_id}/merge")
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        raise HTTPException(status_code=502, detail="Ошибка при запуске merge")
    except httpx.RequestError as e:
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


@app.get(
    "/datasets/{dataset_id}/entities",
    tags=["Datasets"],
    summary="Entities созданные из датасета",
)
async def get_dataset_entities(
    dataset_id: str,
    limit: int = 100,
    offset: int = 0,
):
    """Get entities created from a specific dataset"""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{settings.parser_url}/datasets/{dataset_id}/entities",
                params={"limit": limit, "offset": offset},
            )
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Датасет {dataset_id} не найден")
        raise HTTPException(status_code=502, detail="Ошибка при получении entities датасета")
    except httpx.RequestError as e:
        raise HTTPException(status_code=503, detail="Parser сервис временно недоступен")


# ============================================
# Testing Endpoints (для разработки и тестирования)
# ============================================

@app.get(
    "/test/random",
    tags=["Testing"],
    summary="Получить рандомные данные для тестирования",
    description="""
    Получить случайную выборку данных из OpenSearch для тестирования.

    Параметры:
    - **count**: Количество записей (макс 100)
    - **index**: Индекс для выборки (entities или parsed_files)
    - **entity_type**: Тип сущности (по умолчанию person)

    Полезно для:
    - Тестирования UI
    - Получения примеров данных
    - Разработки и отладки
    """
)
async def get_random_data(
    count: int = 10,
    index: str = "entities",
    entity_type: str = "person",
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Получить случайные данные для тестирования
    """
    if count > 100:
        raise HTTPException(status_code=400, detail="count не может быть больше 100")

    if index not in ["entities", "parsed_files", "parsed_files*"]:
        raise HTTPException(
            status_code=400,
            detail="index должен быть 'entities', 'parsed_files' или 'parsed_files*'"
        )

    entity_service = EntityService(opensearch_client)
    results = await entity_service.get_random_entities(count, entity_type, index)

    return {
        "count": len(results),
        "index": index,
        "results": results
    }


@app.get(
    "/test/sample",
    tags=["Testing"],
    summary="Получить образцы данных с определенными полями",
    description="""
    Получить образцы данных, соответствующие определенным критериям.

    Параметры:
    - **with_email**: Только записи с email
    - **with_phone**: Только записи с телефоном
    - **with_full_name**: Только записи с полным ФИО
    - **limit**: Количество записей (макс 100)
    - **index**: Индекс для выборки

    Примеры использования:
    - Получить 10 записей с email и телефоном для теста авторизации
    - Получить записи с полным ФИО для теста поиска по имени
    """
)
async def get_sample_data(
    with_email: bool = True,
    with_phone: bool = True,
    with_full_name: bool = True,
    limit: int = 10,
    index: str = "entities",
    opensearch_client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Получить образцы данных с определенными критериями
    """
    if limit > 100:
        raise HTTPException(status_code=400, detail="limit не может быть больше 100")

    if index not in ["entities", "parsed_files", "parsed_files*"]:
        raise HTTPException(
            status_code=400,
            detail="index должен быть 'entities', 'parsed_files' или 'parsed_files*'"
        )

    entity_service = EntityService(opensearch_client)
    results = await entity_service.get_sample_data(
        with_email, with_phone, with_full_name, limit, index
    )

    return {
        "count": len(results),
        "criteria": {"with_email": with_email, "with_phone": with_phone, "with_full_name": with_full_name},
        "index": index,
        "results": results
    }


# ============================================
# Startup/Shutdown Events
# ============================================

@app.on_event("startup")
async def startup_event():
    """Application startup tasks"""
    logger.info("=" * 50)
    logger.info("Starting K101 API Gateway")
    logger.info(f"Parser URL: {settings.parser_url}")
    logger.info(f"OpenSearch: {settings.opensearch_host}:{settings.opensearch_port}")
    logger.info(f"Max file size: {settings.max_file_size_mb}MB")
    logger.info("=" * 50)


@app.on_event("shutdown")
async def shutdown_event():
    """Application shutdown tasks"""
    logger.info("Shutting down K101 API Gateway")

    # Close OpenSearch connection
    try:
        client = get_opensearch_client()
        await client.close()
        logger.info("OpenSearch client closed")
    except Exception as e:
        logger.error(f"Error closing OpenSearch client: {e}")
