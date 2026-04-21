"""
Pydantic models for request/response validation.
"""
from pydantic import BaseModel, Field, field_validator
from typing import Optional, List, Any, Dict
from datetime import datetime


class SearchRequest(BaseModel):
    """Search request model with pagination"""
    # Primary identifiers
    phone: Optional[str] = Field(default=None, description="Телефон для поиска")
    email: Optional[str] = Field(default=None, description="Email для поиска")
    snils: Optional[str] = Field(default=None, description="СНИЛС для поиска")
    ipn: Optional[str] = Field(default=None, description="ИНН для поиска")
    driver_license: Optional[str] = Field(default=None, description="Водительское удостоверение для поиска")
    person_id: Optional[str] = Field(default=None, description="ID документа в OpenSearch")

    # Vehicle identifiers
    vin: Optional[str] = Field(default=None, description="VIN-код автомобиля (17 символов)")
    license_plate: Optional[str] = Field(default=None, description="Государственный регистрационный номер")

    # Personal info
    name: Optional[str] = Field(default=None, description="ФИО для поиска (минимум имя и фамилия)")
    birthday: Optional[str] = Field(default=None, description="Дата рождения (YYYY-MM-DD или DD.MM.YYYY)")
    passport: Optional[str] = Field(default=None, description="Серия и номер паспорта (например: '4510 123456')")
    gender: Optional[str] = Field(default=None, description="Пол: male или female")

    # Location
    address: Optional[str] = Field(default=None, description="Адрес для поиска")
    city: Optional[str] = Field(default=None, description="Город для поиска")

    # Date of birth filters (range)
    birthday_from: Optional[str] = Field(default=None, description="Дата рождения ОТ (YYYY-MM-DD), для диапазонного поиска")
    birthday_to: Optional[str] = Field(default=None, description="Дата рождения ДО (YYYY-MM-DD), для диапазонного поиска")

    # Pagination
    page: int = Field(default=1, ge=1, description="Номер страницы (начиная с 1)")
    page_size: int = Field(default=10, ge=1, description="Количество результатов на странице")

    class Config:
        json_schema_extra = {
            "example": {
                "name": "Иван Иванов Иванович",
                "birthday": "1990-05-20",
                "passport": "4510 123456",
                "phone": "+79001234567",
                "email": "ivan@mail.ru",
                "page": 1,
                "page_size": 10
            }
        }


class SearchResult(BaseModel):
    """Single search result"""
    id: str = Field(alias="_id", description="Document ID")
    source: Dict[str, Any] = Field(alias="_source", description="Document source data")
    score: Optional[float] = Field(default=None, alias="_score", description="Relevance score")

    class Config:
        populate_by_name = True


class SearchResponse(BaseModel):
    """Search response model with pagination"""
    count: int = Field(description="Total number of results")
    results: List[SearchResult] = Field(description="List of search results")
    page: int = Field(description="Current page number")
    page_size: int = Field(description="Number of results per page")
    total_pages: int = Field(description="Total number of pages")


class FileUploadResult(BaseModel):
    """Result of a single file upload"""
    filename: str
    status: str = Field(description="Status: queued, processing, completed, failed")
    task_id: Optional[str] = Field(default=None, description="Celery task ID for tracking")
    detail: Optional[str] = Field(default=None)
    data: Optional[Dict[str, Any]] = Field(default=None)


class TaskStatusResponse(BaseModel):
    """Task status response"""
    task_id: str = Field(description="Celery task ID")
    status: str = Field(description="Status: PENDING, STARTED, SUCCESS, FAILURE, RETRY")
    result: Optional[Any] = Field(default=None, description="Task result if completed")
    error: Optional[str] = Field(default=None, description="Error message if failed")
    progress: Optional[Dict[str, Any]] = Field(default=None, description="Progress information")


class HealthCheckResponse(BaseModel):
    """Health check response"""
    status: str = Field(description="Service status: healthy, degraded, unhealthy")
    service: str = Field(description="Service name")
    dependencies: Dict[str, str] = Field(default_factory=dict, description="Status of dependencies")
    version: str = Field(default="1.0.0", description="API version")


# ============================================
# Chunked Upload Models
# ============================================

class CreateUploadSessionRequest(BaseModel):
    """Request to create a chunked upload session"""
    file_name: str = Field(description="Name of the file to upload")
    file_size: int = Field(description="Total size of the file in bytes", gt=0)
    file_type: str = Field(description="File type: csv, xlsx, json, txt, pdf, sql")
    total_chunks: int = Field(description="Total number of chunks", gt=0)
    chunk_size: int = Field(description="Size of each chunk in bytes", gt=0)
    file_hash: Optional[str] = Field(default=None, description="SHA256 hash of the entire file (optional, for verification)")

    class Config:
        json_schema_extra = {
            "example": {
                "file_name": "large_database.csv",
                "file_size": 47244640256,  # 44GB
                "file_type": "csv",
                "total_chunks": 440,  # 100MB chunks
                "chunk_size": 104857600,  # 100MB
                "file_hash": "a1b2c3d4e5f6..."
            }
        }


