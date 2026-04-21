"""
Plans (tariffs) endpoints: CRUD operations for subscription plans.
"""
import logging
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from dependencies import get_db_session, get_current_admin_user
from services import PlanService
from schemas import (
    PlanCreate,
    PlanUpdate,
    PlanArchive,
    PlanResponse,
    PlansListResponse
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/plans", tags=["Plans"])


@router.get(
    "/archived",
    response_model=PlansListResponse,
    summary="Get archived plans (Admin only)",
    description="Get list of all archived subscription plans. **Requires admin authentication.**"
)
async def get_archived_plans(
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get all archived subscription plans.

    **Admin only endpoint.**

    Returns only plans that have been archived (archived=true).

    Args:
        current_user: Authenticated admin user
        db: Database session

    Returns:
        List of archived plans with total count
    """
    plan_service = PlanService(db)
    total, plans = await plan_service.get_archived_plans()

    return PlansListResponse(
        total=total,
        plans=[PlanResponse.model_validate(plan) for plan in plans]
    )


@router.get(
    "",
    response_model=PlansListResponse,
    summary="Get all available plans",
    description="Get list of all subscription plans. Returns only active (non-archived) plans by default."
)
async def get_all_plans(
    include_archived: bool = False,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get all available subscription plans.

    Args:
        include_archived: Include archived plans in response (default: False, admin only)
        db: Database session

    Returns:
        List of all plans with total count
    """
    plan_service = PlanService(db)
    total, plans = await plan_service.get_all_plans(include_archived=include_archived)

    return PlansListResponse(
        total=total,
        plans=[PlanResponse.model_validate(plan) for plan in plans]
    )


@router.post(
    "",
    response_model=PlanResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create new plan (Admin only)",
    description="Create a new subscription plan. **Requires admin authentication.**"
)
async def create_plan(
    plan_data: PlanCreate,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Create a new subscription plan.

    **Admin only endpoint.**

    Args:
        plan_data: Plan creation data (plan_name, price, month)
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Created plan information
    """
    plan_type = "month-based" if plan_data.month else "click-based"
    logger.info(f"Admin creating new {plan_type} plan: {plan_data.plan_name}")

    try:
        plan_service = PlanService(db)
        new_plan = await plan_service.create_plan(
            plan_name=plan_data.plan_name,
            price=plan_data.price,
            month=plan_data.month,
            clicks=plan_data.clicks
        )

        logger.info(f"Plan created successfully: {new_plan.plan_name} (ID: {new_plan.id})")

        return PlanResponse.model_validate(new_plan)

    except Exception as e:
        logger.exception(f"Error creating plan: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create plan. Please try again or contact support."
        )


@router.put(
    "/{plan_id}",
    response_model=PlanResponse,
    summary="Update plan (Admin only)",
    description="Update subscription plan information. **Requires admin authentication.**"
)
async def update_plan(
    plan_id: int,
    plan_data: PlanUpdate,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update subscription plan information.

    **Admin only endpoint.**

    Args:
        plan_id: Plan ID
        plan_data: Plan update data (plan_name, price, month)
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Updated plan information
    """
    logger.info(f"Admin updating plan ID {plan_id}")

    try:
        plan_service = PlanService(db)

        updated_plan = await plan_service.update_plan(
            plan_id=plan_id,
            plan_name=plan_data.plan_name,
            price=plan_data.price,
            month=plan_data.month,
            clicks=plan_data.clicks
        )

        if not updated_plan:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plan with ID {plan_id} not found"
            )

        logger.info(f"Plan updated successfully: {updated_plan.plan_name} (ID: {plan_id})")

        return PlanResponse.model_validate(updated_plan)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error updating plan: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update plan. Please try again or contact support."
        )


@router.patch(
    "/{plan_id}",
    response_model=PlanResponse,
    summary="Archive/Unarchive plan (Admin only)",
    description="Archive or unarchive subscription plan. **Requires admin authentication.**"
)
async def archive_plan(
    plan_id: int,
    archive_data: PlanArchive,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Archive or unarchive subscription plan.

    **Admin only endpoint.**

    Archived plans are hidden from users but remain in the database.

    Args:
        plan_id: Plan ID
        archive_data: Archive status (archived: true/false)
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Updated plan information
    """
    logger.info(f"Admin archiving plan ID {plan_id} (archived={archive_data.archived})")

    try:
        plan_service = PlanService(db)

        updated_plan = await plan_service.archive_plan(
            plan_id=plan_id,
            archived=archive_data.archived
        )

        if not updated_plan:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plan with ID {plan_id} not found"
            )

        status_text = "archived" if archive_data.archived else "unarchived"
        logger.info(f"Plan {status_text} successfully: {updated_plan.plan_name} (ID: {plan_id})")

        return PlanResponse.model_validate(updated_plan)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error archiving plan: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to archive plan. Please try again or contact support."
        )
