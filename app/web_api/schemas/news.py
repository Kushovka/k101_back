"""
Pydantic schemas for news/announcements endpoints.
"""
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum


class NewsCategoryEnum(str, Enum):
    planned_update = "planned_update"
    release = "release"
    hotfix = "hotfix"
    maintenance = "maintenance"
    news = "news"


class NewsStatusEnum(str, Enum):
    draft = "draft"
    published = "published"
    archived = "archived"


CATEGORY_LABELS = {
    "planned_update": "Планируемое обновление",
    "release": "Обновление выпущено",
    "hotfix": "Исправление",
    "maintenance": "Технические работы",
    "news": "Новость",
}

STATUS_LABELS = {
    "draft": "Черновик",
    "published": "Опубликовано",
    "archived": "Архив",
}


class CreateNewsRequest(BaseModel):
    title: str = Field(..., min_length=3, max_length=300)
    content: str = Field(..., min_length=10, max_length=50000)
    category: NewsCategoryEnum = NewsCategoryEnum.news
    status: NewsStatusEnum = NewsStatusEnum.draft
    pinned: bool = False
    scheduled_at: Optional[datetime] = Field(
        None,
        description="Planned date/time of the described event (e.g. maintenance window)"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "title": "Обновление системы 2.5 — 25 марта в 03:00",
                "content": "## Что нового\n- Улучшена скорость поиска\n\n## Когда\n25 марта в 03:00 МСК.",
                "category": "planned_update",
                "status": "published",
                "pinned": True,
                "scheduled_at": "2026-03-25T00:00:00Z"
            }
        }


class UpdateNewsRequest(BaseModel):
    title: Optional[str] = Field(None, min_length=3, max_length=300)
    content: Optional[str] = Field(None, min_length=10, max_length=50000)
    category: Optional[NewsCategoryEnum] = None
    status: Optional[NewsStatusEnum] = None
    pinned: Optional[bool] = None
    scheduled_at: Optional[datetime] = None


class PinRequest(BaseModel):
    pinned: bool


class NewsResponse(BaseModel):
    id: int
    title: str
    content: str
    category: NewsCategoryEnum
    category_label: str
    status: NewsStatusEnum
    status_label: str
    pinned: bool
    scheduled_at: Optional[datetime] = None
    created_by_admin_id: Optional[int] = None
    author_username: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    published_at: Optional[datetime] = None
    # Inline stats — always present, no extra requests needed
    comment_count: int = 0
    reactions_summary: Dict[str, Any] = Field(default_factory=dict)

    class Config:
        from_attributes = True


class NewsListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    total_pages: int
    items: List[NewsResponse]


# ── Comments ──────────────────────────────────────────────────────────────────

class AddCommentRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


class CommentResponse(BaseModel):
    id: int
    post_id: int
    user_id: int
    username: Optional[str] = None
    text: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class CommentsListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    total_pages: int
    items: List[CommentResponse]


# ── Reactions ─────────────────────────────────────────────────────────────────

class ReactionTypeEnum(str, Enum):
    like = "like"
    heart = "heart"
    fire = "fire"
    wow = "wow"
    sad = "sad"
    laugh = "laugh"


class SetReactionRequest(BaseModel):
    reaction: ReactionTypeEnum


class ReactionsResponse(BaseModel):
    post_id: int
    total: int
    counts: Dict[str, Any]  # reaction_type -> {count, emoji}
    my_reaction: Optional[str] = None
