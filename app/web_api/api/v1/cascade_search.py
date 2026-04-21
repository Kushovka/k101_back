"""
Web API endpoints for Cascade Search

Эндпоинты для каскадного поиска с JWT аутентификацией, cost calculation и rate limiting.
"""

import logging
import httpx
from decimal import Decimal
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db_session, get_current_active_user
from models import WebUser, WebUserRequest
from schemas.cascade import CascadeSearchRequest
from services.search_service import SearchService
from config import settings

logger = logging.getLogger(__name__)

router = APIRouter()


def calculate_cascade_cost(
    search_type: str,
    cascade_depth: int,
    total_records: int
) -> float:
    """
    Расчет стоимости каскадного поиска.

    Формула:
    base_cost = стоимость обычного поиска по типу (10-15 руб)
    cascade_cost_per_level = 5 руб
    total_cost = base_cost + (cascade_depth * cascade_cost_per_level)

    Args:
        search_type: Тип поиска ("phone", "email", "name", "person_id")
        cascade_depth: Глубина каскада (0 = только начальный поиск)
        total_records: Количество найденных записей

    Returns:
        Стоимость в рублях
    """
    # Base cost по типу поиска
    base_costs = {
        "phone": 10.00,
        "email": 10.00,
        "person_id": 0.00,  # Поиск по ID бесплатный
        "snils": 10.00,
        "ipn": 10.00,
        "vin": 10.00,
        "license_plate": 10.00,
    }

    base_cost = base_costs.get(search_type, 10.00)

    # Cascade cost
    cascade_cost_per_level = 5.00
    cascade_cost = cascade_depth * cascade_cost_per_level

    # Total
    total_cost = base_cost + cascade_cost

    return round(total_cost, 2)


