"""
Service for managing platform news and announcements.
"""
import logging
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from models import (
    NewsPost, NewsCategory, NewsStatus, WebUser,
    NewsComment, NewsReaction, NewsReactionType, REACTION_EMOJI,
)
from schemas.news import CATEGORY_LABELS, STATUS_LABELS

logger = logging.getLogger(__name__)


class NewsService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_post(
        self,
        title: str,
        content: str,
        category: str,
        status: str,
        pinned: bool,
        admin_id: Optional[int],
        scheduled_at: Optional[datetime] = None,
    ) -> NewsPost:
        post = NewsPost(
            title=title,
            content=content,
            category=NewsCategory(category),
            status=NewsStatus(status),
            pinned=pinned,
            created_by_admin_id=admin_id,
            scheduled_at=scheduled_at,
            published_at=datetime.now(timezone.utc) if status == "published" else None,
        )
        self.db.add(post)
        await self.db.commit()
        await self.db.refresh(post)
        logger.info(f"NewsPost #{post.id} created by admin {admin_id}: '{title[:50]}'")
        return post

    async def update_post(self, post_id: int, **kwargs) -> Optional[NewsPost]:
        post = await self.get_by_id(post_id)
        if not post:
            return None
        for field, value in kwargs.items():
            if value is None:
                continue
            if field == "category":
                post.category = NewsCategory(value)
            elif field == "status":
                new_status = NewsStatus(value)
                if new_status == NewsStatus.published and post.status != NewsStatus.published:
                    post.published_at = datetime.now(timezone.utc)
                post.status = new_status
            else:
                setattr(post, field, value)
        await self.db.commit()
        await self.db.refresh(post)
        return post

    async def delete_post(self, post_id: int) -> bool:
        post = await self.get_by_id(post_id)
        if not post:
            return False
        await self.db.delete(post)
        await self.db.commit()
        return True

    async def get_by_id(self, post_id: int) -> Optional[NewsPost]:
        result = await self.db.execute(select(NewsPost).where(NewsPost.id == post_id))
        return result.scalar_one_or_none()

    async def get_posts(
        self,
        status: Optional[str] = None,
        category: Optional[str] = None,
        pinned_only: bool = False,
        include_drafts: bool = False,
        page: int = 1,
        page_size: int = 20,
        current_user_id: Optional[int] = None,
    ) -> Tuple[int, List[Dict[str, Any]]]:
        query = select(NewsPost)
        count_query = select(func.count(NewsPost.id))

        if not include_drafts:
            query = query.where(NewsPost.status == NewsStatus.published)
            count_query = count_query.where(NewsPost.status == NewsStatus.published)
        elif status:
            query = query.where(NewsPost.status == status)
            count_query = count_query.where(NewsPost.status == status)

        if category:
            query = query.where(NewsPost.category == category)
            count_query = count_query.where(NewsPost.category == category)

        if pinned_only:
            query = query.where(NewsPost.pinned == True)
            count_query = count_query.where(NewsPost.pinned == True)

        total = (await self.db.execute(count_query)).scalar() or 0

        query = query.order_by(
            NewsPost.pinned.desc(),
            NewsPost.published_at.desc().nullslast(),
            NewsPost.created_at.desc(),
        ).offset((page - 1) * page_size).limit(page_size)

        posts = (await self.db.execute(query)).scalars().all()
        if not posts:
            return total, []

        post_ids = [p.id for p in posts]

        # Batch: author usernames
        admin_ids = {p.created_by_admin_id for p in posts if p.created_by_admin_id}
        users_map: Dict[int, str] = {}
        if admin_ids:
            rows = (await self.db.execute(
                select(WebUser.id, WebUser.username).where(WebUser.id.in_(admin_ids))
            )).all()
            users_map = {r[0]: r[1] for r in rows}

        # Batch: comment counts
        comment_rows = (await self.db.execute(
            select(NewsComment.post_id, func.count(NewsComment.id))
            .where(NewsComment.post_id.in_(post_ids), NewsComment.is_deleted == False)
            .group_by(NewsComment.post_id)
        )).all()
        comment_counts: Dict[int, int] = {r[0]: r[1] for r in comment_rows}

        # Batch: reaction counts
        reaction_rows = (await self.db.execute(
            select(NewsReaction.post_id, NewsReaction.reaction, func.count(NewsReaction.id))
            .where(NewsReaction.post_id.in_(post_ids))
            .group_by(NewsReaction.post_id, NewsReaction.reaction)
        )).all()
        reaction_counts: Dict[int, Dict[str, int]] = {}
        for post_id, reaction_type, count in reaction_rows:
            reaction_counts.setdefault(post_id, {})[reaction_type.value] = count

        # Batch: current user's reactions
        my_reactions: Dict[int, str] = {}
        if current_user_id:
            my_rows = (await self.db.execute(
                select(NewsReaction.post_id, NewsReaction.reaction)
                .where(
                    NewsReaction.post_id.in_(post_ids),
                    NewsReaction.user_id == current_user_id,
                )
            )).all()
            my_reactions = {r[0]: r[1].value for r in my_rows}

        return total, [
            self._to_dict(
                p, users_map,
                comment_count=comment_counts.get(p.id, 0),
                reactions_by_type=reaction_counts.get(p.id, {}),
                my_reaction=my_reactions.get(p.id),
            )
            for p in posts
        ]

    # ── Pin / Unpin ───────────────────────────────────────────────────────────

    async def set_pinned(self, post_id: int, pinned: bool) -> Optional[NewsPost]:
        post = await self.get_by_id(post_id)
        if not post:
            return None
        post.pinned = pinned
        await self.db.commit()
        await self.db.refresh(post)
        return post

    # ── Comments ──────────────────────────────────────────────────────────────

    async def add_comment(self, post_id: int, user_id: int, text: str) -> NewsComment:
        comment = NewsComment(post_id=post_id, user_id=user_id, text=text)
        self.db.add(comment)
        await self.db.commit()
        await self.db.refresh(comment)
        logger.info(f"User {user_id} commented on post #{post_id}")
        return comment

    async def delete_comment(self, comment_id: int, requesting_user_id: int, is_admin: bool) -> bool:
        result = await self.db.execute(select(NewsComment).where(NewsComment.id == comment_id))
        comment = result.scalar_one_or_none()
        if not comment or comment.is_deleted:
            return False
        if not is_admin and comment.user_id != requesting_user_id:
            return False
        comment.is_deleted = True
        await self.db.commit()
        return True

    async def get_comments(
        self, post_id: int, page: int = 1, page_size: int = 50
    ) -> Tuple[int, List[Dict[str, Any]]]:
        total = (await self.db.execute(
            select(func.count(NewsComment.id)).where(
                NewsComment.post_id == post_id,
                NewsComment.is_deleted == False,
            )
        )).scalar() or 0

        comments = (await self.db.execute(
            select(NewsComment)
            .where(NewsComment.post_id == post_id, NewsComment.is_deleted == False)
            .order_by(NewsComment.created_at.asc())
            .offset((page - 1) * page_size).limit(page_size)
        )).scalars().all()

        user_ids = {c.user_id for c in comments}
        users_map: Dict[int, str] = {}
        if user_ids:
            rows = (await self.db.execute(
                select(WebUser.id, WebUser.username).where(WebUser.id.in_(user_ids))
            )).all()
            users_map = {r[0]: r[1] for r in rows}

        return total, [
            {
                "id": c.id, "post_id": c.post_id, "user_id": c.user_id,
                "username": users_map.get(c.user_id),
                "text": c.text, "created_at": c.created_at, "updated_at": c.updated_at,
            }
            for c in comments
        ]

    # ── Reactions ─────────────────────────────────────────────────────────────

    async def set_reaction(self, post_id: int, user_id: int, reaction: str) -> Dict[str, Any]:
        result = await self.db.execute(
            select(NewsReaction).where(
                NewsReaction.post_id == post_id, NewsReaction.user_id == user_id,
            )
        )
        existing = result.scalar_one_or_none()
        if existing:
            existing.reaction = NewsReactionType(reaction)
        else:
            self.db.add(NewsReaction(
                post_id=post_id, user_id=user_id, reaction=NewsReactionType(reaction),
            ))
        await self.db.commit()
        return await self.get_reactions(post_id, user_id)

    async def remove_reaction(self, post_id: int, user_id: int) -> bool:
        result = await self.db.execute(
            select(NewsReaction).where(
                NewsReaction.post_id == post_id, NewsReaction.user_id == user_id,
            )
        )
        reaction = result.scalar_one_or_none()
        if not reaction:
            return False
        await self.db.delete(reaction)
        await self.db.commit()
        return True

    async def get_reactions(self, post_id: int, current_user_id: Optional[int] = None) -> Dict[str, Any]:
        rows = (await self.db.execute(
            select(NewsReaction.reaction, func.count(NewsReaction.id))
            .where(NewsReaction.post_id == post_id)
            .group_by(NewsReaction.reaction)
        )).all()

        by_type: Dict[str, int] = {}
        total = 0
        for reaction_type, count in rows:
            by_type[reaction_type.value] = count
            total += count

        my_reaction = None
        if current_user_id:
            row = (await self.db.execute(
                select(NewsReaction.reaction).where(
                    NewsReaction.post_id == post_id, NewsReaction.user_id == current_user_id,
                )
            )).scalar_one_or_none()
            if row:
                my_reaction = row.value

        return {
            "post_id": post_id,
            "total": total,
            "counts": {k: {"count": v, "emoji": REACTION_EMOJI[k]} for k, v in by_type.items()},
            "my_reaction": my_reaction,
        }

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _to_dict(
        self,
        post: NewsPost,
        users_map: Dict[int, str],
        comment_count: int = 0,
        reactions_by_type: Optional[Dict[str, int]] = None,
        my_reaction: Optional[str] = None,
    ) -> Dict[str, Any]:
        reactions_by_type = reactions_by_type or {}
        return {
            "id": post.id,
            "title": post.title,
            "content": post.content,
            "category": post.category.value,
            "category_label": CATEGORY_LABELS.get(post.category.value, post.category.value),
            "status": post.status.value,
            "status_label": STATUS_LABELS.get(post.status.value, post.status.value),
            "pinned": post.pinned,
            "scheduled_at": post.scheduled_at,
            "created_by_admin_id": post.created_by_admin_id,
            "author_username": users_map.get(post.created_by_admin_id) if post.created_by_admin_id else None,
            "created_at": post.created_at,
            "updated_at": post.updated_at,
            "published_at": post.published_at,
            "comment_count": comment_count,
            "reactions_summary": {
                "total": sum(reactions_by_type.values()),
                "counts": {
                    k: {"count": v, "emoji": REACTION_EMOJI[k]}
                    for k, v in reactions_by_type.items()
                },
                "my_reaction": my_reaction,
            },
        }
