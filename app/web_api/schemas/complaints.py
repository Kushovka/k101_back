"""
Pydantic schemas for data complaints endpoints.
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime
from enum import Enum


class ComplaintStatusEnum(str, Enum):
    """Complaint status enum for API"""
    pending = "pending"
    reviewed = "reviewed"
    resolved = "resolved"
    rejected = "rejected"


# ============================================
# Request schemas
# ============================================

class CreateComplaintRequest(BaseModel):
    """Request to create a new data complaint"""
    doc_id: str = Field(
        ...,
        max_length=64,
        description="OpenSearch document ID"
    )
    field_name: Optional[str] = Field(
        None,
        max_length=255,
        description="Specific field name (null = complaint about whole record)"
    )
    message: str = Field(
        ...,
        min_length=10,
        max_length=2000,
        description="Description of the problem"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "doc_id": "abc123def456",
                "field_name": "phone",
                "message": "Номер телефона указан неверно, принадлежит другому человеку"
            }
        }


class ReviewComplaintRequest(BaseModel):
    """Request to review (resolve/reject) a complaint"""
    status: ComplaintStatusEnum = Field(
        ...,
        description="New status: resolved or rejected"
    )
    admin_comment: Optional[str] = Field(
        None,
        max_length=2000,
        description="Admin comment on the complaint"
    )
    correction_id: Optional[int] = Field(
        None,
        description="Link to correction made (if resolved with a correction)"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "status": "resolved",
                "admin_comment": "Данные исправлены, спасибо за обращение",
                "correction_id": 42
            }
        }


# ============================================
# Response schemas
# ============================================

class ComplaintResponse(BaseModel):
    """Response for a single complaint"""
    id: int = Field(description="Complaint ID")
    doc_id: str = Field(description="OpenSearch document ID")
    field_name: Optional[str] = Field(None, description="Specific field name")
    user_id: int = Field(description="User who submitted the complaint")
    username: Optional[str] = Field(None, description="Username of the complainant")
    message: str = Field(description="Description of the problem")
    status: ComplaintStatusEnum = Field(description="Complaint status")
    reviewed_by_admin_id: Optional[int] = Field(None, description="Admin who reviewed")
    admin_username: Optional[str] = Field(None, description="Admin username")
    admin_comment: Optional[str] = Field(None, description="Admin comment")
    correction_id: Optional[int] = Field(None, description="Linked correction ID")
    created_at: datetime = Field(description="When complaint was created")
    reviewed_at: Optional[datetime] = Field(None, description="When complaint was reviewed")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": 1,
                "doc_id": "abc123def456",
                "field_name": "phone",
                "user_id": 5,
                "username": "user1",
                "message": "Номер телефона указан неверно",
                "status": "pending",
                "reviewed_by_admin_id": None,
                "admin_username": None,
                "admin_comment": None,
                "correction_id": None,
                "created_at": "2025-01-20T10:30:00Z",
                "reviewed_at": None
            }
        }


class ComplaintsListResponse(BaseModel):
    """Paginated list of complaints"""
    total: int = Field(description="Total number of complaints matching filters")
    page: int = Field(description="Current page number")
    page_size: int = Field(description="Items per page")
    total_pages: int = Field(description="Total pages")
    items: List[ComplaintResponse] = Field(description="List of complaints")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 25,
                "page": 1,
                "page_size": 20,
                "total_pages": 2,
                "items": []
            }
        }