@router.post("/search")
async def cascade_search(
    phone: Optional[str] = None,
    email: Optional[str] = None,
    person_id: Optional[str] = None,
    snils: Optional[str] = None,
    ipn: Optional[str] = None,
    vin: Optional[str] = Query(None, description="VIN-код автомобиля (17 символов)"),
    license_plate: Optional[str] = Query(None, description="Государственный регистрационный номер"),
    name: Optional[str] = None,
    birthday: Optional[str] = Query(None, description="Дата рождения (YYYY-MM-DD или DD.MM.YYYY)"),
    birthday_from: Optional[str] = Query(None, description="Дата рождения ОТ (YYYY-MM-DD)"),
    birthday_to: Optional[str] = Query(None, description="Дата рождения ДО (YYYY-MM-DD)"),
    passport: Optional[str] = Query(None, description="Серия и номер паспорта (например: '4510 123456')"),
    gender: Optional[str] = Query(None, description="Пол: male/female/м/ж"),
    city: Optional[str] = Query(None, description="Город"),
    address: Optional[str] = Query(None, description="Адрес"),
    cascade_mode: str = Query("quick", description="quick (2-3 уровня) или full (до насыщения)"),
    max_depth: Optional[int] = Query(None, description="Максимальная глубина каскада"),
    max_total_records: Optional[int] = Query(None, description="Максимум записей"),
    timeout_seconds: Optional[int] = Query(None, description="Timeout в секундах"),
    link_fields: Optional[str] = Query(None, description="Поля для связывания (comma-separated)"),
    page: int = Query(1, ge=1, description="Page number (starting from 1)"),
    page_size: int = Query(10, ge=1, le=100, description="Items per page (max 100)"),
    db: AsyncSession = Depends(get_db_session),
    current_user: WebUser = Depends(get_current_active_user)
):
    """
    Cascade Search - каскадный поиск с автоматической группировкой данных.

    **Что это:**
    Поиск который автоматически находит все связанные записи через разные идентификаторы
    (телефон, email, СНИЛС, ИНН, ФИО+дата рождения, адрес) и объединяет их в единое досье.

    **Как работает:**
    1. Начальный поиск по вашему запросу (phone/email/name)
    2. Извлечение всех идентификаторов из найденных записей
    3. Итеративный поиск по новым идентификаторам (каскад)
    4. Объединение всех результатов в единое досье

    **Режимы:**
    - **quick**: 2-3 уровня, ~30 сек (по умолчанию)
    - **full**: до насыщения (пока находятся новые связи), до 2 мин

    **Стоимость:**
    - Base cost: 10-15 руб (как обычный поиск)
    - +5 руб за каждый уровень каскада
    - Пример: поиск по телефону с каскадом 2 уровня = 10 + (2 × 5) = 20 руб
    """
    # Check at least one search param
    if not any([phone, email, person_id, snils, ipn, vin, license_plate,
                name, birthday, birthday_from, birthday_to, passport, gender, city, address]):
        raise HTTPException(
            status_code=400,
            detail=(
                "At least one search parameter required: "
                "phone, email, person_id, snils, ipn, name, birthday, "
                "birthday_from, birthday_to, passport, gender, city, address"
            )
        )

    # Parse link_fields if provided
    parsed_link_fields: Optional[List[str]] = None
    if link_fields:
        parsed_link_fields = [f.strip() for f in link_fields.split(",")]

    try:
        logger.info(
            f"[CASCADE WEB API] User {current_user.id}: mode={cascade_mode}, "
            f"phone={phone}, email={email}, snils={snils}, ipn={ipn}"
        )

        # Determine search type for cost calculation
        search_type = (
            "phone" if phone else
            "email" if email else
            "snils" if snils else
            "ipn" if ipn else
            "vin" if vin else
            "license_plate" if license_plate else
            "name" if name else
            "birthday" if (birthday or birthday_from or birthday_to) else
            "passport" if passport else
            "person_id"
        )

        # Build Gateway request
        gateway_request_data = {
            "phone": phone,
            "email": email,
            "person_id": person_id,
            "snils": snils,
            "ipn": ipn,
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
            "cascade_mode": cascade_mode,
            "max_depth": max_depth,
            "max_total_records": max_total_records,
            "timeout_seconds": timeout_seconds,
            "page": page,
            "page_size": page_size
        }

        # Only pass link_fields if explicitly provided (otherwise use schema default)
        if parsed_link_fields is not None:
            gateway_request_data["link_fields"] = parsed_link_fields

        gateway_request = CascadeSearchRequest(**gateway_request_data)

        # Call Gateway API
        gateway_url = f"{settings.gateway_url}/cascade/search"

        async with httpx.AsyncClient(timeout=150.0) as client:
            response = await client.post(
                gateway_url,
                json=gateway_request.model_dump(exclude_none=True)
            )
            response.raise_for_status()
            result = response.json()

        # Extract result
        if not result.get("success"):
            raise HTTPException(
                status_code=500,
                detail=result.get("error", "Cascade search failed")
            )

        # Multi-entity response (weak identifiers: passport, name, birthday, city, address)
        if result.get("results") is not None and result.get("result") is None:
            multi_results = result["results"]
            total_entities = result.get("total_entities", len(multi_results))
            total_records = sum(r.get("total_records_found", 0) for r in multi_results)

            cost = calculate_cascade_cost(
                search_type=search_type,
                cascade_depth=0,
                total_records=total_records
            )

            if current_user.balance < Decimal(str(cost)):
                raise HTTPException(
                    status_code=402,
                    detail=f"Insufficient funds. Required: {cost} RUB, balance: {current_user.balance} RUB"
                )

            current_user.balance -= Decimal(str(cost))
            await db.commit()

            logger.info(
                f"[CASCADE WEB API] User {current_user.id}: multi-entity, "
                f"{total_entities} persons, {total_records} records, cost {cost} RUB"
            )

            from utils.age_calculator import calculate_age_from_birthdays
            for cr in multi_results:
                entity = cr.get("entity", {})
                if entity:
                    entity["age"] = calculate_age_from_birthdays(entity.get("birthdays")) if entity.get("birthdays") else None
                    grouped_data = SearchService.build_grouped_data(entity.get("additional_data"), entity.get("source_files"))
                    if grouped_data is not None:
                        entity["grouped_data"] = grouped_data
                    grouped_sources = SearchService.build_grouped_sources(entity.get("source_files"))
                    if grouped_sources is not None:
                        entity["grouped_sources"] = grouped_sources

            try:
                search_query_str = " ".join(filter(None, [passport, name, address, city]))
                db_request = WebUserRequest(
                    user_id=current_user.id,
                    request_type=f"cascade_{search_type}",
                    search_query=search_query_str,
                    results_count=total_records,
                    request_cost=Decimal(str(cost)),
                    status="success",
                    result_snapshot={"results": multi_results, "total_entities": total_entities}
                )
                db.add(db_request)
                await db.commit()
            except Exception as e:
                logger.error(f"[CASCADE WEB API] Failed to save request to history: {e}")

            return {
                "results": multi_results,
                "total_entities": total_entities,
                "cost": cost,
                "message": result.get("message", f"Found {total_entities} persons")
            }

        cascade_result = result["result"]

        # Calculate cost
        cost = calculate_cascade_cost(
            search_type=search_type,
            cascade_depth=cascade_result["cascade_depth_reached"],
            total_records=cascade_result["total_records_found"]
        )

        # Check balance
        if current_user.balance < Decimal(str(cost)):
            raise HTTPException(
                status_code=402,
                detail=f"Insufficient funds. Required: {cost} RUB, balance: {current_user.balance} RUB"
            )

        # Deduct balance
        current_user.balance -= Decimal(str(cost))
        await db.commit()

        logger.info(
            f"[CASCADE WEB API] User {current_user.id}: success, "
            f"{cascade_result['total_records_found']} records, "
            f"depth {cascade_result['cascade_depth_reached']}, "
            f"cost {cost} RUB"
        )

        # Always calculate age from birthdays (ignore stored age - often incorrect)
        entity = cascade_result.get("entity", {})
        if entity.get("birthdays"):
            from utils.age_calculator import calculate_age_from_birthdays
            calculated_age = calculate_age_from_birthdays(entity["birthdays"])
            cascade_result.setdefault("entity", {})["age"] = calculated_age
        else:
            cascade_result.setdefault("entity", {})["age"] = None

        # Build grouped_data for the entity
        grouped_data = SearchService.build_grouped_data(
            entity.get("additional_data"),
            entity.get("source_files")
        )
        if grouped_data is not None:
            cascade_result.setdefault("entity", {})["grouped_data"] = grouped_data

        # Build grouped_sources (per-source fields) for the entity
        grouped_sources = SearchService.build_grouped_sources(
            entity.get("source_files")
        )
        if grouped_sources is not None:
            cascade_result.setdefault("entity", {})["grouped_sources"] = grouped_sources

        # Save to request history (with result snapshot including grouped_data/grouped_sources)
        try:
            search_query_str = " ".join(filter(None, [phone, email, snils, ipn, person_id]))
            db_request = WebUserRequest(
                user_id=current_user.id,
                request_type=f"cascade_{search_type}",
                search_query=search_query_str,
                results_count=cascade_result["total_records_found"],
                request_cost=Decimal(str(cost)),
                status="success",
                result_snapshot=cascade_result
            )
            db.add(db_request)
            await db.commit()
        except Exception as e:
            logger.error(f"[CASCADE WEB API] Failed to save request to history: {e}")

        # Return response
        return cascade_result

    except httpx.HTTPStatusError as e:
        logger.error(f"[CASCADE WEB API] Gateway HTTP error: {e}")
        raise HTTPException(
            status_code=502,
            detail="Gateway service error"
        )

    except httpx.RequestError as e:
        logger.error(f"[CASCADE WEB API] Gateway connection error: {e}")
        raise HTTPException(
            status_code=503,
            detail="Gateway service unavailable"
        )

    except HTTPException:
        raise

    except Exception as e:
        logger.error(f"[CASCADE WEB API] Error: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Internal server error"
        )