class CreateUploadSessionResponse(BaseModel):
    """Response after creating upload session"""
    session_id: str = Field(description="Unique session ID")
    file_name: str
    total_chunks: int
    uploaded_chunks: int
    status: str = Field(description="Session status: active, assembling, completed, failed, expired")
    created_at: str
    expires_at: str

    class Config:
        json_schema_extra = {
            "example": {
                "session_id": "550e8400-e29b-41d4-a716-446655440000",
                "file_name": "large_database.csv",
                "total_chunks": 440,
                "uploaded_chunks": 0,
                "status": "active",
                "created_at": "2025-01-15T10:00:00",
                "expires_at": "2025-01-16T10:00:00"
            }
        }


class UploadChunkResponse(BaseModel):
    """Response after uploading a chunk"""
    session_id: str
    chunk_number: int
    chunk_id: Optional[str] = None
    chunk_size: int
    chunk_hash: Optional[str] = None
    status: str = Field(description="uploaded or already_uploaded")
    uploaded_at: str
    progress: Dict[str, Any] = Field(description="Upload progress info")

    class Config:
        json_schema_extra = {
            "example": {
                "session_id": "550e8400-e29b-41d4-a716-446655440000",
                "chunk_number": 0,
                "chunk_id": "660e8400-e29b-41d4-a716-446655440001",
                "chunk_size": 104857600,
                "chunk_hash": "md5hash...",
                "status": "uploaded",
                "uploaded_at": "2025-01-15T10:01:00",
                "progress": {
                    "uploaded_chunks": 1,
                    "total_chunks": 440,
                    "percent": 0.23
                }
            }
        }


class SessionStatusResponse(BaseModel):
    """Response for session status query"""
    session_id: str
    file_name: str
    file_size: int
    file_type: str
    total_chunks: int
    uploaded_chunks: int
    progress_percent: float
    status: str
    created_at: str
    expires_at: str
    is_complete: bool
    uploaded_chunk_numbers: List[int]
    missing_chunks: List[int]


class AssembleFileResponse(BaseModel):
    """Response after file assembly"""
    session_id: str
    status: str
    file_name: str
    file_size: int
    file_hash: str
    assembled_at: str
    task_id: Optional[str] = Field(default=None, description="Celery task ID for tracking parsing progress")
    message: str


# ============================================
# Manual Entity Creation Models
# ============================================

class CreateEntityRequest(BaseModel):
    """Request to manually create an entity"""
    # Basic fields
    first_name: Optional[str] = Field(default=None, description="Имя")
    last_name: Optional[str] = Field(default=None, description="Фамилия")
    middle_name: Optional[str] = Field(default=None, description="Отчество")
    email: Optional[str] = Field(default=None, description="Email адрес")
    phone: Optional[str] = Field(default=None, description="Телефон (будет нормализован к формату +7XXXXXXXXXX)")
    age: Optional[int] = Field(default=None, ge=1, le=120, description="Возраст (1-120)")
    gender: Optional[str] = Field(default=None, description="Пол: male, female, или null")

    # Additional data
    additional_data: Optional[Dict[str, Any]] = Field(
        default_factory=dict,
        description="Дополнительные данные (произвольные поля)"
    )

    # Source metadata
    source_description: Optional[str] = Field(
        default="Добавлено вручную",
        description="Описание источника данных"
    )

    @field_validator("gender")
    @classmethod
    def validate_gender(cls, v):
        """Validate gender field"""
        if v and v not in ["male", "female"]:
            raise ValueError("gender должен быть 'male' или 'female'")
        return v

    @field_validator("email")
    @classmethod
    def validate_email(cls, v):
        """Basic email validation"""
        if v:
            import re
            if not re.match(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$", v):
                raise ValueError("Неверный формат email")
        return v

    def model_post_init(self, __context):
        """Validate that at least one identifying field is provided"""
        if not any([self.phone, self.email, (self.first_name and self.last_name)]):
            raise ValueError(
                "Необходимо указать хотя бы один идентификатор: "
                "телефон, email или имя+фамилию"
            )

    class Config:
        json_schema_extra = {
            "example": {
                "first_name": "Иван",
                "last_name": "Иванов",
                "middle_name": "Иванович",
                "email": "ivan@mail.ru",
                "phone": "+79001234567",
                "age": 35,
                "gender": "male",
                "additional_data": {
                    "birthday": "1990-05-20",
                    "passport": "1234 567890",
                    "address": "Москва, ул. Ленина, д. 1",
                    "occupation": "Программист"
                },
                "source_description": "Добавлено администратором вручную"
            }
        }


class CreateEntityResponse(BaseModel):
    """Response after creating an entity"""
    status: str = Field(description="Статус: created, updated, error")
    entity_id: str = Field(description="ID созданной/обновленной сущности (SHA1 hash)")
    action: str = Field(description="Действие: new_entity или merged_with_existing")
    entity: Dict[str, Any] = Field(description="Данные созданной/обновленной сущности")
    message: str = Field(description="Сообщение о результате операции")

    class Config:
        json_schema_extra = {
            "example": {
                "status": "created",
                "entity_id": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
                "action": "new_entity",
                "entity": {
                    "entity_id": "a1b2c3d4e5f6...",
                    "entity_type": "person",
                    "first_name": "Иван",
                    "last_name": "Иванов",
                    "email": "ivan@mail.ru",
                    "phone": "+79001234567",
                    "total_sources": 1
                },
                "message": "Entity успешно создана"
            }
        }
