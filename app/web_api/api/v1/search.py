"""
Search endpoints: search by name, phone, email, person ID, dossier generation, and advanced multi-field search.
"""
import logging
import time
from decimal import Decimal
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from dependencies import get_db_session, get_current_active_user
from models import WebUser
from services import SearchService, DossierService, UserService
from services import dossier_cache
from schemas import (
    SearchResponse,
    PersonResult,
    DossierRequest,
    DossierResponse
)
from schemas.cascade import CascadeSearchRequest
from utils.validators import InputValidator
from config import settings
import httpx

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search", tags=["Search"])


@router.post(
    "/by-name",
    response_model=SearchResponse,
    summary="Search by name",
    description="Search for people by name using query parameters."
)
async def search_by_name(
    name: Optional[str] = None,
    page: int = Query(1, ge=1, description="Page number (starting from 1)"),
    page_size: int = Query(10, ge=1, le=100, description="Results per page (max 100)"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Search people by name using query parameters.

    - **name**: Full name or partial name (min 2 characters)
    - **page**: Page number (default: 1)
    - **page_size**: Results per page (default: 10, max: 100)

    Cost: 15.00 RUB per search.
    """
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Name parameter is required"
        )

    # Validate name
    is_valid, error = InputValidator.validate_name(name)
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error
        )

    user_service = UserService(db)
    search_service = SearchService()

    # Check and deduct balance
    cost = SearchService.get_search_cost("search_name")
    can_proceed, error, request_id, was_free, free_remaining = await user_service.check_and_deduct_balance(
        user_id=current_user.id,
        cost=cost,
        request_type="search_name",
        search_query=name
    )

    if not can_proceed:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=error
        )

    try:
        # Perform search
        gateway_response = await search_service.search_by_name(
            name=name.strip(),
            page=page,
            page_size=page_size
        )

        # Format results
        results = search_service.format_search_results(gateway_response)

        logger.info(f"Search by name completed for user {current_user.username}: {len(results)} results")

        response = SearchResponse(
            total=gateway_response.get("count", 0),
            results=[PersonResult(**result) for result in results],
            page=gateway_response.get("page", 1),
            page_size=gateway_response.get("page_size", 10),
            total_pages=gateway_response.get("total_pages", 1),
            cost=0.0 if was_free else float(cost),
            free_request_used=was_free,
            free_requests_remaining=free_remaining,
            message="Search completed successfully (free request used)" if was_free else "Search completed successfully"
        )

        # Save result snapshot
        if request_id:
            try:
                await user_service.update_request_snapshot(
                    request_id=request_id,
                    results_count=len(results),
                    result_snapshot=response.model_dump()
                )
            except Exception as snap_err:
                logger.warning(f"Failed to save result snapshot for request {request_id}: {snap_err}")

        return response

    except httpx.HTTPError as e:
        logger.error(f"Gateway search error: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Search service temporarily unavailable"
        )


@router.post(
    "/by-address",
    response_model=SearchResponse,
    summary="Search by address",
    description="Search for people by address using query parameters."
)
async def search_by_address(
    address: Optional[str] = None,
    page: int = Query(1, ge=1, description="Page number (starting from 1)"),
    page_size: int = Query(10, ge=1, le=100, description="Results per page (max 100)"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Search people by address using query parameters.

    - **address**: Full or partial address (min 3 characters)
    - **page**: Page number (default: 1)
    - **page_size**: Results per page (default: 10, max: 100)

    Cost: 10.00 RUB per search.
    """
    if not address:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Address parameter is required"
        )

    # Validate address (basic length check)
    if len(address.strip()) < 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Address must be at least 3 characters long"
        )

    user_service = UserService(db)
    search_service = SearchService()

    # Check and deduct balance
    cost = SearchService.get_search_cost("search_address")
    can_proceed, error, request_id, was_free, free_remaining = await user_service.check_and_deduct_balance(
        user_id=current_user.id,
        cost=cost,
        request_type="search_address",
        search_query=address
    )

    if not can_proceed:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=error
        )

    try:
        # Perform search
        gateway_response = await search_service.search_by_address(
            address=address.strip(),
            page=page,
            page_size=page_size
        )

        # Format results
        results = search_service.format_search_results(gateway_response)

        logger.info(f"Search by address completed for user {current_user.username}: {len(results)} results")

        response = SearchResponse(
            total=gateway_response.get("count", 0),
            results=[PersonResult(**result) for result in results],
            page=gateway_response.get("page", 1),
            page_size=gateway_response.get("page_size", 10),
            total_pages=gateway_response.get("total_pages", 1),
            cost=0.0 if was_free else float(cost),
            free_request_used=was_free,
            free_requests_remaining=free_remaining,
            message="Search completed successfully (free request used)" if was_free else "Search completed successfully"
        )

        # Save result snapshot
        if request_id:
            try:
                await user_service.update_request_snapshot(
                    request_id=request_id,
                    results_count=len(results),
                    result_snapshot=response.model_dump()
                )
            except Exception as snap_err:
                logger.warning(f"Failed to save result snapshot for request {request_id}: {snap_err}")

        return response

    except httpx.HTTPError as e:
        logger.error(f"Gateway search error: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Search service temporarily unavailable"
        )


