"""
User appeals endpoints: users submit support tickets, admins review them.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db_session, get_current_active_user, get_current_admin_user
from models import WebUser
from services.appeal_service import AppealService
from schemas.appeals import (
    CreateAppealRequest,
    ReviewAppealRequest,
    AppealResponse,
    AppealsListResponse,
    AppealCategoryEnum,
    AppealStatusEnum,
    CATEGORY_LABELS,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/appeals", tags=["Appeals"])


def _build_response(item: dict) -> AppealResponse:
    return AppealResponse(**item)


# ============================================================
# User endpoints
# ============================================================

@router.post(
    "",
    response_model=AppealResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit an appeal",
    description="Any active user can submit a support appeal."
)
async def create_appeal(
    request: CreateAppealRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = AppealService(db)
    try:
        appeal = await service.create_appeal(
            category=request.category.value,
            subject=request.subject,
            message=request.message,
            web_user_id=current_user.id,
            source="web",
            entity_id=request.entity_id,
        )
        logger.info(f"User {current_user.username} created appeal #{appeal.id}")
        return AppealResponse(
            id=appeal.id,
            web_user_id=appeal.web_user_id,
            username=current_user.username,
            telegram_user_id=appeal.telegram_user_id,
            telegram_username=appeal.telegram_username,
            category=AppealCategoryEnum(appeal.category.value),
            category_label=CATEGORY_LABELS.get(appeal.category.value, appeal.category.value),
            subject=appeal.subject,
            message=appeal.message,
            source=appeal.source.value,
            status=AppealStatusEnum(appeal.status.value),
            admin_reply=None,
            reviewed_by_admin_id=None,
            admin_username=None,
            created_at=appeal.created_at,
            reviewed_at=None,
        )
    except Exception as e:
        logger.error(f"Error creating appeal: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create appeal"
        )


@router.get(
    "/my",
    response_model=AppealsListResponse,
    summary="Get my appeals",
    description="Get current user's own appeals (paginated)."
)
async def get_my_appeals(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = AppealService(db)
    try:
        total, items = await service.get_user_appeals(
            web_user_id=current_user.id,
            page=page,
            page_size=page_size,
        )
        total_pages = (total + page_size - 1) // page_size
        return AppealsListResponse(
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            items=[_build_response(i) for i in items],
        )
    except Exception as e:
        logger.error(f"Error getting user appeals: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to get appeals")


# ============================================================
# Admin endpoints
# ============================================================

@router.get(
    "",
    response_model=AppealsListResponse,
    summary="List all appeals (admin)",
    description="List all user appeals with optional filters. Admin/moderator only."
)
async def list_appeals(
    status_filter: Optional[AppealStatusEnum] = Query(None, alias="status"),
    category: Optional[AppealCategoryEnum] = Query(None),
    source: Optional[str] = Query(None, description="web or telegram"),
    web_user_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = AppealService(db)
    try:
        total, items = await service.get_appeals(
            status=status_filter.value if status_filter else None,
            category=category.value if category else None,
            web_user_id=web_user_id,
            source=source,
            page=page,
            page_size=page_size,
        )
        total_pages = (total + page_size - 1) // page_size
        return AppealsListResponse(
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            items=[_build_response(i) for i in items],
        )
    except Exception as e:
        logger.error(f"Error listing appeals: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to list appeals")


@router.get(
    "/{appeal_id}",
    response_model=AppealResponse,
    summary="Get appeal detail (admin)"
)
async def get_appeal(
    appeal_id: int,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = AppealService(db)
    appeal = await service.get_appeal_by_id(appeal_id)
    if not appeal:
        raise HTTPException(status_code=404, detail=f"Appeal not found: {appeal_id}")

    from sqlalchemy import select as sa_select
    from models import WebUser as WU
    ids = {i for i in [appeal.web_user_id, appeal.reviewed_by_admin_id] if i}
    users_map = {}
    if ids:
        rows = (await db.execute(sa_select(WU.id, WU.username).where(WU.id.in_(ids)))).all()
        users_map = {r[0]: r[1] for r in rows}

    return AppealResponse(
        id=appeal.id,
        web_user_id=appeal.web_user_id,
        username=users_map.get(appeal.web_user_id) if appeal.web_user_id else None,
        telegram_user_id=appeal.telegram_user_id,
        telegram_username=appeal.telegram_username,
        category=AppealCategoryEnum(appeal.category.value),
        category_label=CATEGORY_LABELS.get(appeal.category.value, appeal.category.value),
        subject=appeal.subject,
        message=appeal.message,
        source=appeal.source.value,
        status=AppealStatusEnum(appeal.status.value),
        admin_reply=appeal.admin_reply,
        reviewed_by_admin_id=appeal.reviewed_by_admin_id,
        admin_username=users_map.get(appeal.reviewed_by_admin_id) if appeal.reviewed_by_admin_id else None,
        created_at=appeal.created_at,
        reviewed_at=appeal.reviewed_at,
    )


@router.patch(
    "/{appeal_id}",
    response_model=AppealResponse,
    summary="Review appeal (admin)",
    description="Update status and optionally add a reply. Admin/moderator only."
)
async def review_appeal(
    appeal_id: int,
    request: ReviewAppealRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = AppealService(db)
    try:
        appeal = await service.review_appeal(
            appeal_id=appeal_id,
            admin_id=current_user.id,
            status=request.status.value,
            admin_reply=request.admin_reply,
        )
        if not appeal:
            raise HTTPException(status_code=404, detail=f"Appeal not found: {appeal_id}")

        logger.info(f"Admin {current_user.username} reviewed appeal #{appeal_id}: {request.status.value}")

        return AppealResponse(
            id=appeal.id,
            web_user_id=appeal.web_user_id,
            username=None,
            telegram_user_id=appeal.telegram_user_id,
            telegram_username=appeal.telegram_username,
            category=AppealCategoryEnum(appeal.category.value),
            category_label=CATEGORY_LABELS.get(appeal.category.value, appeal.category.value),
            subject=appeal.subject,
            message=appeal.message,
            source=appeal.source.value,
            status=AppealStatusEnum(appeal.status.value),
            admin_reply=appeal.admin_reply,
            reviewed_by_admin_id=appeal.reviewed_by_admin_id,
            admin_username=current_user.username,
            created_at=appeal.created_at,
            reviewed_at=appeal.reviewed_at,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error reviewing appeal: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to review appeal")
