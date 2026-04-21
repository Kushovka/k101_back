"""
Complaints endpoints: users report incorrect data, admins review complaints.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db_session, get_current_active_user, get_current_admin_user
from models import WebUser
from services.complaint_service import ComplaintService
from schemas.complaints import (
    CreateComplaintRequest,
    ReviewComplaintRequest,
    ComplaintResponse,
    ComplaintsListResponse,
    ComplaintStatusEnum,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/complaints", tags=["Complaints"])


# ============================================
# User endpoints
# ============================================

@router.post(
    "",
    response_model=ComplaintResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a data complaint",
    description="Any active user can report incorrect data in a document."
)
async def create_complaint(
    request: CreateComplaintRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Create a new data complaint.

    - **doc_id**: OpenSearch document ID
    - **field_name**: Optional specific field (null = whole record)
    - **message**: Description of the problem (10-2000 chars)
    """
    service = ComplaintService(db)

    try:
        complaint = await service.create_complaint(
            doc_id=request.doc_id,
            message=request.message,
            user_id=current_user.id,
            field_name=request.field_name
        )

        logger.info(f"User {current_user.username} created complaint #{complaint.id}")

        return ComplaintResponse(
            id=complaint.id,
            doc_id=complaint.doc_id,
            field_name=complaint.field_name,
            user_id=complaint.user_id,
            username=current_user.username,
            message=complaint.message,
            status=ComplaintStatusEnum(complaint.status.value),
            reviewed_by_admin_id=None,
            admin_username=None,
            admin_comment=None,
            correction_id=None,
            created_at=complaint.created_at,
            reviewed_at=None,
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Error creating complaint: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create complaint"
        )


@router.get(
    "/my",
    response_model=ComplaintsListResponse,
    summary="Get my complaints",
    description="Get current user's own complaints (paginated)."
)
async def get_my_complaints(
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get complaints submitted by the current user.
    """
    service = ComplaintService(db)

    try:
        total, items = await service.get_user_complaints(
            user_id=current_user.id,
            page=page,
            page_size=page_size
        )

        total_pages = (total + page_size - 1) // page_size

        return ComplaintsListResponse(
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            items=[ComplaintResponse(**item) for item in items]
        )

    except Exception as e:
        logger.error(f"Error getting user complaints: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get complaints"
        )


# ============================================
# Admin endpoints
# ============================================

@router.get(
    "",
    response_model=ComplaintsListResponse,
    summary="List all complaints (admin)",
    description="List all complaints with optional filters. Admin/moderator only."
)
async def list_complaints(
    status_filter: Optional[ComplaintStatusEnum] = Query(
        None, alias="status", description="Filter by status"
    ),
    doc_id: Optional[str] = Query(None, description="Filter by document ID"),
    user_id: Optional[int] = Query(None, description="Filter by user ID"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    List all complaints with filters.
    Only admin and moderator can access this endpoint.
    """
    service = ComplaintService(db)

    try:
        total, items = await service.get_complaints(
            status=status_filter.value if status_filter else None,
            doc_id=doc_id,
            user_id=user_id,
            page=page,
            page_size=page_size
        )

        total_pages = (total + page_size - 1) // page_size

        return ComplaintsListResponse(
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            items=[ComplaintResponse(**item) for item in items]
        )

    except Exception as e:
        logger.error(f"Error listing complaints: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list complaints"
        )


@router.get(
    "/{complaint_id}",
    response_model=ComplaintResponse,
    summary="Get complaint detail (admin)",
    description="Get a single complaint by ID. Admin/moderator only."
)
async def get_complaint(
    complaint_id: int,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get a single complaint by ID.
    Only admin and moderator can access this endpoint.
    """
    service = ComplaintService(db)

    try:
        complaint = await service.get_complaint_by_id(complaint_id)
        if not complaint:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Complaint not found: {complaint_id}"
            )

        # Resolve usernames
        from sqlalchemy import select as sa_select
        from models import WebUser as WU
        user_ids = {complaint.user_id}
        if complaint.reviewed_by_admin_id:
            user_ids.add(complaint.reviewed_by_admin_id)

        users_result = await db.execute(
            sa_select(WU.id, WU.username).where(WU.id.in_(user_ids))
        )
        users_map = {row[0]: row[1] for row in users_result}

        return ComplaintResponse(
            id=complaint.id,
            doc_id=complaint.doc_id,
            field_name=complaint.field_name,
            user_id=complaint.user_id,
            username=users_map.get(complaint.user_id),
            message=complaint.message,
            status=ComplaintStatusEnum(complaint.status.value),
            reviewed_by_admin_id=complaint.reviewed_by_admin_id,
            admin_username=users_map.get(complaint.reviewed_by_admin_id) if complaint.reviewed_by_admin_id else None,
            admin_comment=complaint.admin_comment,
            correction_id=complaint.correction_id,
            created_at=complaint.created_at,
            reviewed_at=complaint.reviewed_at,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting complaint: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get complaint"
        )


@router.patch(
    "/{complaint_id}",
    response_model=ComplaintResponse,
    summary="Review complaint (admin)",
    description="Resolve or reject a complaint. Admin/moderator only."
)
async def review_complaint(
    complaint_id: int,
    request: ReviewComplaintRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Review a complaint: resolve or reject.

    - **status**: resolved or rejected
    - **admin_comment**: Optional admin comment
    - **correction_id**: Optional link to correction made
    """
    if request.status not in [ComplaintStatusEnum.resolved, ComplaintStatusEnum.rejected]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Status must be 'resolved' or 'rejected'"
        )

    service = ComplaintService(db)

    try:
        complaint = await service.review_complaint(
            complaint_id=complaint_id,
            admin_id=current_user.id,
            status=request.status.value,
            admin_comment=request.admin_comment,
            correction_id=request.correction_id
        )

        if not complaint:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Complaint not found: {complaint_id}"
            )

        logger.info(
            f"Admin {current_user.username} reviewed complaint #{complaint_id}: {request.status.value}"
        )

        # Resolve usernames
        from sqlalchemy import select as sa_select
        from models import WebUser as WU
        user_ids = {complaint.user_id, current_user.id}

        users_result = await db.execute(
            sa_select(WU.id, WU.username).where(WU.id.in_(user_ids))
        )
        users_map = {row[0]: row[1] for row in users_result}

        return ComplaintResponse(
            id=complaint.id,
            doc_id=complaint.doc_id,
            field_name=complaint.field_name,
            user_id=complaint.user_id,
            username=users_map.get(complaint.user_id),
            message=complaint.message,
            status=ComplaintStatusEnum(complaint.status.value),
            reviewed_by_admin_id=complaint.reviewed_by_admin_id,
            admin_username=users_map.get(complaint.reviewed_by_admin_id) if complaint.reviewed_by_admin_id else None,
            admin_comment=complaint.admin_comment,
            correction_id=complaint.correction_id,
            created_at=complaint.created_at,
            reviewed_at=complaint.reviewed_at,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error reviewing complaint: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to review complaint"
        )
