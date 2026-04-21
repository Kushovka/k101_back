"""
Pydantic models for Cascade Search

Каскадный поиск - это поиск по связанным данным с автоматической группировкой.
"""

from typing import List, Dict, Any, Optional, Literal
from pydantic import BaseModel, Field
from datetime import datetime


class CascadeSearchRequest(BaseModel):
    """Request model for cascade search"""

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
    birthday: Optional[str] = Field(default=None, description="Дата рождения (YYYY-MM-DD или DD.MM.YYYY)")
    passport: Optional[str] = Field(default=None, description="Серия и номер паспорта (например: '4510 123456')")
    gender: Optional[str] = Field(default=None, description="Пол: male или female")

    # Location
    address: Optional[str] = None
    city: Optional[str] = Field(default=None, description="Город")

    # Date of birth range filters
    birthday_from: Optional[str] = Field(default=None, description="Дата рождения ОТ (YYYY-MM-DD)")
    birthday_to: Optional[str] = Field(default=None, description="Дата рождения ДО (YYYY-MM-DD)")

    # Параметры каскада
    cascade_mode: Literal["quick", "full"] = Field(
        default="quick",
        description="Quick: 2-3 уровня (~30 сек), Full: до насыщения (до 2 мин)"
    )
    max_depth: Optional[int] = Field(
        default=None,
        description="Максимальная глубина каскада. None = auto (2 для quick, 100 для full)"
    )
    max_total_records: Optional[int] = Field(
        default=None,
        description="Максимум записей. None = auto (200 для quick, 1000 для full)"
    )
    timeout_seconds: Optional[int] = Field(
        default=None,
        description="Timeout в секундах. None = auto (30 для quick, 120 для full)"
    )

    # Какие поля использовать для связывания
    link_fields: List[str] = Field(
        default=["phone", "snils", "ipn", "vin", "license_plate"],
        description="Поля для поиска связей: phone, email, snils, ipn, name_birthday, address, vin, license_plate. "
                    "Email, address и name_birthday намеренно исключены по умолчанию — они дают ложные связи между разными людьми."
    )

    # Pagination (для финального результата, если будет много entities)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=100)


class CascadeLevel(BaseModel):
    """Information about one cascade level"""

    depth: int = Field(description="Уровень каскада (0 = начальный поиск)")
    identifiers_searched: int = Field(description="Сколько идентификаторов искали на этом уровне")
    identifiers_types: Dict[str, int] = Field(
        description="Типы идентификаторов: {'phone': 3, 'email': 2, ...}"
    )
    records_found: int = Field(description="Сколько новых записей нашли")
    identifiers_extracted: int = Field(description="Сколько новых идентификаторов извлекли")
    execution_time_ms: int = Field(description="Время выполнения уровня в миллисекундах")


class SourceFileInfo(BaseModel):
    """Information about source file"""

    raw_file_id: Optional[str] = None
    doc_id: Optional[str] = Field(default=None, description="OpenSearch document ID from parsed_files (for corrections API)")
    file_name: Optional[str] = None
    file_description: Optional[str] = Field(default=None, description="Алиас файла (описание из БД)")
    display_name: Optional[str] = Field(default=None, description="Отображаемое имя (приоритет: file_description > file_name)")
    file_group: Optional[str] = Field(default=None, description="Группа/категория файла")
    upload_date: Optional[str] = None
    row_number: Optional[int] = None
    additional_data: Dict[str, Any] = Field(default_factory=dict)


class CascadeMetadata(BaseModel):
    """Metadata about cascade search"""

    total_levels: int = Field(description="Сколько уровней каскада выполнено")
    link_fields_used: List[str] = Field(description="Какие поля использовались для связывания")


class UnifiedEntityDossier(BaseModel):
    """Unified entity dossier - объединенное досье о человеке"""

    entity_id: str
    entity_type: str = "person"

    # Единичные поля (берем первое непустое значение)
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    middle_name: Optional[str] = None
    age: Optional[int] = None
    gender: Optional[str] = None

    # Массивы (все уникальные значения)
    emails: List[str] = Field(default_factory=list)
    phones: List[str] = Field(default_factory=list)
    snils: List[str] = Field(default_factory=list)
    ipn: List[str] = Field(default_factory=list)
    driver_licenses: List[str] = Field(default_factory=list)
    passports: List[str] = Field(default_factory=list)
    birthdays: List[str] = Field(default_factory=list)
    addresses: List[str] = Field(default_factory=list)
    cities: List[str] = Field(default_factory=list)

    # Vehicle identifiers
    vins: List[str] = Field(default_factory=list, description="VIN-коды автомобилей")
    license_plates: List[str] = Field(default_factory=list, description="Гос. номера автомобилей")

    # Additional data (объединенные дополнительные поля)
    additional_data: Dict[str, Any] = Field(default_factory=dict)

    # Source tracking
    source_files: List[SourceFileInfo] = Field(default_factory=list)
    total_sources: int = 0

    # Cascade metadata
    cascade_metadata: CascadeMetadata


class SourcesSummary(BaseModel):
    """Summary of data sources"""

    total_files: int = Field(description="Количество уникальных файлов")
    total_records: int = Field(description="Количество записей")
    indices_used: List[str] = Field(description="Какие индексы использовались: entities, parsed_files")


class CascadeSearchResult(BaseModel):
    """Result of cascade search"""

    # Объединенное досье (единственный result)
    entity: UnifiedEntityDossier

    # Метаданные каскада
    total_records_found: int = Field(description="Сколько всего записей нашли")
    cascade_depth_reached: int = Field(description="На каком уровне остановились (0 = только начальный поиск)")
    search_path: List[CascadeLevel] = Field(description="Детали каждого уровня поиска")

    # Timing
    execution_time_ms: int

    # Источники
    sources_summary: SourcesSummary

    # Флаги
    was_saturated: bool = Field(
        description="Достигли насыщения (нет новых связей)"
    )
    was_limited: bool = Field(
        description="Ограничены лимитами (max_records, timeout)"
    )

    # Pagination (если в будущем будет возможность возвращать несколько entities)
    page: int = 1
    page_size: int = 10
    total_pages: int = 1


# Вспомогательные модели для Gateway ответов

class CascadeSearchResponse(BaseModel):
    """Response from Gateway cascade search"""

    success: bool = True
    result: Optional[CascadeSearchResult] = None
    results: Optional[List[CascadeSearchResult]] = None  # Multi-entity response (weak-identifier searches)
    total_entities: Optional[int] = None  # Total distinct persons found (before pagination)
    error: Optional[str] = None
    message: str = "Cascade search completed"
