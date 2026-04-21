"""
Field mappings endpoints: CRUD for field aliases (алиасы реквизитов).
"""
import logging
from uuid import UUID
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from dependencies import get_db_session, get_current_admin_user
from models import WebUser
from services import FieldMappingService
from schemas import (
    FieldMappingCreate,
    FieldMappingUpdate,
    FieldMappingResponse,
    FieldMappingsListResponse,
    FieldMappingsBulkCreate,
    FieldMappingsBulkCreateResponse
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/field-mappings", tags=["Field Mappings"])


@router.get(
    "",
    response_model=FieldMappingsListResponse,
    summary="Get list of field mappings",
    description="Get list of field mappings (aliases) with optional filters."
)
async def get_field_mappings(
    file_id: Optional[UUID] = Query(default=None, description="Filter by file ID"),
    is_global: Optional[bool] = Query(default=None, description="Filter by global flag"),
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get list of field mappings.

    - **file_id**: Filter mappings for specific file
    - **is_global**: Filter global/file-specific mappings

    Returns list of all field mappings with file information.
    """
    service = FieldMappingService(db)

    try:
        mappings = await service.get_mappings_list(
            raw_file_id=file_id,
            is_global=is_global,
            include_file_info=True
        )

        logger.info(f"User {current_user.username} retrieved {len(mappings)} field mappings")

        return FieldMappingsListResponse(
            total=len(mappings),
            mappings=[FieldMappingResponse(**m) for m in mappings]
        )

    except Exception as e:
        logger.error(f"Error retrieving field mappings: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve field mappings"
        )


@router.get(
    "/{mapping_id}",
    response_model=FieldMappingResponse,
    summary="Get field mapping by ID",
    description="Get detailed information about a specific field mapping."
)
async def get_field_mapping(
    mapping_id: int,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get field mapping by ID.

    - **mapping_id**: Mapping ID

    Returns complete field mapping information.
    """
    service = FieldMappingService(db)

    try:
        mapping = await service.get_mapping_by_id(mapping_id)

        if not mapping:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Field mapping not found: {mapping_id}"
            )

        logger.info(f"User {current_user.username} retrieved field mapping: {mapping_id}")

        return FieldMappingResponse(**mapping)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving field mapping: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve field mapping"
        )


@router.get(
    "/field/{field_name}",
    response_model=FieldMappingResponse,
    summary="Get mapping for a specific field",
    description="Get mapping for a field name (file-specific or global)."
)
async def get_mapping_for_field(
    field_name: str,
    file_id: Optional[UUID] = Query(default=None, description="File ID for file-specific mapping"),
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get mapping for a specific field.

    Priority: file-specific > global

    - **field_name**: Original field name
    - **file_id**: Optional file ID for file-specific mapping

    Returns mapping if found, 404 if not found.
    """
    service = FieldMappingService(db)

    try:
        mapping = await service.get_mapping_for_field(
            original_field_name=field_name,
            raw_file_id=file_id
        )

        if not mapping:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No mapping found for field: {field_name}"
            )

        logger.info(f"User {current_user.username} retrieved mapping for field: {field_name}")

        return FieldMappingResponse(**mapping)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving field mapping: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve field mapping"
        )


@router.post(
    "",
    response_model=FieldMappingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create field mapping",
    description="Create a new field mapping (alias)."
)
async def create_field_mapping(
    request: FieldMappingCreate,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Create a new field mapping.

    - **original_field_name**: Original field name from file
    - **display_name**: Human-readable display name
    - **raw_file_id**: File ID (null for global mapping)
    - **field_type**: Field type (string, number, date, phone, email, etc.)
    - **is_global**: Is this a global mapping

    Returns created field mapping.
    """
    service = FieldMappingService(db)

    try:
        mapping = await service.create_mapping(
            original_field_name=request.original_field_name,
            display_name=request.display_name,
            raw_file_id=request.raw_file_id,
            field_type=request.field_type,
            description=request.description,
            is_global=request.is_global,
            created_by_user_id=current_user.id
        )

        if not mapping:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create field mapping"
            )

        logger.info(f"User {current_user.username} created field mapping: {request.original_field_name}")

        return FieldMappingResponse(**mapping)

    except Exception as e:
        logger.error(f"Error creating field mapping: {e}", exc_info=True)
        # Check for unique constraint violation
        if "unique constraint" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Mapping for field '{request.original_field_name}' already exists"
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create field mapping"
        )


@router.post(
    "/bulk",
    response_model=FieldMappingsBulkCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Bulk create field mappings",
    description="Create multiple field mappings at once."
)
async def bulk_create_field_mappings(
    request: FieldMappingsBulkCreate,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Create multiple field mappings at once.

    - **mappings**: List of mappings to create

    Returns count of created/skipped mappings and list of created mappings.
    """
    service = FieldMappingService(db)

    try:
        # Convert Pydantic models to dicts
        mappings_data = [m.model_dump() for m in request.mappings]

        created_count, skipped_count, created_mappings = await service.bulk_create_mappings(
            mappings=mappings_data,
            created_by_user_id=current_user.id
        )

        logger.info(f"User {current_user.username} bulk created {created_count} field mappings ({skipped_count} skipped)")

        return FieldMappingsBulkCreateResponse(
            created=created_count,
            skipped=skipped_count,
            mappings=[FieldMappingResponse(**m) for m in created_mappings]
        )

    except Exception as e:
        logger.error(f"Error bulk creating field mappings: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to bulk create field mappings"
        )


@router.patch(
    "/{mapping_id}",
    response_model=FieldMappingResponse,
    summary="Update field mapping",
    description="Update an existing field mapping."
)
async def update_field_mapping(
    mapping_id: int,
    request: FieldMappingUpdate,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update field mapping.

    - **mapping_id**: Mapping ID
    - **display_name**: New display name
    - **field_type**: New field type
    - **description**: New description

    Returns updated field mapping.
    """
    service = FieldMappingService(db)

    try:
        # Check if exists
        existing = await service.get_mapping_by_id(mapping_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Field mapping not found: {mapping_id}"
            )

        # Update
        success = await service.update_mapping(
            mapping_id=mapping_id,
            display_name=request.display_name,
            field_type=request.field_type,
            description=request.description
        )

        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update field mapping"
            )

        # Get updated mapping
        updated_mapping = await service.get_mapping_by_id(mapping_id)

        logger.info(f"User {current_user.username} updated field mapping: {mapping_id}")

        return FieldMappingResponse(**updated_mapping)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating field mapping: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update field mapping"
        )


@router.delete(
    "/{mapping_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete field mapping",
    description="Delete a field mapping."
)
async def delete_field_mapping(
    mapping_id: int,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Delete field mapping.

    - **mapping_id**: Mapping ID

    Only the creator or admin can delete mappings.
    """
    service = FieldMappingService(db)

    try:
        # Check if exists
        existing = await service.get_mapping_by_id(mapping_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Field mapping not found: {mapping_id}"
            )

        # Check permissions: admin or creator can delete
        if current_user.role.value != "admin":
            if existing.get("created_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to delete this mapping"
                )

        # Delete
        success = await service.delete_mapping(mapping_id)

        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to delete field mapping"
            )

        logger.info(f"User {current_user.username} deleted field mapping: {mapping_id}")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting field mapping: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete field mapping"
        )
