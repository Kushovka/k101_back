"""
Pydantic schemas for field mappings (алиасы реквизитов).
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime
from uuid import UUID


class FieldMappingCreate(BaseModel):
    """Request to create a field mapping"""
    raw_file_id: Optional[UUID] = Field(None, description="File ID (null for global mapping)")
    original_field_name: str = Field(..., min_length=1, max_length=255, description="Original field name from file")
    display_name: str = Field(..., min_length=1, max_length=255, description="Human-readable display name")
    field_type: Optional[str] = Field(None, description="Field type: string, number, date, phone, email, etc.")
    description: Optional[str] = Field(None, description="Optional description of the field")
    is_global: bool = Field(default=False, description="Is this a global mapping (applies to all files)")

    class Config:
        json_schema_extra = {
            "example": {
                "raw_file_id": None,
                "original_field_name": "phone_number",
                "display_name": "Телефон",
                "field_type": "phone",
                "description": "Номер телефона клиента",
                "is_global": True
            }
        }


class FieldMappingUpdate(BaseModel):
    """Request to update a field mapping"""
    display_name: Optional[str] = Field(None, min_length=1, max_length=255, description="New display name")
    field_type: Optional[str] = Field(None, description="New field type")
    description: Optional[str] = Field(None, description="New description")

    class Config:
        json_schema_extra = {
            "example": {
                "display_name": "Мобильный телефон",
                "field_type": "phone",
                "description": "Основной контактный телефон"
            }
        }


class FieldMappingResponse(BaseModel):
    """Response with field mapping information"""
    id: int = Field(description="Mapping ID")
    raw_file_id: Optional[UUID] = Field(None, description="File ID (null for global)")
    original_field_name: str = Field(description="Original field name")
    display_name: str = Field(description="Display name")
    field_type: Optional[str] = Field(None, description="Field type")
    description: Optional[str] = Field(None, description="Description")
    is_global: bool = Field(description="Is global mapping")
    created_by_user_id: Optional[int] = Field(None, description="Creator user ID")
    created_at: datetime = Field(description="Creation timestamp")
    updated_at: datetime = Field(description="Update timestamp")

    # Optional file info (from JOIN)
    file_name: Optional[str] = Field(None, description="File name if file-specific mapping")
    file_description: Optional[str] = Field(None, description="File description if file-specific mapping")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": 1,
                "raw_file_id": None,
                "original_field_name": "phone_number",
                "display_name": "Телефон",
                "field_type": "phone",
                "description": "Номер телефона клиента",
                "is_global": True,
                "created_by_user_id": 1,
                "created_at": "2024-01-15T10:00:00Z",
                "updated_at": "2024-01-15T10:00:00Z",
                "file_name": None,
                "file_description": None
            }
        }


class FieldMappingsListResponse(BaseModel):
    """Response with list of field mappings"""
    total: int = Field(description="Total number of mappings")
    mappings: List[FieldMappingResponse] = Field(description="List of field mappings")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 15,
                "mappings": [
                    {
                        "id": 1,
                        "raw_file_id": None,
                        "original_field_name": "phone_number",
                        "display_name": "Телефон",
                        "field_type": "phone",
                        "is_global": True
                    }
                ]
            }
        }


class FieldMappingsBulkCreate(BaseModel):
    """Request to create multiple field mappings at once"""
    mappings: List[FieldMappingCreate] = Field(..., min_length=1, description="List of mappings to create")

    class Config:
        json_schema_extra = {
            "example": {
                "mappings": [
                    {
                        "original_field_name": "tel",
                        "display_name": "Телефон",
                        "field_type": "phone",
                        "is_global": True
                    },
                    {
                        "original_field_name": "mail",
                        "display_name": "Email",
                        "field_type": "email",
                        "is_global": True
                    }
                ]
            }
        }


class FieldMappingsBulkCreateResponse(BaseModel):
    """Response after bulk creating field mappings"""
    created: int = Field(description="Number of mappings created")
    skipped: int = Field(description="Number of mappings skipped (duplicates)")
    mappings: List[FieldMappingResponse] = Field(description="Created mappings")

    class Config:
        json_schema_extra = {
            "example": {
                "created": 2,
                "skipped": 0,
                "mappings": []
            }
        }
