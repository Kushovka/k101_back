"""
Schemas for chunked (multipart) file upload.
"""
from pydantic import BaseModel, Field
from typing import Optional
from uuid import UUID
from datetime import datetime


# ============================================================================
# Request Schemas
# ============================================================================

class InitChunkedUploadRequest(BaseModel):
    """Request to initialize chunked upload"""
    filename: str = Field(..., description="Original filename")
    file_size: Optional[int] = Field(None, description="Total file size in bytes", ge=1)
    chunk_size: int = Field(209715200, description="Chunk size in bytes (default 200MB)", ge=5242880, le=524288000)
    total_chunks: Optional[int] = Field(None, description="Total number of chunks (calculated if file_size provided)", ge=1)


class UploadChunkRequest(BaseModel):
    """Request to upload a chunk (file data in multipart/form-data)"""
    part_number: int = Field(..., description="Part number (1, 2, 3, ...)", ge=1)


# ============================================================================
# Response Schemas
# ============================================================================

class InitChunkedUploadResponse(BaseModel):
    """Response after initializing chunked upload"""
    upload_id: UUID = Field(..., description="Unique upload ID")
    chunk_size: int = Field(..., description="Chunk size in bytes")
    total_chunks: Optional[int] = Field(None, description="Total number of chunks (if known)")
    expires_at: Optional[str] = Field(None, description="Expiration timestamp (ISO 8601)")
    message: str = Field(..., description="Success message")


class UploadChunkResponse(BaseModel):
    """Response after uploading a chunk"""
    part_number: int = Field(..., description="Part number that was uploaded")
    size: int = Field(..., description="Size of the uploaded chunk in bytes")
    uploaded_chunks: int = Field(..., description="Number of chunks uploaded so far")
    total_chunks: Optional[int] = Field(None, description="Total number of chunks")
    progress_percent: Optional[float] = Field(None, description="Upload progress percentage")
    message: str = Field(..., description="Success message")


class CompleteChunkedUploadResponse(BaseModel):
    """Response after completing chunked upload"""
    success: bool = Field(..., description="Whether the completion was successful")
    upload_id: UUID = Field(..., description="Upload ID")
    file_id: Optional[UUID] = Field(None, description="Raw file ID from Parser")
    task_id: Optional[str] = Field(None, description="Celery task ID for parsing")
    status: str = Field(..., description="Upload status")
    message: str = Field(..., description="Result message")


class AbortChunkedUploadResponse(BaseModel):
    """Response after aborting chunked upload"""
    success: bool = Field(..., description="Whether the abort was successful")
    upload_id: UUID = Field(..., description="Upload ID")
    status: str = Field(..., description="Upload status")
    message: str = Field(..., description="Result message")


class ChunkedUploadInfo(BaseModel):
    """Information about a chunked upload"""
    id: UUID = Field(..., description="Upload ID")
    filename: str = Field(..., description="Original filename")
    file_size: Optional[int] = Field(None, description="Total file size in bytes")
    chunk_size: int = Field(..., description="Chunk size in bytes")
    total_chunks: Optional[int] = Field(None, description="Total number of chunks")
    uploaded_chunks: int = Field(..., description="Number of chunks uploaded")
    progress_percent: Optional[float] = Field(None, description="Upload progress percentage")
    status: str = Field(..., description="Upload status")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")
    expires_at: datetime = Field(..., description="Expiration timestamp")
    completed_at: Optional[datetime] = Field(None, description="Completion timestamp")
    error_message: Optional[str] = Field(None, description="Error message if failed")


class ChunkedUploadListResponse(BaseModel):
    """List of chunked uploads"""
    total: int = Field(..., description="Total number of uploads")
    uploads: list[ChunkedUploadInfo] = Field(..., description="List of uploads")


# ============================================================================
# Status Query Schema
# ============================================================================

class ChunkedUploadStatusResponse(BaseModel):
    """Detailed status of a chunked upload"""
    upload_id: UUID = Field(..., description="Upload ID")
    filename: str = Field(..., description="Original filename")
    file_size: Optional[int] = Field(None, description="Total file size in bytes")
    chunk_size: int = Field(..., description="Chunk size in bytes")
    total_chunks: Optional[int] = Field(None, description="Total number of chunks")
    uploaded_chunks: int = Field(..., description="Number of chunks uploaded")
    missing_chunks: Optional[list[int]] = Field(None, description="List of missing chunk numbers")
    progress_percent: Optional[float] = Field(None, description="Upload progress percentage")
    status: str = Field(..., description="Upload status")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")
    expires_at: datetime = Field(..., description="Expiration timestamp")
    completed_at: Optional[datetime] = Field(None, description="Completion timestamp")
    error_message: Optional[str] = Field(None, description="Error message if failed")
