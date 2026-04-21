"""
Pydantic schemas for file management endpoints.
"""
from pydantic import BaseModel, Field
from typing import Optional, List, Any, Dict
from datetime import datetime
from uuid import UUID


class FileInfo(BaseModel):
    """File information response model"""
    id: UUID = Field(description="Unique file ID")
    file_name: str = Field(description="Original file name")
    file_description: Optional[str] = Field(None, description="User-friendly file description (alias)")
    display_name: str = Field(description="Display name (description if set, otherwise file_name)")
    file_size: int = Field(description="File size in bytes")
    file_type: str = Field(description="File type: csv, xlsx, json, txt, pdf, sql")
    processing_status: str = Field(description="Status: uploaded, extracting, extracted, failed, reprocessing")

    # Upload info
    upload_date: Optional[datetime] = Field(None, description="Upload date")
    uploaded_by_user_id: Optional[int] = Field(None, description="User ID who uploaded the file")

    # Processing info
    processing_started_at: Optional[datetime] = Field(None, description="When parsing started")
    processing_completed_at: Optional[datetime] = Field(None, description="When parsing completed")

    # Statistics
    total_rows: Optional[int] = Field(None, description="Total rows in file")
    valid_rows: Optional[int] = Field(None, description="Valid rows parsed")
    invalid_rows: Optional[int] = Field(None, description="Invalid rows skipped")
    extracted_entities: Optional[int] = Field(None, description="Number of entities extracted")

    # Error info
    error_message: Optional[str] = Field(None, description="Error message if processing failed")
    error_code: Optional[str] = Field(None, description="Machine-readable error code (e.g. INVALID_FILE_FORMAT, EMPTY_FILE, NO_VALID_DATA)")

    # Data quality
    quality_score: Optional[float] = Field(None, description="Fraction of rows with at least one strong identifier (email/phone/snils/ipn). Range 0.0–1.0")
    needs_review: Optional[bool] = Field(None, description="True when quality_score is below the review threshold (40%)")

    # Classification
    file_group: Optional[str] = Field(None, description="File group/category")

    # Storage info
    s3_bucket: Optional[str] = Field(None, description="S3 bucket name")
    s3_key: Optional[str] = Field(None, description="S3 object key")

    # Timestamps
    created_at: datetime = Field(description="Record creation timestamp")
    updated_at: datetime = Field(description="Record update timestamp")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": "550e8400-e29b-41d4-a716-446655440000",
                "file_name": "database_2024.csv",
                "file_description": "База клиентов 2024",
                "display_name": "База клиентов 2024",
                "file_size": 1048576,
                "file_type": "csv",
                "processing_status": "extracted",
                "upload_date": "2024-01-15T10:00:00Z",
                "total_rows": 1000,
                "extracted_entities": 850,
                "quality_score": 0.82,
                "needs_review": False,
                "error_code": None,
                "created_at": "2024-01-15T10:00:00Z",
                "updated_at": "2024-01-15T10:15:00Z"
            }
        }


class FilesListResponse(BaseModel):
    """Response for files list endpoint"""
    total: int = Field(description="Total number of files")
    page: int = Field(description="Current page number")
    page_size: int = Field(description="Number of files per page")
    total_pages: int = Field(description="Total number of pages")
    files: List[FileInfo] = Field(description="List of files")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 25,
                "page": 1,
                "page_size": 10,
                "total_pages": 3,
                "files": [
                    {
                        "id": "550e8400-e29b-41d4-a716-446655440000",
                        "file_name": "database_2024.csv",
                        "file_description": "База клиентов 2024",
                        "display_name": "База клиентов 2024",
                        "file_size": 1048576,
                        "file_type": "csv",
                        "processing_status": "extracted"
                    }
                ]
            }
        }


class UpdateFileDescriptionRequest(BaseModel):
    """Request to update file description (alias)"""
    file_description: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="User-friendly file description (alias)"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "file_description": "База клиентов 2024 (обновлённая)"
            }
        }


class UpdateFileDescriptionResponse(BaseModel):
    """Response after updating file description"""
    success: bool = Field(description="Whether the update was successful")
    file_id: UUID = Field(description="File ID")
    file_description: str = Field(description="New file description")
    message: str = Field(description="Success message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "file_id": "550e8400-e29b-41d4-a716-446655440000",
                "file_description": "База клиентов 2024 (обновлённая)",
                "message": "File description updated successfully"
            }
        }


