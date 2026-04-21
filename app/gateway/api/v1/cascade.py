"""
Gateway API endpoints for Cascade Search

Эндпоинты для каскадного поиска без аутентификации (для внутренних интеграций).
"""

import logging
from typing import List
from fastapi import APIRouter, HTTPException, Depends
from opensearchpy import AsyncOpenSearch
from models_cascade import (
    CascadeSearchRequest,
    CascadeSearchResponse,
    CascadeSearchResult
)
from services.cascade_search_service import CascadeSearchService
from config import settings

logger = logging.getLogger(__name__)

router = APIRouter()


def get_opensearch_client() -> AsyncOpenSearch:
    """Dependency для получения OpenSearch клиента"""
    params = {
        "hosts": [{"host": settings.opensearch_host, "port": settings.opensearch_port}],
        "use_ssl": settings.opensearch_use_ssl,
        "verify_certs": settings.opensearch_verify_certs,
        "timeout": 60,
    }
    if settings.opensearch_user and settings.opensearch_password:
        params["http_auth"] = (settings.opensearch_user, settings.opensearch_password)
    return AsyncOpenSearch(**params)


@router.post("/search", response_model=CascadeSearchResponse)
async def cascade_search(
    request: CascadeSearchRequest,
    client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Cascade Search - каскадный поиск с автоматической группировкой данных.

    Алгоритм:
    1. Начальный поиск по запросу (phone/email/name/person_id)
    2. Извлечение всех идентификаторов из найденных записей
    3. Итеративный поиск по новым идентификаторам (каскад)
    4. Объединение всех результатов в единое досье

    Режимы:
    - quick: 2-3 уровня, ~30 сек (по умолчанию)
    - full: до насыщения, до 2 мин

    Args:
        request: Параметры каскадного поиска
        client: OpenSearch клиент (dependency)

    Returns:
        CascadeSearchResponse с объединенным досье

    Example request:
        {
            "phone": "+79001234567",
            "cascade_mode": "quick",
            "link_fields": ["phone", "email", "snils", "ipn"]
        }

    Example response:
        {
            "success": true,
            "result": {
                "entity": {
                    "emails": ["ivan@mail.ru", "ivan@gmail.com"],
                    "phones": ["+79001234567", "+79009999999"],
                    ...
                },
                "total_records_found": 5,
                "cascade_depth_reached": 2,
                ...
            }
        }
    """
    try:
        logger.info(
            f"[CASCADE API] Request: mode={request.cascade_mode}, "
            f"phone={request.phone}, email={request.email}, name={request.name}, address={request.address}"
        )

        cascade_service = CascadeSearchService(client)

        # Weak-only search (name, address, birthday, city, passport) → multi-entity mode
        if CascadeSearchService._is_weak_only_search(request):
            logger.info("[CASCADE API] Weak-only search → multi-entity mode")
            results, total_ent = await cascade_service.cascade_search_multi(request)
            logger.info(f"[CASCADE API] Multi-entity: {len(results)} on page, {total_ent} total")
            return CascadeSearchResponse(
                success=True,
                results=results,
                total_entities=total_ent,
                message=f"Multi-entity cascade: {total_ent} persons found"
            )

        # Vehicle-only search (vin/license_plate without person identifiers) → multi-entity mode
        # Returns all people ever associated with this vehicle
        if CascadeSearchService._is_vehicle_only_search(request):
            logger.info("[CASCADE API] Vehicle-only search → multi-entity mode (all linked persons)")
            results, total_ent = await cascade_service.cascade_search_multi(request)
            logger.info(f"[CASCADE API] Vehicle search: {len(results)} on page, {total_ent} total persons")
            return CascadeSearchResponse(
                success=True,
                results=results,
                total_entities=total_ent,
                message=f"Vehicle search: {total_ent} persons found"
            )

        # Strong identifier present → single-entity cascade (existing behavior)
        result: CascadeSearchResult = await cascade_service.cascade_search(request)

        logger.info(
            f"[CASCADE API] Success: {result.total_records_found} records, "
            f"depth {result.cascade_depth_reached}, {result.execution_time_ms}ms"
        )

        return CascadeSearchResponse(
            success=True,
            result=result,
            message=f"Cascade search completed: {result.total_records_found} records found"
        )

    except ValueError as e:
        logger.error(f"[CASCADE API] Validation error: {e}")
        raise HTTPException(status_code=400, detail="Invalid search parameters.")

    except Exception as e:
        logger.error(f"[CASCADE API] Error: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Cascade search failed. Please try again later."
        )

    finally:
        try:
            await client.close()
        except Exception:
            pass


@router.post("/search/preview", response_model=CascadeSearchResponse)
async def cascade_search_preview(
    request: CascadeSearchRequest,
    client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Cascade Search Preview - предпросмотр каскадного поиска (только первый уровень).

    Выполняет только начальный поиск и показывает сколько идентификаторов
    будет использовано для каскада.

    Полезно для оценки:
    - Сколько времени займет full cascade
    - Сколько будет стоить
    - Какие данные будут найдены

    Args:
        request: Параметры каскадного поиска (max_depth игнорируется, всегда 0)

    Returns:
        CascadeSearchResponse только с начальным уровнем
    """
    try:
        logger.info("[CASCADE API PREVIEW] Request preview")

        # Форсируем depth=0 для preview
        request.max_depth = 0

        cascade_service = CascadeSearchService(client)
        result: CascadeSearchResult = await cascade_service.cascade_search(request)

        # Считаем сколько идентификаторов найдено для каскада
        identifiers_for_cascade = 0
        if result.search_path:
            identifiers_for_cascade = result.search_path[0].identifiers_extracted

        logger.info(
            f"[CASCADE API PREVIEW] Preview: {result.total_records_found} records, "
            f"{identifiers_for_cascade} identifiers for cascade"
        )

        return CascadeSearchResponse(
            success=True,
            result=result,
            message=f"Preview: {identifiers_for_cascade} identifiers available for cascade"
        )

    except ValueError as e:
        logger.error(f"[CASCADE API PREVIEW] Validation error: {e}")
        raise HTTPException(status_code=400, detail="Invalid search parameters.")

    except Exception as e:
        logger.error(f"[CASCADE API PREVIEW] Error: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Cascade preview failed. Please try again later."
        )

    finally:
        try:
            await client.close()
        except Exception:
            pass


@router.post("/search/export")
async def cascade_search_export(
    request: CascadeSearchRequest,
    client: AsyncOpenSearch = Depends(get_opensearch_client)
):
    """
    Bulk export search — итерация по ВСЕМ записям через search_after,
    без каскада и без entity-мёрджа.

    Возвращает список сырых записей с полями:
    first_name, last_name, middle_name, birthday, phone, email.

    Используется web_api для генерации .docx-файла выгрузки.
    """
    from models import SearchRequest as GWSearchRequest
    from services.unified_search_service import UnifiedSearchService

    svc = UnifiedSearchService(client)

    gw_request = GWSearchRequest(
        phone=request.phone,
        email=request.email,
        name=request.name,
        birthday=getattr(request, "birthday", None),
        birthday_from=getattr(request, "birthday_from", None),
        birthday_to=getattr(request, "birthday_to", None),
        city=getattr(request, "city", None),
        address=getattr(request, "address", None),
        snils=request.snils,
        ipn=request.ipn,
        passport=getattr(request, "passport", None),
        gender=getattr(request, "gender", None),
        telegram_username=getattr(request, "telegram_username", None),
        driver_license=getattr(request, "driver_license", None),
        vin=getattr(request, "vin", None),
        license_plate=getattr(request, "license_plate", None),
        page=1,
        page_size=1,
    )

    try:
        total, records = await svc.search_all_raw(gw_request)
        logger.info(f"[EXPORT] Done: {len(records)} records fetched (total={total})")
        return {"success": True, "total": total, "records": records}
    except Exception as e:
        logger.error(f"[EXPORT] Error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Export search failed.")
    finally:
        try:
            await client.close()
        except Exception:
            pass
