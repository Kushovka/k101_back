"""
Vehicle Search endpoints — separate Swagger section.

Поиск по автомобильным данным (VIN, госномер) во ВСЕХ индексах.
Возвращает найденные записи вместе с данными причастных людей
(ФИО, телефоны, email, адрес и т.д.).
"""
import logging
import httpx
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db_session, get_current_active_user
from models import WebUser
from services import SearchService, UserService
from schemas import SearchResponse, PersonResult

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/vehicle", tags=["Vehicle Search"])


@router.get(
    "/by-vin",
    response_model=SearchResponse,
    summary="Search by VIN",
    description=(
        "Поиск по VIN-коду во **всех** индексах. "
        "Возвращает найденные автомобили вместе с данными владельцев/причастных лиц "
        "(ФИО, телефоны, email, адреса и т.д.)."
    )
)
async def search_by_vin(
    vin: str = Query(..., description="VIN-код (5–17 символов, A-HJ-NPR-Z0-9)"),
    page: int = Query(1, ge=1, description="Номер страницы"),
    page_size: int = Query(10, ge=1, le=100, description="Результатов на странице (макс. 100)"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Поиск по VIN-коду.

    - Ищет во **всех** индексах (`parsed_files*`), не только в vehicle-группе.
    - Вместе с данными автомобиля возвращает **всю личную информацию** владельца/причастных лиц:
      ФИО, телефоны, email, адреса, дата рождения и т.д.
    - Принимает частичный VIN (от 5 символов) и международные форматы.

    Стоимость: 10 RUB за запрос.
    """
    vin_clean = vin.strip().upper()
    if len(vin_clean) < 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="VIN должен содержать не менее 5 символов"
        )
    if len(vin_clean) > 17:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="VIN не может быть длиннее 17 символов"
        )

    user_service = UserService(db)
    search_service = SearchService()

    cost = SearchService.get_search_cost("search_phone")  # 10 RUB
    can_proceed, error, request_id, was_free, free_remaining = await user_service.check_and_deduct_balance(
        user_id=current_user.id,
        cost=cost,
        request_type="search_vin",
        search_query=vin_clean
    )
    if not can_proceed:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=error)

    try:
        gateway_response = await search_service.search_by_vin(
            vin=vin_clean,
            page=page,
            page_size=page_size
        )
        results = search_service.format_search_results(gateway_response)

        response = SearchResponse(
            total=gateway_response.get("count", 0),
            results=[PersonResult(**r) for r in results],
            page=gateway_response.get("page", page),
            page_size=gateway_response.get("page_size", page_size),
            total_pages=gateway_response.get("total_pages", 1),
            cost=0.0 if was_free else float(cost),
            free_request_used=was_free,
            free_requests_remaining=free_remaining,
            message="Поиск выполнен успешно (использован бесплатный запрос)" if was_free else "Поиск выполнен успешно"
        )

        if request_id:
            try:
                await user_service.update_request_snapshot(
                    request_id=request_id,
                    results_count=len(results),
                    result_snapshot=response.model_dump()
                )
            except Exception:
                pass

        logger.info(f"VIN search '{vin_clean}' by user {current_user.username}: {len(results)} results")
        return response

    except httpx.HTTPError as e:
        logger.error(f"Gateway VIN search error: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Сервис поиска временно недоступен"
        )


@router.get(
    "/by-plate",
    response_model=SearchResponse,
    summary="Search by license plate",
    description=(
        "Поиск по государственному номеру автомобиля во **всех** индексах. "
        "Поддерживает российские (А000АА77), казахстанские, украинские и другие CIS-форматы. "
        "Вместе с данными автомобиля возвращает данные причастных лиц."
    )
)
async def search_by_license_plate(
    plate: str = Query(..., alias="license_plate", description="Госномер автомобиля (например: А001АА77, 777ABA02)"),
    page: int = Query(1, ge=1, description="Номер страницы"),
    page_size: int = Query(10, ge=1, le=100, description="Результатов на странице (макс. 100)"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Поиск по государственному номеру автомобиля.

    - Ищет во **всех** индексах (`parsed_files*`), не только в vehicle-группе.
    - Поддерживает российские, казахстанские, украинские и другие CIS-форматы номеров.
    - Вместе с данными автомобиля возвращает **всю личную информацию** владельца/причастных лиц.

    Стоимость: 10 RUB за запрос.
    """
    plate_clean = plate.strip().upper()
    if len(plate_clean) < 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Госномер должен содержать не менее 3 символов"
        )
    if len(plate_clean) > 15:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Госномер не может быть длиннее 15 символов"
        )

    user_service = UserService(db)
    search_service = SearchService()

    cost = SearchService.get_search_cost("search_phone")  # 10 RUB
    can_proceed, error, request_id, was_free, free_remaining = await user_service.check_and_deduct_balance(
        user_id=current_user.id,
        cost=cost,
        request_type="search_license_plate",
        search_query=plate_clean
    )
    if not can_proceed:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=error)

    try:
        gateway_response = await search_service.search_by_license_plate(
            license_plate=plate_clean,
            page=page,
            page_size=page_size
        )
        results = search_service.format_search_results(gateway_response)

        response = SearchResponse(
            total=gateway_response.get("count", 0),
            results=[PersonResult(**r) for r in results],
            page=gateway_response.get("page", page),
            page_size=gateway_response.get("page_size", page_size),
            total_pages=gateway_response.get("total_pages", 1),
            cost=0.0 if was_free else float(cost),
            free_request_used=was_free,
            free_requests_remaining=free_remaining,
            message="Поиск выполнен успешно (использован бесплатный запрос)" if was_free else "Поиск выполнен успешно"
        )

        if request_id:
            try:
                await user_service.update_request_snapshot(
                    request_id=request_id,
                    results_count=len(results),
                    result_snapshot=response.model_dump()
                )
            except Exception:
                pass

        logger.info(f"License plate search '{plate_clean}' by user {current_user.username}: {len(results)} results")
        return response

    except httpx.HTTPError as e:
        logger.error(f"Gateway license plate search error: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Сервис поиска временно недоступен"
        )
