"""
Pydantic schemas for document corrections endpoints.
"""
from pydantic import BaseModel, Field, model_validator
from typing import Optional, List, Dict, Any, Literal, Union
from datetime import datetime
from uuid import UUID
from enum import Enum


class CorrectionTypeEnum(str, Enum):
    """Correction type enum for API"""
    field_update = "field_update"
    remap = "remap"
    delete = "delete"
    bulk = "bulk"


# ============================================
# Request schemas
# ============================================

class FieldUpdateRequest(BaseModel):
    """Request to update one or more fields of a document"""
    field_updates: Dict[str, Any] = Field(
        ...,
        description="Fields to update: {field_name: new_value, ...}",
        min_length=1
    )
    reason: Optional[str] = Field(
        None,
        max_length=1000,
        description="Reason for the correction"
    )
    apply_scope: Literal["single", "resource"] = Field(
        "single",
        description="'single' = this document only, 'resource' = all documents from the same file"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "field_updates": {
                    "first_name": "Иван",
                    "last_name": "Петров"
                },
                "reason": "Имя и фамилия были перепутаны при парсинге",
                "apply_scope": "single"
            }
        }


class RemapItem(BaseModel):
    """Single field remapping specification"""
    from_field: str = Field(
        ...,
        description="Source field: 'additional_data.field_name' or main field name"
    )
    to_field: str = Field(
        ...,
        description="Target field name (main field)"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "from_field": "additional_data.telefon",
                "to_field": "phone"
            }
        }


class RemapRequest(BaseModel):
    """Request to remap fields from additional_data to main fields"""
    remappings: List[RemapItem] = Field(
        ...,
        min_length=1,
        max_length=20,
        description="List of field remappings"
    )
    reason: Optional[str] = Field(
        None,
        max_length=1000,
        description="Reason for the remapping"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "remappings": [
                    {"from_field": "additional_data.telefon", "to_field": "phone"},
                    {"from_field": "additional_data.familiya", "to_field": "last_name"}
                ],
                "reason": "Колонки были неправильно определены парсером"
            }
        }


class BulkCorrectionItem(BaseModel):
    """Single document correction in bulk request"""
    doc_id: str = Field(..., description="Document ID in OpenSearch")
    field_updates: Dict[str, Any] = Field(
        ...,
        description="Fields to update",
        min_length=1
    )


class BulkCorrectionRequest(BaseModel):
    """Request for bulk document corrections"""
    raw_file_id: Optional[UUID] = Field(
        None,
        description="Source file UUID (optional, for grouping)"
    )
    corrections: List[BulkCorrectionItem] = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="List of corrections to apply"
    )
    reason: Optional[str] = Field(
        None,
        max_length=1000,
        description="Reason for bulk correction"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "raw_file_id": "550e8400-e29b-41d4-a716-446655440000",
                "corrections": [
                    {"doc_id": "abc123def456", "field_updates": {"first_name": "Иван"}},
                    {"doc_id": "xyz789ghi012", "field_updates": {"phone": "+79001234567"}}
                ],
                "reason": "Массовое исправление ошибок файла"
            }
        }


class AdditionalDataUpdateItem(BaseModel):
    """Single additional_data field update (with optional rename)"""
    old_key: str = Field(..., description="Existing key in additional_data")
    new_key: Optional[str] = Field(None, description="New key name (if renaming)")
    new_value: Optional[Any] = Field(None, description="New value (if updating)")

    @model_validator(mode="after")
    def check_at_least_one(self):
        if self.new_key is None and self.new_value is None:
            raise ValueError("At least one of new_key or new_value must be provided")
        return self


class AdditionalDataUpdateRequest(BaseModel):
    """Request to update additional_data fields with rename support"""
    updates: List[AdditionalDataUpdateItem] = Field(
        ...,
        min_length=1,
        description="List of additional_data field updates"
    )
    reason: Optional[str] = Field(
        None,
        max_length=1000,
        description="Reason for the correction"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "updates": [
                    {"old_key": "telefon", "new_key": "phone_alt", "new_value": "+79001234567"},
                    {"old_key": "company", "new_value": "ООО Новая Компания"}
                ],
                "reason": "Переименование и исправление полей"
            }
        }


class MainInfoUpdateRequest(BaseModel):
    """Request to update main document fields"""
    field_updates: Dict[str, Any] = Field(
        ...,
        description="Fields to update: {field_name: new_value}. Only VALID_MAIN_FIELDS allowed.",
        min_length=1
    )
    reason: Optional[str] = Field(
        None,
        max_length=1000,
        description="Reason for the correction"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "field_updates": {
                    "first_name": "Иван",
                    "last_name": "Петров"
                },
                "reason": "Имя и фамилия были перепутаны"
            }
        }


