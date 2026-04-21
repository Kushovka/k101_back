"""
Allowed target fields — настраиваемый список полей для дропдауна при маппинге колонок.
Admin-only CRUD.
"""
import logging
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from dependencies import get_db_session, get_current_active_user
from models import WebUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/allowed-target-fields", tags=["Allowed Target Fields"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class AllowedTargetFieldCreate(BaseModel):
    name: str = Field(..., description="OS field name (phone, email, etc.)")
    label: str = Field(..., description="Human-readable label (Телефон, Email, etc.)")
    sort_order: int = Field(default=0, ge=0)


class AllowedTargetFieldUpdate(BaseModel):
    label: Optional[str] = None
    sort_order: Optional[int] = Field(default=None, ge=0)
    is_active: Optional[bool] = None


class AllowedTargetFieldResponse(BaseModel):
    id: int
    name: str
    label: str
    sort_order: int
    is_active: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _require_admin(user: WebUser) -> None:
    if user.role.value != "admin":
        raise HTTPException(status_code=403, detail="Admin only")


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get(
    "",
    response_model=List[AllowedTargetFieldResponse],
    summary="Get allowed target fields list",
)
async def list_allowed_target_fields(
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Возвращает настраиваемый список полей для дропдауна «Новое название».
    Доступен всем авторизованным пользователям (нужен фронтенду).
    """
    result = await db.execute(
        text(
            "SELECT id, name, label, sort_order, is_active "
            "FROM allowed_target_fields "
            "WHERE is_active = TRUE "
            "ORDER BY sort_order, label"
        )
    )
    return [dict(row._mapping) for row in result.fetchall()]


@router.post(
    "",
    response_model=AllowedTargetFieldResponse,
    status_code=201,
    summary="Add allowed target field (admin)",
)
async def create_allowed_target_field(
    body: AllowedTargetFieldCreate,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """Добавить новое поле в список допустимых значений дропдауна. Только admin."""
    _require_admin(current_user)

    try:
        result = await db.execute(
            text(
                "INSERT INTO allowed_target_fields (name, label, sort_order) "
                "VALUES (:name, :label, :sort_order) "
                "RETURNING id, name, label, sort_order, is_active"
            ),
            {"name": body.name, "label": body.label, "sort_order": body.sort_order},
        )
        await db.commit()
        row = result.fetchone()
        if not row:
            raise HTTPException(status_code=500, detail="Insert failed")
        return dict(row._mapping)
    except Exception as e:
        await db.rollback()
        if "unique" in str(e).lower():
            raise HTTPException(status_code=409, detail=f"Field '{body.name}' already exists")
        logger.error(f"Error creating allowed_target_field: {e}")
        raise HTTPException(status_code=500, detail="Internal error")


@router.put(
    "/{field_id}",
    response_model=AllowedTargetFieldResponse,
    summary="Update allowed target field (admin)",
)
async def update_allowed_target_field(
    field_id: int,
    body: AllowedTargetFieldUpdate,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """Обновить label / sort_order / is_active. Только admin."""
    _require_admin(current_user)

    set_parts = []
    params: dict = {"field_id": field_id}

    if body.label is not None:
        set_parts.append("label = :label")
        params["label"] = body.label
    if body.sort_order is not None:
        set_parts.append("sort_order = :sort_order")
        params["sort_order"] = body.sort_order
    if body.is_active is not None:
        set_parts.append("is_active = :is_active")
        params["is_active"] = body.is_active

    if not set_parts:
        raise HTTPException(status_code=400, detail="Nothing to update")

    result = await db.execute(
        text(
            f"UPDATE allowed_target_fields SET {', '.join(set_parts)} "
            f"WHERE id = :field_id "
            f"RETURNING id, name, label, sort_order, is_active"
        ),
        params,
    )
    await db.commit()
    row = result.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Field not found")
    return dict(row._mapping)


@router.delete(
    "/{field_id}",
    status_code=204,
    summary="Delete allowed target field (admin)",
)
async def delete_allowed_target_field(
    field_id: int,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """Удалить поле из списка. Только admin."""
    _require_admin(current_user)

    result = await db.execute(
        text("DELETE FROM allowed_target_fields WHERE id = :field_id"),
        {"field_id": field_id},
    )
    await db.commit()
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Field not found")
