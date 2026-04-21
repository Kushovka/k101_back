"""
Search schemas for request and response validation.
"""
from pydantic import BaseModel, Field, field_validator
from typing import Optional, Dict, Any, List, Union
from utils.validators import InputValidator


class SearchByNameRequest(BaseModel):
    """Search by name request"""
    name: str = Field(..., description="Full name or partial name to search (min 2 characters)")
    page: int = Field(default=1, ge=1, description="Page number (starting from 1)")
    page_size: int = Field(default=10, ge=1, le=100, description="Results per page (max 100)")

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        is_valid, error = InputValidator.validate_name(v)
        if not is_valid:
            raise ValueError(error)
        return v.strip()

    class Config:
        json_schema_extra = {
            "example": {
                "name": "Иван Петров",
                "page": 1,
                "page_size": 10
            }
        }


class SearchByPhoneRequest(BaseModel):
    """Search by phone request"""
    phone: str = Field(..., description="Phone number to search")
    page: int = Field(default=1, ge=1, description="Page number")
    page_size: int = Field(default=10, ge=1, le=100, description="Results per page")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        is_valid, error = InputValidator.validate_phone(v)
        if not is_valid:
            raise ValueError(error)
        return v.strip()

    class Config:
        json_schema_extra = {
            "example": {
                "phone": "+79001234567",
                "page": 1,
                "page_size": 10
            }
        }


class SearchByEmailRequest(BaseModel):
    """Search by email request"""
    email: str = Field(..., description="Email address to search")
    page: int = Field(default=1, ge=1, description="Page number")
    page_size: int = Field(default=10, ge=1, le=100, description="Results per page")

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        is_valid, error = InputValidator.validate_email(v)
        if not is_valid:
            raise ValueError(error)
        return v.strip().lower()

    class Config:
        json_schema_extra = {
            "example": {
                "email": "ivan@example.com",
                "page": 1,
                "page_size": 10
            }
        }


class SearchByIdRequest(BaseModel):
    """Search by person ID request"""
    person_id: str = Field(..., description="Person ID (SHA1 hash)")

    @field_validator("person_id")
    @classmethod
    def validate_person_id(cls, v: str) -> str:
        is_valid, error = InputValidator.validate_person_id(v)
        if not is_valid:
            raise ValueError(error)
        return v.strip()

    class Config:
        json_schema_extra = {
            "example": {
                "person_id": "a94a8fe5ccb19ba61c4c0873d391e987982fbbd3"
            }
        }


class GroupedDataSource(BaseModel):
    """Source file info within grouped data"""
    raw_file_id: Optional[str] = None
    file_name: Optional[str] = None
    display_name: Optional[str] = None


class GroupedDataEntry(BaseModel):
    """One group in grouped_data"""
    group_name: str = Field(..., description="Название группы файлов")
    sources: List[GroupedDataSource] = Field(default_factory=list, description="Файлы-источники в группе")
    fields: Dict[str, Any] = Field(default_factory=dict, description="Поля данных из этой группы")


class GroupedSourceItem(BaseModel):
    """One source file within a group, with per-source fields"""
    raw_file_id: Optional[str] = None
    doc_id: Optional[str] = Field(default=None, description="OpenSearch document ID from parsed_files (for corrections/complaints API)")
    display_name: str = "Unknown"
    upload_date: Optional[str] = None
    fields: Dict[str, Any] = Field(default_factory=dict, description="Per-source data fields")


class GroupedSourceGroup(BaseModel):
    """Group of source files by category"""
    group_name: str
    sources: List[GroupedSourceItem] = Field(default_factory=list)