class CorrectionHistoryFilters(BaseModel):
    """Filters for correction history query"""
    doc_id: Optional[str] = Field(None, description="Filter by document ID")
    raw_file_id: Optional[UUID] = Field(None, description="Filter by source file")
    user_id: Optional[int] = Field(None, description="Filter by user who made corrections")
    correction_type: Optional[CorrectionTypeEnum] = Field(None, description="Filter by correction type")
    page: int = Field(default=1, ge=1, description="Page number")
    page_size: int = Field(default=20, ge=1, le=100, description="Items per page")


# ============================================
# Response schemas
# ============================================

class CorrectionResponse(BaseModel):
    """Response for single document correction"""
    success: bool = Field(description="Whether the correction was successful")
    doc_id: str = Field(description="Document ID that was corrected")
    correction_id: int = Field(description="Correction record ID (for audit)")
    updated_fields: List[str] = Field(description="List of fields that were updated")
    message: str = Field(description="Success/error message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "doc_id": "abc123def456",
                "correction_id": 42,
                "updated_fields": ["first_name", "last_name"],
                "message": "Document updated successfully"
            }
        }


class CascadeCorrectionResponse(BaseModel):
    """Response for cascade main-info correction (propagated to related documents)"""
    success: bool = Field(description="Whether the correction was successful")
    doc_id: str = Field(description="Original document ID that was corrected")
    correction_id: int = Field(description="Correction record ID (for audit)")
    updated_fields: List[str] = Field(description="List of fields that were updated")
    total_updated: int = Field(description="Total number of documents updated (including related)")
    related_doc_ids: List[str] = Field(default_factory=list, description="List of related doc_ids that were also updated")
    message: str = Field(description="Success/error message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "doc_id": "abc123def456",
                "correction_id": 42,
                "updated_fields": ["first_name", "last_name"],
                "total_updated": 3,
                "related_doc_ids": ["xyz789ghi012", "mno345pqr678"],
                "message": "Main info updated successfully (3 documents)"
            }
        }


class BulkCorrectionResponse(BaseModel):
    """Response for bulk document corrections"""
    success: bool = Field(description="Whether all corrections were successful")
    total_requested: int = Field(description="Total corrections requested")
    successful: int = Field(description="Number of successful corrections")
    failed: int = Field(description="Number of failed corrections")
    failed_docs: List[str] = Field(description="List of doc_ids that failed")
    batch_id: Optional[str] = Field(None, description="Batch ID for this bulk operation")
    message: str = Field(description="Summary message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "total_requested": 100,
                "successful": 98,
                "failed": 2,
                "failed_docs": ["doc_id_1", "doc_id_2"],
                "batch_id": "batch-uuid-123",
                "message": "Bulk correction completed: 98/100 successful"
            }
        }


class RemapResponse(BaseModel):
    """Response for field remapping"""
    success: bool = Field(description="Whether remapping was successful")
    doc_id: str = Field(description="Document ID")
    correction_id: int = Field(description="Correction record ID")
    remapped_fields: List[Dict[str, str]] = Field(
        description="List of remapped fields with old and new field names"
    )
    message: str = Field(description="Success/error message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "doc_id": "abc123def456",
                "correction_id": 43,
                "remapped_fields": [
                    {"from": "additional_data.telefon", "to": "phone", "value": "+79001234567"}
                ],
                "message": "Fields remapped successfully"
            }
        }


class DeleteFieldResponse(BaseModel):
    """Response for field deletion"""
    success: bool = Field(description="Whether deletion was successful")
    doc_id: str = Field(description="Document ID")
    correction_id: int = Field(description="Correction record ID")
    deleted_field: str = Field(description="Name of deleted field")
    old_value: Optional[str] = Field(None, description="Value that was deleted")
    message: str = Field(description="Success/error message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "doc_id": "abc123def456",
                "correction_id": 44,
                "deleted_field": "email",
                "old_value": "wrong@email.com",
                "message": "Field deleted successfully"
            }
        }


class CorrectionHistoryItem(BaseModel):
    """Single item in correction history"""
    id: int = Field(description="Correction ID")
    doc_id: str = Field(description="Document ID")
    raw_file_id: Optional[UUID] = Field(None, description="Source file UUID")
    correction_type: CorrectionTypeEnum = Field(description="Type of correction")
    field_name: Optional[str] = Field(None, description="Changed field (for single operations)")
    old_value: Optional[str] = Field(None, description="Old value")
    new_value: Optional[str] = Field(None, description="New value")
    changes_json: Optional[Dict[str, Any]] = Field(None, description="All changes (for bulk)")
    corrected_by_user_id: int = Field(description="User ID who made the correction")
    corrected_by_username: Optional[str] = Field(None, description="Username who made the correction")
    corrected_at: datetime = Field(description="Correction timestamp")
    reason: Optional[str] = Field(None, description="Reason for correction")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": 42,
                "doc_id": "abc123def456",
                "raw_file_id": "550e8400-e29b-41d4-a716-446655440000",
                "correction_type": "field_update",
                "field_name": "first_name",
                "old_value": "Петров",
                "new_value": "Иван",
                "corrected_by_user_id": 1,
                "corrected_by_username": "admin",
                "corrected_at": "2025-01-20T10:30:00Z",
                "reason": "Имя и фамилия перепутаны"
            }
        }