@router.post(
    "/dossier",
    response_model=DossierResponse,
    summary="Generate person dossier",
    description="Generate detailed AI-powered dossier for a person using their ID."
)
async def generate_dossier(
    dossier_request: DossierRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Generate detailed person dossier using AI.

    - **person_id**: Person ID (SHA1 hash)

    Cost: 15.00 RUB per dossier.

    This endpoint:
    1. Fetches person data by ID
    2. Generates AI-powered analysis and summary
    3. Returns formatted dossier text
    """
    user_service = UserService(db)
    search_service = SearchService()
    dossier_service = DossierService()

    # Check and deduct balance
    cost = DossierService.get_dossier_cost()
    can_proceed, error, request_id, was_free, free_remaining = await user_service.check_and_deduct_balance(
        user_id=current_user.id,
        cost=cost,
        request_type="dossier",
        search_query=dossier_request.person_id
    )

    if not can_proceed:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=error
        )

    try:
        # Get full person data using cascade search for complete merged data
        cascade_url = f"{settings.gateway_url}/cascade/search"
        person_data = None

        try:
            async with httpx.AsyncClient(timeout=60.0) as cascade_client:
                cascade_resp = await cascade_client.post(
                    cascade_url,
                    json={"person_id": dossier_request.person_id, "cascade_mode": "quick"}
                )
                cascade_resp.raise_for_status()
                cascade_raw = cascade_resp.json()
                if cascade_raw.get("success") and cascade_raw.get("result", {}).get("entity"):
                    person_data = cascade_raw["result"]["entity"]
                    logger.info(
                        f"[DOSSIER] Cascade data: emails={len(person_data.get('emails', []))}, "
                        f"phones={len(person_data.get('phones', []))}, "
                        f"sources={person_data.get('total_sources', 0)}"
                    )
        except Exception as cascade_err:
            logger.warning(f"[DOSSIER] Cascade search failed, falling back to simple search: {cascade_err}")

        if person_data is None:
            # Fallback: simple search by person_id
            gateway_response = await search_service.search_by_person_id(
                person_id=dossier_request.person_id
            )
            results = gateway_response.get("results", [])
            if not results:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Person not found"
                )
            first_result = results[0]
            person_data = first_result.get("_source") or first_result.get("source") or first_result

        # Cache person_data for file exports (ensures source_files are preserved)
        dossier_cache.save_person_data(dossier_request.person_id, person_data)

        # Generate dossier
        start_time = time.time()
        dossier_text, generation_time = await dossier_service.generate_dossier(person_data)

        logger.info(f"Dossier generated for user {current_user.username} in {generation_time:.2f}s")

        response = DossierResponse(
            person_id=dossier_request.person_id,
            dossier=dossier_text,
            cost=0.0 if was_free else float(cost),
            free_request_used=was_free,
            free_requests_remaining=free_remaining,
            generation_time=generation_time
        )

        # Save result snapshot
        if request_id:
            try:
                name_parts = [
                    person_data.get("last_name") if person_data else None,
                    person_data.get("first_name") if person_data else None,
                    person_data.get("middle_name") if person_data else None,
                ]
                display_name = " ".join(p for p in name_parts if p)
                search_query_label = (
                    f"{display_name} ({dossier_request.person_id[:8]})"
                    if display_name else dossier_request.person_id
                )
                await user_service.update_request_snapshot(
                    request_id=request_id,
                    results_count=1,
                    result_snapshot=response.model_dump(),
                    search_query=search_query_label,
                )
            except Exception as snap_err:
                logger.warning(f"Failed to save dossier snapshot for request {request_id}: {snap_err}")

        return response

    except httpx.HTTPError as e:
        logger.error(f"Gateway error during dossier generation: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Search service temporarily unavailable"
        )
    except TimeoutError as e:
        logger.error(f"Dossier generation timeout: {e}")
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Dossier generation timed out. Please try again."
        )
    except Exception as e:
        logger.error(f"Dossier generation error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Dossier generation failed"
        )


@router.post(
    "/advanced",
    summary="Расширенный поиск по всем реквизитам",
    description=(
        "Многокритериальный поиск по ФИО, дате рождения, паспорту, телефону, email, "
        "СНИЛС, ИНН, адресу, городу, полу. "
        "Возвращает полное досье (как каскадный поиск): все телефоны, email, адреса, "
        "источники данных. Поддерживает фильтр по диапазону дат рождения."
    )
)
async def advanced_search(
    # --- Идентификаторы ---
    phone: Optional[str] = Query(None, description="Номер телефона"),
    email: Optional[str] = Query(None, description="Email адрес"),
    snils: Optional[str] = Query(None, description="СНИЛС"),
    ipn: Optional[str] = Query(None, description="ИНН"),
    driver_license: Optional[str] = Query(None, description="Водительское удостоверение"),
    person_id: Optional[str] = Query(None, description="Person ID (SHA1)"),
    vin: Optional[str] = Query(None, description="VIN-код автомобиля (17 символов, A-HJ-NPR-Z0-9)"),
    license_plate: Optional[str] = Query(None, description="Государственный номер автомобиля (А000АА77)"),
    # --- Личные данные ---
    name: Optional[str] = Query(None, description="ФИО (полностью или частично, порядок слов не важен)"),
    birthday: Optional[str] = Query(None, description="Дата рождения (YYYY-MM-DD или DD.MM.YYYY)"),
    passport: Optional[str] = Query(None, description="Серия и номер паспорта (например: '4510 123456')"),
    gender: Optional[str] = Query(None, description="Пол: male/female или рус. м/ж/мужской/женский"),
    # --- Местонахождение ---
    address: Optional[str] = Query(None, description="Адрес (полный или частичный)"),
    city: Optional[str] = Query(None, description="Город"),
    # --- Социальные ---
    telegram_username: Optional[str] = Query(None, description="Telegram username (без @, например: durov)"),
    # --- Фильтры ---
    birthday_from: Optional[str] = Query(None, description="Дата рождения ОТ (YYYY-MM-DD) — диапазонный фильтр"),
    birthday_to: Optional[str] = Query(None, description="Дата рождения ДО (YYYY-MM-DD) — диапазонный фильтр"),
    # --- Каскад ---
    cascade_mode: str = Query("quick", description="quick (быстро, 2-3 уровня) или full (до насыщения)"),
    # --- Пагинация ---
    page: int = Query(1, ge=1, description="Страница"),
    page_size: int = Query(10, ge=1, le=100, description="Результатов на странице"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Расширенный поиск по всем реквизитам с возвратом полного досье.

    Принимает любую комбинацию полей. Можно передать только ФИО+дата рождения,
    или только паспорт, или комбинацию нескольких критериев.

    **Результат** — как каскадный поиск: полная сущность с массивами всех телефонов,
    email, адресов, источников данных, метаданными.

    **Фильтры:**
    - `birthday_from` / `birthday_to` — диапазон дат рождения (оба необязательны)
    - `gender` — фильтр по полу
    - `city` — фильтр по городу

    **Стоимость:** как каскадный поиск по соответствующему типу.
    """
    # Validate: at least one criterion
    if not any([phone, email, snils, ipn, driver_license, person_id, vin, license_plate,
                name, birthday, birthday_from, birthday_to, passport, gender, city, address, telegram_username]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Укажите хотя бы один критерий поиска: "
                "phone, email, snils, ipn, driver_license, name, birthday, passport, gender, city, address, "
                "birthday_from, birthday_to, telegram_username"
            )
        )

    # Determine search type for cost calculation
    search_type = (
        "phone" if phone else
        "email" if email else
        "snils" if snils else
        "ipn" if ipn else
        "driver_license" if driver_license else
        "vin" if vin else
        "license_plate" if license_plate else
        "name" if name else
        "birthday" if (birthday or birthday_from or birthday_to) else
        "passport" if passport else
        "person_id"
    )

    user_service = UserService(db)

    # Cost: same as cascade
    from api.v1.cascade_search import calculate_cascade_cost
    cost = calculate_cascade_cost(search_type=search_type, cascade_depth=2, total_records=0)

    can_proceed, error, request_id, was_free, free_remaining = await user_service.check_and_deduct_balance(
        user_id=current_user.id,
        cost=cost,
        request_type=f"advanced_{search_type}",
        search_query=" ".join(filter(None, [name, phone, email, snils, ipn, birthday, passport, city]))
    )
    if not can_proceed:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=error)

    # Build cascade request with all fields
    gateway_request_data = {k: v for k, v in {
        "phone": phone,
        "email": email,
        "snils": snils,
        "ipn": ipn,
        "driver_license": driver_license,
        "person_id": person_id,
        "vin": vin,
        "license_plate": license_plate,
        "name": name,
        "birthday": birthday,
        "birthday_from": birthday_from,
        "birthday_to": birthday_to,
        "passport": passport,
        "gender": gender,
        "city": city,
        "address": address,
        "telegram_username": telegram_username,
        "cascade_mode": cascade_mode,
        "page": page,
        "page_size": page_size,
    }.items() if v is not None}

    gateway_request = CascadeSearchRequest(**gateway_request_data)
    gateway_url = f"{settings.gateway_url}/cascade/search"

    try:
        async with httpx.AsyncClient(timeout=150.0) as client:
            response = await client.post(
                gateway_url,
                json=gateway_request.model_dump(exclude_none=True)
            )
            response.raise_for_status()
            result = response.json()

        if not result.get("success"):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=result.get("error", "Advanced search failed")
            )

        from services.search_service import SearchService as SS
        from utils.age_calculator import calculate_age_from_birthdays
        search_query_str = " ".join(filter(None, [name, phone, email, snils, ipn, birthday, passport, city]))

        def _enrich_entity(cr: dict) -> None:
            """Add age, grouped_data, grouped_sources to a single cascade result dict."""
            entity = cr.get("entity", {})
            if entity.get("birthdays"):
                cr["entity"]["age"] = calculate_age_from_birthdays(entity["birthdays"])
            else:
                cr["entity"]["age"] = None
            grouped_data = SS.build_grouped_data(entity.get("additional_data"), entity.get("source_files"))
            if grouped_data is not None:
                cr["entity"]["grouped_data"] = grouped_data
            grouped_sources = SS.build_grouped_sources(entity.get("source_files"))
            if grouped_sources is not None:
                cr["entity"]["grouped_sources"] = grouped_sources

        # ── Multi-entity response (weak-only search: name, address, birthday, city, passport) ──
        if result.get("results") is not None:
            cascade_results = result["results"]
            total_entities = result.get("total_entities", len(cascade_results))
            total_pages = (total_entities + page_size - 1) // page_size if total_entities > 0 else 1

            actual_cost = calculate_cascade_cost(
                search_type=search_type,
                cascade_depth=2,
                total_records=sum(r.get("total_records_found", 0) for r in cascade_results)
            )

            for cr in cascade_results:
                _enrich_entity(cr)

            if request_id:
                try:
                    await user_service.update_request_snapshot(
                        request_id=request_id,
                        results_count=total_entities,
                        result_snapshot={"entities": cascade_results, "total_entities": total_entities},
                        search_query=search_query_str,
                        request_cost=Decimal(str(actual_cost)),
                    )
                except Exception as snap_err:
                    logger.warning(f"Failed to save multi advanced search to history: {snap_err}")

            logger.info(
                f"[ADVANCED SEARCH] User {current_user.username}: "
                f"multi-entity, page {page}/{total_pages}, {total_entities} total, cost {actual_cost} RUB"
            )

            return {
                "entities": cascade_results,
                "total_entities": total_entities,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "cost": actual_cost,
                "was_free": was_free,
                "free_requests_remaining": free_remaining,
                "message": f"Found {total_entities} people"
            }

        # ── Single-entity response (strong identifier: phone, email, snils, ipn, …) ──
        cascade_result = result["result"]

        actual_cost = calculate_cascade_cost(
            search_type=search_type,
            cascade_depth=cascade_result.get("cascade_depth_reached", 2),
            total_records=cascade_result.get("total_records_found", 0)
        )

        _enrich_entity(cascade_result)

        if request_id:
            try:
                await user_service.update_request_snapshot(
                    request_id=request_id,
                    results_count=cascade_result.get("total_records_found", 0),
                    result_snapshot=cascade_result,
                    search_query=search_query_str,
                    request_cost=Decimal(str(actual_cost)),
                )
            except Exception as snap_err:
                logger.warning(f"Failed to save advanced search to history: {snap_err}")

        logger.info(
            f"[ADVANCED SEARCH] User {current_user.username}: "
            f"{cascade_result.get('total_records_found', 0)} records, "
            f"depth {cascade_result.get('cascade_depth_reached', 0)}, "
            f"cost {actual_cost} RUB"
        )

        return {
            "entities": [cascade_result],
            "total_entities": 1,
            "cost": actual_cost,
            "was_free": was_free,
            "free_requests_remaining": free_remaining,
            "message": "Search completed successfully"
        }

    except httpx.HTTPStatusError as e:
        logger.error(f"[ADVANCED SEARCH] Gateway HTTP error: {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Gateway service error")
    except httpx.RequestError as e:
        logger.error(f"[ADVANCED SEARCH] Gateway connection error: {e}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Gateway service unavailable")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ADVANCED SEARCH] Error: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Internal server error")


