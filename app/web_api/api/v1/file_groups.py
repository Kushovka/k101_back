"""
File groups endpoint: get files by group with pagination.
"""
import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from dependencies import get_db_session, get_current_active_user
from models import WebUser
from services import FileService
from schemas import FileInfo, FilesByGroupResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/file-groups", tags=["File Groups"])


@router.get(
    "",
    response_model=FilesByGroupResponse,
    summary="Get files by group",
    description="Get paginated list of files for a specific group."
)
async def get_files_by_group(
    group: str = Query(..., description="Group name. Use 'Без группы' for files without a group"),
    page: int = Query(default=1, ge=1, description="Page number"),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize", description="Items per page"),
    sort: str = Query(default="newest", description="Sort order: 'newest' or 'oldest'"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get paginated list of files for a specific group.

    - **group**: Group name (use "Без группы" for files with NULL file_group)
    - **page**: Page number (default: 1)
    - **pageSize**: Items per page (default: 20, max: 100)
    - **sort**: Sort order by date - 'newest' (default) or 'oldest'

    Pagination works within the group. Total is the count of files in this group.
    """
    file_service = FileService(db)

    # Admin sees all files, users see only their files
    user_id = None if current_user.role.value == "admin" else current_user.id

    try:
        files, total_count = await file_service.get_files_by_group(
            group=group,
            page=page,
            page_size=page_size,
            sort_order=sort,
            user_id=user_id
        )

        # Convert to FileInfo models
        file_infos = [FileInfo(**file_data) for file_data in files]

        logger.info(
            f"User {current_user.username} retrieved {len(files)} files "
            f"for group '{group}' (page {page}, total {total_count})"
        )

        return FilesByGroupResponse(
            files=file_infos,
            total=total_count
        )

    except Exception as e:
        logger.error(f"Error retrieving files by group: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve files by group"
        )