class CorrectionHistoryResponse(BaseModel):
    """Response for correction history query"""
    total: int = Field(description="Total number of corrections matching filters")
    page: int = Field(description="Current page number")
    page_size: int = Field(description="Items per page")
    total_pages: int = Field(description="Total pages")
    items: List[CorrectionHistoryItem] = Field(description="List of corrections")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 150,
                "page": 1,
                "page_size": 20,
                "total_pages": 8,
                "items": []
            }
        }


class DocumentPreview(BaseModel):
    """Preview of a document before/after correction"""
    doc_id: str = Field(description="Document ID")
    current_data: Dict[str, Any] = Field(description="Current document data")
    raw_file_id: Optional[str] = Field(None, description="Source file UUID")

    class Config:
        json_schema_extra = {
            "example": {
                "doc_id": "abc123def456",
                "current_data": {
                    "first_name": "Петров",
                    "last_name": "Иван",
                    "email": "ivan@mail.ru",
                    "phone": "+79001234567",
                    "additional_data": {
                        "telefon": "+79009876543",
                        "company": "ООО Рога и Копыта"
                    }
                },
                "raw_file_id": "550e8400-e29b-41d4-a716-446655440000"
            }
        }


# ============================================
# File-level correction schemas (async via Celery)
# ============================================

class FileCorrectionRequest(BaseModel):
    """Request to correct ALL records from a file"""
    field_updates: Dict[str, Any] = Field(
        ...,
        description="Fields to update: {field_name: new_value}",
        min_length=1
    )
    reason: Optional[str] = Field(
        None,
        max_length=1000,
        description="Reason for the correction"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "field_updates": {
                    "first_name": "Иван",
                    "last_name": "Петров"
                },
                "reason": "Колонки были перепутаны при парсинге файла"
            }
        }


class FileCorrectionTaskResponse(BaseModel):
    """Response when file correction task is queued"""
    task_id: str = Field(description="Celery task ID for status checking")
    raw_file_id: str = Field(description="File UUID being corrected")
    status: str = Field(default="queued", description="Task status: queued")
    message: str = Field(description="Informational message")

    class Config:
        json_schema_extra = {
            "example": {
                "task_id": "abc123-def456-ghi789",
                "raw_file_id": "550e8400-e29b-41d4-a716-446655440000",
                "status": "queued",
                "message": "File correction task queued. Use GET /corrections/task/{task_id} to check status."
            }
        }


class FileColumnRenameRequest(BaseModel):
    """Request to rename a column key in additional_data across ALL records of a file"""
    old_column: str = Field(
        ...,
        description="Current column name (key in additional_data) to rename",
        min_length=1
    )
    new_column: str = Field(
        ...,
        description="New column name to replace the old one",
        min_length=1
    )
    reason: Optional[str] = Field(
        None,
        max_length=1000,
        description="Reason for the rename"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "old_column": "SNILS",
                "new_column": "СНИЛС",
                "reason": "Приведение названия колонки к русскому написанию"
            }
        }


class TaskStatusResponse(BaseModel):
    """Response for task status check"""
    task_id: str = Field(description="Celery task ID")
    status: str = Field(description="Task status: pending, started, success, failure, revoked")
    result: Optional[Dict[str, Any]] = Field(None, description="Task result (when completed)")
    error: Optional[str] = Field(None, description="Error message (when failed)")

    class Config:
        json_schema_extra = {
            "example": {
                "task_id": "abc123-def456-ghi789",
                "status": "success",
                "result": {
                    "status": "success",
                    "message": "Updated 50000 documents",
                    "raw_file_id": "550e8400-e29b-41d4-a716-446655440000",
                    "total_updated": 50000,
                    "total_failed": 0
                },
                "error": None
            }
        }


class CorrectionProgressResponse(BaseModel):
    """Detailed real-time progress for a correction task (from Redis cache)."""
    task_id: str = Field(description="Celery task ID")
    status: str = Field(description="processing | completed | failed")
    operation: Optional[str] = Field(None, description="correct | rename_column")
    raw_file_id: Optional[str] = Field(None, description="Source file UUID")
    total_docs: int = Field(0, description="Total documents to process")
    processed_docs: int = Field(0, description="Documents processed so far")
    updated_docs: int = Field(0, description="Documents successfully updated")
    failed_docs: int = Field(0, description="Documents that failed to update")
    progress_pct: float = Field(0.0, description="Progress percentage (0.0–100.0)")
    started_at: Optional[str] = Field(None, description="ISO timestamp when task started")

    class Config:
        json_schema_extra = {
            "example": {
                "task_id": "abc123-def456-ghi789",
                "status": "processing",
                "operation": "correct",
                "raw_file_id": "550e8400-e29b-41d4-a716-446655440000",
                "total_docs": 50000,
                "processed_docs": 12500,
                "updated_docs": 12498,
                "failed_docs": 2,
                "progress_pct": 25.0,
                "started_at": "2025-01-28T10:00:00Z"
            }
        }