@router.post(
    "/advanced/export",
    summary="Выгрузить все результаты расширенного поиска в .docx",
    description=(
        "Итерирует ВСЕ записи OpenSearch (search_after), удовлетворяющие "
        "критериям расширенного поиска, без лимита пагинации. "
        "Дедублицирует по ФИО+дата рождения. "
        "Возвращает .docx-файл с таблицей: ФИО | Email | Дата рождения | Телефон."
    ),
)
async def advanced_search_export(
    # --- Идентификаторы ---
    phone: Optional[str] = Query(None),
    email: Optional[str] = Query(None),
    snils: Optional[str] = Query(None),
    ipn: Optional[str] = Query(None),
    driver_license: Optional[str] = Query(None),
    vin: Optional[str] = Query(None),
    license_plate: Optional[str] = Query(None),
    # --- Личные данные ---
    name: Optional[str] = Query(None),
    birthday: Optional[str] = Query(None),
    passport: Optional[str] = Query(None),
    gender: Optional[str] = Query(None),
    # --- Местонахождение ---
    address: Optional[str] = Query(None),
    city: Optional[str] = Query(None),
    # --- Социальные ---
    telegram_username: Optional[str] = Query(None),
    # --- Фильтры ---
    birthday_from: Optional[str] = Query(None),
    birthday_to: Optional[str] = Query(None),
    current_user: WebUser = Depends(get_current_active_user),
):
    """
    Выгрузка всех результатов поиска в .docx-файл (компактная таблица).

    Используется для экспорта без ограничения пагинации. Не выполняет каскадный
    поиск — возвращает сырые записи из OpenSearch, дедублицированные по ФИО+ДР.

    Таймаут: 5 минут (для больших выгрузок).
    """
    import time as _time
    from fastapi.responses import Response

    if not any([phone, email, snils, ipn, driver_license, vin, license_plate,
                name, birthday, birthday_from, birthday_to, passport, gender,
                city, address, telegram_username]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Укажите хотя бы один критерий поиска"
        )

    gateway_payload = {k: v for k, v in {
        "phone": phone,
        "email": email,
        "snils": snils,
        "ipn": ipn,
        "driver_license": driver_license,
        "vin": vin,
        "license_plate": license_plate,
        "name": name,
        "birthday": birthday,
        "birthday_from": birthday_from,
        "birthday_to": birthday_to,
        "passport": passport,
        "gender": gender,
        "city": city,
        "address": address,
        "telegram_username": telegram_username,
    }.items() if v is not None}

    search_description = " ".join(filter(None, [
        name, phone, email, city, birthday, birthday_from, birthday_to
    ]))

    t0 = _time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=300.0) as client:
            response = await client.post(
                f"{settings.gateway_url}/cascade/search/export",
                json=gateway_payload,
            )
            response.raise_for_status()
            result = response.json()
    except httpx.HTTPStatusError as e:
        logger.error(f"[EXPORT] Gateway HTTP error: {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Gateway service error")
    except httpx.RequestError as e:
        logger.error(f"[EXPORT] Gateway connection error: {e}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Gateway service unavailable")

    if not result.get("success"):
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Export search failed")

    records = result.get("records", [])
    total   = result.get("total", len(records))
    elapsed = _time.monotonic() - t0

    logger.info(
        f"[EXPORT] User={current_user.username} query='{search_description}' "
        f"total={total} fetched={len(records)} time={elapsed:.1f}s"
    )

    from services.export_service import ExportService
    docx_bytes = ExportService.generate_bulk_docx(
        rows=records,
        search_description=search_description,
    )

    filename = f"export_{_time.strftime('%Y%m%d_%H%M%S')}.docx"
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
