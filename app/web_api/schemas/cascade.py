"""
Pydantic schemas for Cascade Search in Web API
"""

from typing import List, Dict, Any, Optional, Literal
from pydantic import BaseModel, Field


# Import from Gateway models (они уже созданы)
# Эти модели можно переиспользовать
class CascadeSearchRequest(BaseModel):
    """Request for Gateway cascade search"""
    # Primary identifiers
    phone: Optional[str] = None
    email: Optional[str] = None
    snils: Optional[str] = None
    ipn: Optional[str] = None
    driver_license: Optional[str] = None
    person_id: Optional[str] = None
    # Vehicle identifiers
    vin: Optional[str] = None
    license_plate: Optional[str] = None
    # Personal info
    name: Optional[str] = None
    birthday: Optional[str] = None
    passport: Optional[str] = None
    gender: Optional[str] = None
    # Location
    address: Optional[str] = None
    city: Optional[str] = None
    # Social
    telegram_username: Optional[str] = None
    # Date range filters
    birthday_from: Optional[str] = None
    birthday_to: Optional[str] = None
    # Cascade params
    cascade_mode: Literal["quick", "full"] = "quick"
    max_depth: Optional[int] = None
    max_total_records: Optional[int] = None
    timeout_seconds: Optional[int] = None
    link_fields: List[str] = Field(
        default=["phone", "email", "snils", "ipn", "name_birthday", "address", "vin", "license_plate"]
    )
    page: int = 1
    page_size: int = 10


class WebAPICascadeSearchRequest(BaseModel):
    """Request model for Web API cascade search (from users)"""

    # Primary identifiers
    phone: Optional[str] = Field(None, description="Телефон для поиска")
    email: Optional[str] = Field(None, description="Email для поиска")
    snils: Optional[str] = Field(None, description="СНИЛС для поиска")
    ipn: Optional[str] = Field(None, description="ИНН для поиска")
    driver_license: Optional[str] = Field(None, description="Водительское удостоверение для поиска")
    person_id: Optional[str] = Field(None, description="Person ID для поиска")

    # Vehicle identifiers
    vin: Optional[str] = Field(None, description="VIN-код автомобиля (17 символов)")
    license_plate: Optional[str] = Field(None, description="Государственный регистрационный номер")

    # Personal info
    name: Optional[str] = Field(None, description="ФИО для поиска")
    birthday: Optional[str] = Field(None, description="Дата рождения (YYYY-MM-DD или DD.MM.YYYY)")
    passport: Optional[str] = Field(None, description="Серия и номер паспорта (например: '4510 123456')")
    gender: Optional[str] = Field(None, description="Пол: male или female (или рус.: м/ж)")

    # Location
    address: Optional[str] = Field(None, description="Адрес для поиска")
    city: Optional[str] = Field(None, description="Город для поиска")

    # Date of birth range filters
    birthday_from: Optional[str] = Field(None, description="Дата рождения ОТ (YYYY-MM-DD), для диапазонного поиска")
    birthday_to: Optional[str] = Field(None, description="Дата рождения ДО (YYYY-MM-DD), для диапазонного поиска")

    # Параметры каскада
    cascade_mode: Literal["quick", "full"] = Field(
        default="quick",
        description="quick: 2-3 уровня (~30 сек), full: до насыщения (до 2 мин)"
    )
    max_depth: Optional[int] = Field(default=None, description="Максимальная глубина каскада (None = auto)")
    max_total_records: Optional[int] = Field(default=None, description="Максимум записей (None = auto: 200 для quick, 1000 для full)")
    timeout_seconds: Optional[int] = Field(default=None, description="Timeout в секундах (None = auto: 30 для quick, 120 для full)")

    # Какие поля использовать для связывания
    link_fields: List[str] = Field(
        default=["phone", "email", "snils", "ipn", "name_birthday", "address", "vin", "license_plate"],
        description="Поля для поиска связей"
    )

    # Pagination
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=100)


class CascadeLevel(BaseModel):
    """Information about one cascade level"""
    depth: int
    identifiers_searched: int
    identifiers_types: Dict[str, int]
    records_found: int
    identifiers_extracted: int
    execution_time_ms: int


class SourceFileInfo(BaseModel):
    """Information about source file"""
    raw_file_id: Optional[str] = None
    file_name: Optional[str] = None
    file_description: Optional[str] = Field(default=None, description="Алиас файла (описание из БД)")
    display_name: Optional[str] = Field(default=None, description="Отображаемое имя (приоритет: file_description > file_name)")
    file_group: Optional[str] = Field(default=None, description="Группа/категория файла")
    upload_date: Optional[str] = None
    row_number: Optional[int] = None
    additional_data: Dict[str, Any] = Field(default_factory=dict)


class CascadeMetadata(BaseModel):
    """Metadata about cascade search"""
    total_levels: int
    link_fields_used: List[str]


class UnifiedEntityDossier(BaseModel):
    """Unified entity dossier - объединенное досье"""
    entity_id: str
    entity_type: str = "person"

    # Единичные поля
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    middle_name: Optional[str] = None
    age: Optional[int] = None
    gender: Optional[str] = None

    # Массивы
    emails: List[str] = Field(default_factory=list)
    phones: List[str] = Field(default_factory=list)
    snils: List[str] = Field(default_factory=list)
    ipn: List[str] = Field(default_factory=list)
    birthdays: List[str] = Field(default_factory=list)
    addresses: List[str] = Field(default_factory=list)
    cities: List[str] = Field(default_factory=list)
    vins: List[str] = Field(default_factory=list, description="VIN-коды автомобилей")
    license_plates: List[str] = Field(default_factory=list, description="Гос. номера автомобилей")

    # Additional data
    additional_data: Dict[str, Any] = Field(default_factory=dict)

    # Source tracking
    source_files: List[SourceFileInfo] = Field(default_factory=list)
    total_sources: int = 0

    # Grouped data by file groups
    grouped_data: Optional[Dict[str, Any]] = Field(default=None, description="Данные сгруппированные по группам файлов")

    # Cascade metadata
    cascade_metadata: CascadeMetadata


class SourcesSummary(BaseModel):
    """Summary of data sources"""
    total_files: int
    total_records: int
    indices_used: List[str]


class CascadeSearchResponse(BaseModel):
    """Response from cascade search"""

    # Объединенное досье
    entity: UnifiedEntityDossier

    # Метаданные каскада
    total_records_found: int
    cascade_depth_reached: int
    search_path: List[CascadeLevel]

    # Timing
    execution_time_ms: int

    # Источники
    sources_summary: SourcesSummary

    # Флаги
    was_saturated: bool
    was_limited: bool

    # Pagination
    page: int = 1
    page_size: int = 10
    total_pages: int = 1

    # Web API specific
    cost: float = Field(description="Стоимость поиска в рублях")
    message: str = Field(default="Cascade search completed")
