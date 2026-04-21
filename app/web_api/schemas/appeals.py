"""
Pydantic schemas for user appeals endpoints.
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime
from enum import Enum


class AppealCategoryEnum(str, Enum):
    general = "general"
    billing = "billing"
    technical = "technical"
    data_error = "data_error"
    other = "other"


class AppealStatusEnum(str, Enum):
    new = "new"
    in_progress = "in_progress"
    closed = "closed"


CATEGORY_LABELS = {
    "general": "Общий вопрос",
    "billing": "Вопрос по оплате",
    "technical": "Техническая проблема",
    "data_error": "Ошибка в данных",
    "other": "Другое",
}


class CreateAppealRequest(BaseModel):
    category: AppealCategoryEnum = Field(
        AppealCategoryEnum.general,
        description="Category of the appeal"
    )
    subject: str = Field(
        ...,
        min_length=5,
        max_length=200,
        description="Short subject"
    )
    message: str = Field(
        ...,
        min_length=10,
        max_length=3000,
        description="Full message"
    )
    entity_id: Optional[str] = Field(
        None,
        max_length=64,
        description="Entity ID from search results (attach if appeal is about a specific record)"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "category": "billing",
                "subject": "Не зачислился баланс",
                "message": "Оплатил 500 рублей 2 часа назад, баланс не изменился. Транзакция: TX123456"
            }
        }


class ReviewAppealRequest(BaseModel):
    status: AppealStatusEnum = Field(..., description="New status")
    admin_reply: Optional[str] = Field(
        None,
        max_length=3000,
        description="Admin reply to the user"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "status": "closed",
                "admin_reply": "Баланс был зачислен вручную. Спасибо за обращение."
            }
        }


class AppealResponse(BaseModel):
    id: int
    web_user_id: Optional[int] = None
    username: Optional[str] = None
    telegram_user_id: Optional[int] = None
    telegram_username: Optional[str] = None
    entity_id: Optional[str] = None
    category: AppealCategoryEnum
    category_label: str
    subject: str
    message: str
    source: str
    status: AppealStatusEnum
    admin_reply: Optional[str] = None
    reviewed_by_admin_id: Optional[int] = None
    admin_username: Optional[str] = None
    created_at: datetime
    reviewed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class AppealsListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    total_pages: int
    items: List[AppealResponse]