class PersonResult(BaseModel):
    """Single person search result with full entity data"""
    person_id: str = Field(..., description="Person ID (entity_id or doc_id)")
    entity_id: Optional[str] = Field(default=None, description="Entity ID (same as person_id for entities)")
    entity_type: Optional[str] = Field(default=None, description="Entity type (person/organization)")

    # Names (single values)
    first_name: Optional[str] = Field(default=None, description="First name")
    last_name: Optional[str] = Field(default=None, description="Last name")
    middle_name: Optional[str] = Field(default=None, description="Middle name")

    # Contact info (arrays for full data)
    emails: Optional[List[str]] = Field(default=None, description="Email addresses (array)")
    phones: Optional[List[str]] = Field(default=None, description="Phone numbers (array)")

    # Identifiers (arrays)
    snils: Optional[List[str]] = Field(default=None, description="SNILS numbers (array)")
    ipn: Optional[List[str]] = Field(default=None, description="IPN numbers (array)")
    driver_licenses: Optional[List[str]] = Field(default=None, description="Driver license numbers (array)")

    # Dates (arrays)
    birthdays: Optional[List[str]] = Field(default=None, description="Birthday dates (array)")

    # Location (arrays)
    addresses: Optional[List[str]] = Field(default=None, description="Addresses (array)")
    cities: Optional[List[str]] = Field(default=None, description="Cities (array)")

    # Vehicle data (arrays)
    vins: Optional[List[str]] = Field(default=None, description="VIN codes (array)")
    license_plates: Optional[List[str]] = Field(default=None, description="License plate numbers (array)")

    # Other fields (single values or arrays)
    age: Optional[int] = Field(default=None, description="Age")
    gender: Optional[str] = Field(default=None, description="Gender (male/female)")

    # Metadata
    additional_data: Optional[Dict[str, Any]] = Field(default=None, description="Additional data")
    source_files: Optional[List[Dict[str, Any]]] = Field(default=None, description="Source files information")
    grouped_data: Optional[Dict[str, GroupedDataEntry]] = Field(default=None, description="Данные сгруппированные по группам файлов")
    grouped_sources: Optional[List[GroupedSourceGroup]] = Field(default=None, description="Sources grouped by file category with per-source fields")
    first_seen: Optional[str] = Field(default=None, description="First seen date (entities only)")
    last_updated: Optional[str] = Field(default=None, description="Last updated date (entities only)")
    total_sources: Optional[int] = Field(default=None, description="Total source files count")
    relevance_score: Optional[float] = Field(default=None, description="Search relevance score")

    class Config:
        json_schema_extra = {
            "example": {
                "person_id": "a94a8fe5ccb19ba61c4c0873d391e987982fbbd3",
                "entity_id": "a94a8fe5ccb19ba61c4c0873d391e987982fbbd3",
                "entity_type": "person",
                "first_name": "Иван",
                "last_name": "Петров",
                "middle_name": "Сергеевич",
                "emails": ["ivan@example.com", "ivan.petrov@gmail.com"],
                "phones": ["+79001234567", "+79009999999"],
                "age": 35,
                "gender": "male",
                "birthdays": ["1990-01-15"],
                "addresses": ["г. Москва, ул. Ленина, д. 1", "г. Москва, ул. Пушкина, д. 5"],
                "cities": ["Москва"],
                "snils": ["123-456-789 00"],
                "ipn": ["1234567890"],
                "additional_data": {},
                "source_files": [
                    {
                        "raw_file_id": "550e8400-e29b-41d4-a716-446655440000",
                        "file_name": "clients_2024.csv",
                        "file_description": "База клиентов 2024",
                        "display_name": "База клиентов 2024",
                        "upload_date": "2025-01-01T10:00:00Z",
                        "row_number": 42
                    },
                    {
                        "raw_file_id": "660e8400-e29b-41d4-a716-446655440001",
                        "file_name": "orders.xlsx",
                        "file_description": None,
                        "display_name": "orders.xlsx",
                        "upload_date": "2025-01-15T14:30:00Z",
                        "row_number": 105
                    }
                ],
                "first_seen": "2025-01-01T10:00:00Z",
                "last_updated": "2025-01-20T15:30:00Z",
                "total_sources": 3,
                "relevance_score": 9.5
            }
        }


class SearchResponse(BaseModel):
    """Search response with pagination"""
    total: int = Field(..., description="Total number of results found")
    results: List[PersonResult] = Field(..., description="List of person results")
    page: int = Field(..., description="Current page number")
    page_size: int = Field(..., description="Results per page")
    total_pages: int = Field(..., description="Total number of pages")
    cost: float = Field(..., description="Actual cost charged in RUB (0.0 if a free request was used)")
    free_request_used: bool = Field(default=False, description="Whether a free request was consumed for this search")
    free_requests_remaining: Optional[int] = Field(default=None, description="Remaining free requests after this operation")
    message: str = Field(..., description="Response message")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 5,
                "results": [],
                "page": 1,
                "page_size": 10,
                "total_pages": 1,
                "cost": 0.0,
                "free_request_used": True,
                "free_requests_remaining": 4,
                "message": "Search completed successfully (free request used)"
            }
        }


class DossierRequest(BaseModel):
    """Dossier generation request"""
    person_id: str = Field(..., description="Person ID to generate dossier for")

    @field_validator("person_id")
    @classmethod
    def validate_person_id(cls, v: str) -> str:
        is_valid, error = InputValidator.validate_person_id(v)
        if not is_valid:
            raise ValueError(error)
        return v.strip()

    class Config:
        json_schema_extra = {
            "example": {
                "person_id": "a94a8fe5ccb19ba61c4c0873d391e987982fbbd3"
            }
        }


class DossierResponse(BaseModel):
    """Dossier generation response"""
    person_id: str = Field(..., description="Person ID")
    dossier: str = Field(..., description="Generated dossier text")
    cost: float = Field(..., description="Actual cost charged in RUB (0.0 if a free request was used)")
    free_request_used: bool = Field(default=False, description="Whether a free request was consumed")
    free_requests_remaining: Optional[int] = Field(default=None, description="Remaining free requests after this operation")
    generation_time: float = Field(..., description="Time taken to generate dossier in seconds")

    class Config:
        json_schema_extra = {
            "example": {
                "person_id": "a94a8fe5ccb19ba61c4c0873d391e987982fbbd3",
                "dossier": "Detailed dossier text here...",
                "cost": 15.00,
                "generation_time": 2.5
            }
        }
