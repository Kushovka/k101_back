"""
Pydantic schemas for file upload and status tracking.
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime
from uuid import UUID


class FileUploadResponse(BaseModel):
    """Response after uploading a file"""
    success: bool = Field(description="Whether upload was successful")
    file_id: Optional[UUID] = Field(None, description="File ID in database")
    task_id: Optional[str] = Field(None, description="Celery task ID for tracking")
    file_name: str = Field(description="File name")
    status: str = Field(description="Status: queued, processing, completed, failed, duplicate")
    message: str = Field(description="Status message")
    priority: int = Field(default=100, description="Parsing priority: 1=highest, 100=normal, 999=lowest")

    # Duplicate detection fields
    created: bool = Field(default=True, description="True if new file was created, False if duplicate")
    is_duplicate: bool = Field(default=False, description="True if file is a duplicate (same content hash)")
    duplicate_file_id: Optional[UUID] = Field(None, description="ID of existing file if this is a duplicate")
    existing_status: Optional[str] = Field(None, description="Processing status of existing file if duplicate")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "file_id": "550e8400-e29b-41d4-a716-446655440000",
                "task_id": "celery-task-id-here",
                "file_name": "database_2024.csv",
                "status": "queued",
                "message": "File uploaded successfully and queued for parsing",
                "priority": 100,
                "created": True,
                "is_duplicate": False,
                "duplicate_file_id": None,
                "existing_status": None
            }
        }


class FileStatusResponse(BaseModel):
    """Response with file processing status"""
    file_id: UUID = Field(description="File ID")
    file_name: str = Field(description="File name")
    file_description: Optional[str] = Field(None, description="File description (alias)")
    processing_status: str = Field(description="Status: uploaded, extracting, extracted, failed")
    progress_percent: Optional[float] = Field(None, description="Progress percentage (0-100)")
    total_rows: Optional[int] = Field(None, description="Total rows to process")
    processed_rows: Optional[int] = Field(None, description="Rows processed so far")
    extracted_entities: Optional[int] = Field(None, description="Entities extracted")
    upload_date: Optional[datetime] = Field(None, description="Upload date")
    processing_started_at: Optional[datetime] = Field(None, description="When parsing started")
    processing_completed_at: Optional[datetime] = Field(None, description="When parsing completed")
    error_message: Optional[str] = Field(None, description="Error message if failed")
    error_code: Optional[str] = Field(None, description="Machine-readable error code (e.g. INVALID_FILE_FORMAT, EMPTY_FILE, NO_VALID_DATA)")
    task_id: Optional[str] = Field(None, description="Celery task ID")

    # Data quality
    quality_score: Optional[float] = Field(None, description="Fraction of rows with at least one strong identifier (email/phone/snils/ipn). Range 0.0–1.0")
    needs_review: Optional[bool] = Field(None, description="True when quality_score is below the review threshold (40%)")

    # Parsing speed metrics
    parsing_speed_rows_per_sec: Optional[float] = Field(None, description="Parsing speed in rows/second")
    estimated_time_remaining_sec: Optional[int] = Field(None, description="Estimated time remaining in seconds")

    class Config:
        json_schema_extra = {
            "example": {
                "file_id": "550e8400-e29b-41d4-a716-446655440000",
                "file_name": "database_2024.csv",
                "file_description": "База клиентов 2024",
                "processing_status": "extracting",
                "progress_percent": 45.5,
                "total_rows": 1000,
                "processed_rows": 455,
                "extracted_entities": 400,
                "upload_date": "2024-01-15T10:00:00Z",
                "processing_started_at": "2024-01-15T10:01:00Z",
                "task_id": "celery-task-id",
                "parsing_speed_rows_per_sec": 125.5,
                "estimated_time_remaining_sec": 240
            }
        }


class FilesStatisticsResponse(BaseModel):
    """Response with files statistics"""
    total_files: int = Field(description="Total number of files")
    total_size: int = Field(description="Total size in bytes")
    uploaded: int = Field(description="Files uploaded but not yet parsed")
    extracting: int = Field(description="Files currently being parsed")
    extracted: int = Field(description="Files successfully parsed")
    failed: int = Field(description="Files that failed parsing")
    reprocessing: int = Field(default=0, description="Files currently being reprocessed")
    total_rows: Optional[int] = Field(None, description="Total rows across all files")
    total_entities: Optional[int] = Field(None, description="Total entities extracted")
    total_size_mb: float = Field(description="Total size in MB")
    total_size_gb: float = Field(description="Total size in GB")

    class Config:
        json_schema_extra = {
            "example": {
                "total_files": 25,
                "total_size": 2684354560,
                "uploaded": 2,
                "extracting": 1,
                "extracted": 20,
                "failed": 2,
                "total_rows": 50000,
                "total_entities": 42000,
                "total_size_mb": 2560.0,
                "total_size_gb": 2.5
            }
        }


class SupportedExtensionsResponse(BaseModel):
    """Response with list of supported file extensions"""
    extensions: List[str] = Field(description="List of supported file extensions (e.g. ['.csv', '.xlsx'])")
    description: str = Field(description="Human-readable description")

    class Config:
        json_schema_extra = {
            "example": {
                "extensions": [".csv", ".json", ".pdf", ".sql", ".txt", ".xlm", ".xls", ".xlsx", ".xml"],
                "description": "Supported file extensions for upload"
            }
        }


class MultipleFilesUploadResponse(BaseModel):
    """Response after uploading multiple files"""
    success: bool = Field(description="Whether all uploads were successful")
    total_files: int = Field(description="Total number of files uploaded")
    successful: int = Field(description="Number of successfully uploaded files")
    failed: int = Field(description="Number of failed uploads")
    created: int = Field(default=0, description="Number of new files created")
    duplicates: int = Field(default=0, description="Number of duplicate files (skipped)")
    results: List[FileUploadResponse] = Field(description="Individual results for each file")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "total_files": 2,
                "successful": 2,
                "failed": 0,
                "results": [
                    {
                        "success": True,
                        "file_id": "550e8400-e29b-41d4-a716-446655440000",
                        "task_id": "task-1",
                        "file_name": "file1.csv",
                        "status": "queued",
                        "message": "File uploaded successfully",
                        "created": True,
                        "is_duplicate": False
                    },
                    {
                        "success": True,
                        "file_id": "550e8400-e29b-41d4-a716-446655440001",
                        "task_id": None,
                        "file_name": "file2.xlsx",
                        "status": "duplicate",
                        "message": "File already exists (duplicate by content hash)",
                        "created": False,
                        "is_duplicate": True,
                        "duplicate_file_id": "550e8400-e29b-41d4-a716-446655440001",
                        "existing_status": "extracted"
                    }
                ]
            }
        }