class UpdateFileGroupRequest(BaseModel):
    """Request to update file group/category"""
    file_group: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="File group/category name"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "file_group": "Телеграм базы"
            }
        }


class UpdateFileGroupResponse(BaseModel):
    """Response after updating file group"""
    success: bool = Field(description="Whether the update was successful")
    file_id: UUID = Field(description="File ID")
    file_group: str = Field(description="New file group")
    message: str = Field(description="Success message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "file_id": "550e8400-e29b-41d4-a716-446655440000",
                "file_group": "Телеграм базы",
                "message": "File group updated successfully"
            }
        }


class FileContentRequest(BaseModel):
    """Request parameters for viewing file content"""
    limit: int = Field(default=100, ge=1, le=1000, description="Max records to return")
    offset: int = Field(default=0, ge=0, description="Number of records to skip")


class RestartFileResponse(BaseModel):
    """Response after restarting file parsing"""
    success: bool = Field(description="Whether the restart was initiated successfully")
    file_id: UUID = Field(description="File ID")
    task_id: Optional[str] = Field(None, description="New Celery task ID")
    status: str = Field(description="New file status")
    message: str = Field(description="Result message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "file_id": "550e8400-e29b-41d4-a716-446655440000",
                "task_id": "abc123-task-id",
                "status": "queued",
                "message": "File reprocessing started successfully"
            }
        }


class FileContentResponse(BaseModel):
    """Response with file content (parsed records)"""
    file_id: UUID = Field(description="File ID")
    file_name: str = Field(description="File name")
    file_description: Optional[str] = Field(None, description="File description (alias)")
    total_records: int = Field(description="Total records in file")
    returned_records: int = Field(description="Number of records returned")
    offset: int = Field(description="Offset used")
    limit: int = Field(description="Limit used")
    records: List[dict] = Field(description="Parsed records from file")

    class Config:
        json_schema_extra = {
            "example": {
                "file_id": "550e8400-e29b-41d4-a716-446655440000",
                "file_name": "database_2024.csv",
                "file_description": "База клиентов 2024",
                "total_records": 1000,
                "returned_records": 10,
                "offset": 0,
                "limit": 10,
                "records": [
                    {
                        "first_name": "Иван",
                        "last_name": "Иванов",
                        "email": "ivan@mail.ru",
                        "phone": "+79001234567"
                    }
                ]
            }
        }


class FileGroupInfo(BaseModel):
    """Information about a file group"""
    name: str = Field(description="Group name")
    total: int = Field(description="Total number of files in this group")

    class Config:
        json_schema_extra = {
            "example": {
                "name": "Документы",
                "total": 1240
            }
        }


class FileGroupsListResponse(BaseModel):
    """Response for file groups list endpoint"""
    groups: List[FileGroupInfo] = Field(description="List of file groups with counts")

    class Config:
        json_schema_extra = {
            "example": {
                "groups": [
                    {"name": "Без группы", "total": 5400},
                    {"name": "Документы", "total": 1240},
                    {"name": "Личная информация", "total": 312},
                    {"name": "Финансы", "total": 89}
                ]
            }
        }


class FilesByGroupResponse(BaseModel):
    """Response for files by group endpoint"""
    files: List[FileInfo] = Field(description="List of files in the group")
    total: int = Field(description="Total number of files in this group")


class FileStatusCount(BaseModel):
    """Count of files for a single status"""
    status: str = Field(description="Processing status name")
    count: int = Field(description="Number of files with this status")


class FilesStatusCountsResponse(BaseModel):
    """Response with file counts per status"""
    total: int = Field(description="Total number of files across all statuses")
    statuses: List[FileStatusCount] = Field(description="Per-status file counts")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 150,
                "statuses": [
                    {"status": "uploaded", "count": 10},
                    {"status": "extracting", "count": 3},
                    {"status": "extracted", "count": 130},
                    {"status": "failed", "count": 5},
                    {"status": "reprocessing", "count": 2}
                ]
            }
        }

    class Config:
        json_schema_extra = {
            "example": {
                "files": [
                    {
                        "id": "54a435b0-902c-43ef-83ba-7179a08a6c01",
                        "file_name": "Alfa-Bank unloading 2022.xlsx",
                        "file_description": None,
                        "display_name": "Alfa-Bank unloading 2022.xlsx",
                        "file_size": 55904359,
                        "file_type": "xlsx",
                        "processing_status": "uploaded",
                        "file_group": "Документы"
                    }
                ],
                "total": 1240
            }
        }

