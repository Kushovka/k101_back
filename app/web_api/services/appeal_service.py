"""
Service for managing user appeals (general support tickets).
"""
import logging
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from models import UserAppeal, AppealCategory, AppealStatus, AppealSource, WebUser

logger = logging.getLogger(__name__)

CATEGORY_LABELS = {
    "general": "Общий вопрос",
    "billing": "Вопрос по оплате",
    "technical": "Техническая проблема",
    "data_error": "Ошибка в данных",
    "other": "Другое",
}


class AppealService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_appeal(
        self,
        category: str,
        subject: str,
        message: str,
        web_user_id: Optional[int] = None,
        telegram_user_id: Optional[int] = None,
        telegram_username: Optional[str] = None,
        source: str = "web",
        entity_id: Optional[str] = None,
    ) -> UserAppeal:
        appeal = UserAppeal(
            web_user_id=web_user_id,
            telegram_user_id=telegram_user_id,
            telegram_username=telegram_username,
            category=AppealCategory(category),
            subject=subject,
            message=message,
            source=AppealSource(source),
            status=AppealStatus.new,
            entity_id=entity_id,
        )
        self.db.add(appeal)
        await self.db.commit()
        await self.db.refresh(appeal)
        logger.info(f"Appeal #{appeal.id} created: category={category}, source={source}")
        return appeal

    async def get_appeal_by_id(self, appeal_id: int) -> Optional[UserAppeal]:
        result = await self.db.execute(
            select(UserAppeal).where(UserAppeal.id == appeal_id)
        )
        return result.scalar_one_or_none()

    async def get_appeals(
        self,
        status: Optional[str] = None,
        category: Optional[str] = None,
        web_user_id: Optional[int] = None,
        source: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[int, List[Dict[str, Any]]]:
        query = select(UserAppeal)
        count_query = select(func.count(UserAppeal.id))

        if status:
            query = query.where(UserAppeal.status == status)
            count_query = count_query.where(UserAppeal.status == status)
        if category:
            query = query.where(UserAppeal.category == category)
            count_query = count_query.where(UserAppeal.category == category)
        if web_user_id:
            query = query.where(UserAppeal.web_user_id == web_user_id)
            count_query = count_query.where(UserAppeal.web_user_id == web_user_id)
        if source:
            query = query.where(UserAppeal.source == source)
            count_query = count_query.where(UserAppeal.source == source)

        total = (await self.db.execute(count_query)).scalar() or 0

        offset = (page - 1) * page_size
        query = query.order_by(UserAppeal.created_at.desc()).offset(offset).limit(page_size)
        appeals = (await self.db.execute(query)).scalars().all()

        # Resolve web usernames
        web_user_ids = {a.web_user_id for a in appeals if a.web_user_id}
        admin_ids = {a.reviewed_by_admin_id for a in appeals if a.reviewed_by_admin_id}
        all_ids = web_user_ids | admin_ids

        users_map: Dict[int, str] = {}
        if all_ids:
            rows = (await self.db.execute(
                select(WebUser.id, WebUser.username).where(WebUser.id.in_(all_ids))
            )).all()
            users_map = {row[0]: row[1] for row in rows}

        return total, [self._to_dict(a, users_map) for a in appeals]

    async def get_user_appeals(
        self, web_user_id: int, page: int = 1, page_size: int = 20
    ) -> Tuple[int, List[Dict[str, Any]]]:
        return await self.get_appeals(web_user_id=web_user_id, page=page, page_size=page_size)

    async def review_appeal(
        self,
        appeal_id: int,
        admin_id: int,
        status: str,
        admin_reply: Optional[str] = None,
    ) -> Optional[UserAppeal]:
        appeal = await self.get_appeal_by_id(appeal_id)
        if not appeal:
            return None

        appeal.status = AppealStatus(status)
        appeal.admin_reply = admin_reply
        appeal.reviewed_by_admin_id = admin_id
        appeal.reviewed_at = datetime.now(timezone.utc)

        await self.db.commit()
        await self.db.refresh(appeal)
        logger.info(f"Admin {admin_id} reviewed appeal #{appeal_id}: {status}")
        return appeal

    def _to_dict(self, appeal: UserAppeal, users_map: Dict[int, str]) -> Dict[str, Any]:
        return {
            "id": appeal.id,
            "web_user_id": appeal.web_user_id,
            "username": users_map.get(appeal.web_user_id) if appeal.web_user_id else None,
            "telegram_user_id": appeal.telegram_user_id,
            "telegram_username": appeal.telegram_username,
            "entity_id": appeal.entity_id,
            "category": appeal.category.value,
            "category_label": CATEGORY_LABELS.get(appeal.category.value, appeal.category.value),
            "subject": appeal.subject,
            "message": appeal.message,
            "source": appeal.source.value,
            "status": appeal.status.value,
            "admin_reply": appeal.admin_reply,
            "reviewed_by_admin_id": appeal.reviewed_by_admin_id,
            "admin_username": users_map.get(appeal.reviewed_by_admin_id) if appeal.reviewed_by_admin_id else None,
            "created_at": appeal.created_at,
            "reviewed_at": appeal.reviewed_at,
        }
