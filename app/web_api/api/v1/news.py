"""
News / announcements endpoints.
Read: any authenticated user.
Write: admin/moderator only.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select as sa_select

from dependencies import get_db_session, get_current_active_user, get_current_admin_user
from models import WebUser, UserRole
from services.news_service import NewsService
from schemas.news import (
    CreateNewsRequest,
    UpdateNewsRequest,
    PinRequest,
    NewsResponse,
    NewsListResponse,
    NewsCategoryEnum,
    NewsStatusEnum,
    AddCommentRequest,
    CommentResponse,
    CommentsListResponse,
    SetReactionRequest,
    ReactionsResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/news", tags=["News"])


def _build(item: dict) -> NewsResponse:
    return NewsResponse(**item)


# ── List ──────────────────────────────────────────────────────────────────────

@router.get(
    "",
    response_model=NewsListResponse,
    summary="List news posts",
)
async def list_news(
    category: Optional[NewsCategoryEnum] = Query(None),
    status_filter: Optional[NewsStatusEnum] = Query(None, alias="status"),
    pinned_only: bool = Query(False),
    include_drafts: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    is_admin = current_user.role in (UserRole.admin, UserRole.moderator)

    # Non-admins cannot see drafts
    if include_drafts and not is_admin:
        raise HTTPException(status_code=403, detail="Not authorized")

    service = NewsService(db)
    total, items = await service.get_posts(
        status=status_filter.value if status_filter else None,
        category=category.value if category else None,
        pinned_only=pinned_only,
        include_drafts=include_drafts,
        page=page,
        page_size=page_size,
        current_user_id=current_user.id,
    )
    total_pages = (total + page_size - 1) // page_size if total else 0
    return NewsListResponse(
        total=total, page=page, page_size=page_size,
        total_pages=total_pages, items=[_build(i) for i in items],
    )


# ── Single post ───────────────────────────────────────────────────────────────

@router.get(
    "/{post_id}",
    response_model=NewsResponse,
    summary="Get a single news post",
)
async def get_news_post(
    post_id: int,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    is_admin = current_user.role in (UserRole.admin, UserRole.moderator)

    post = await service.get_by_id(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="News post not found")
    if post.status.value == "draft" and not is_admin:
        raise HTTPException(status_code=404, detail="News post not found")

    users_map = {}
    if post.created_by_admin_id:
        row = (await db.execute(
            sa_select(WebUser.id, WebUser.username).where(WebUser.id == post.created_by_admin_id)
        )).first()
        if row:
            users_map[row[0]] = row[1]

    reactions = await service.get_reactions(post_id, current_user.id)

    return _build(service._to_dict(
        post, users_map,
        reactions_by_type=reactions["counts"],
        my_reaction=reactions["my_reaction"],
    ))


# ── Admin write ───────────────────────────────────────────────────────────────

@router.post(
    "",
    response_model=NewsResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a news post (admin)",
)
async def create_news_post(
    request: CreateNewsRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    post = await service.create_post(
        title=request.title,
        content=request.content,
        category=request.category.value,
        status=request.status.value,
        pinned=request.pinned,
        admin_id=current_user.id,
        scheduled_at=request.scheduled_at,
    )
    logger.info(f"Admin {current_user.username} created news post #{post.id}")
    users_map = {current_user.id: current_user.username}
    return _build(service._to_dict(post, users_map))


@router.patch(
    "/{post_id}",
    response_model=NewsResponse,
    summary="Update a news post (admin)",
)
async def update_news_post(
    post_id: int,
    request: UpdateNewsRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    updates = request.model_dump(exclude_none=True)
    if "category" in updates:
        updates["category"] = updates["category"].value
    if "status" in updates:
        updates["status"] = updates["status"].value

    post = await service.update_post(post_id, **updates)
    if not post:
        raise HTTPException(status_code=404, detail=f"News post not found: {post_id}")

    logger.info(f"Admin {current_user.username} updated news post #{post_id}")
    users_map = {current_user.id: current_user.username}
    if post.created_by_admin_id and post.created_by_admin_id != current_user.id:
        row = (await db.execute(
            sa_select(WebUser.id, WebUser.username).where(WebUser.id == post.created_by_admin_id)
        )).first()
        if row:
            users_map[row[0]] = row[1]

    return _build(service._to_dict(post, users_map))


@router.delete(
    "/{post_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a news post (admin)",
)
async def delete_news_post(
    post_id: int,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    deleted = await service.delete_post(post_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"News post not found: {post_id}")
    logger.info(f"Admin {current_user.username} deleted news post #{post_id}")


# ── Pin ───────────────────────────────────────────────────────────────────────

@router.post(
    "/{post_id}/pin",
    response_model=NewsResponse,
    summary="Pin or unpin a news post (admin)",
)
async def set_pin(
    post_id: int,
    request: PinRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    post = await service.set_pinned(post_id, pinned=request.pinned)
    if not post:
        raise HTTPException(status_code=404, detail=f"News post not found: {post_id}")
    action = "pinned" if request.pinned else "unpinned"
    logger.info(f"Admin {current_user.username} {action} post #{post_id}")
    users_map = {current_user.id: current_user.username}
    return _build(service._to_dict(post, users_map))


# ── Comments ──────────────────────────────────────────────────────────────────

@router.get(
    "/{post_id}/comments",
    response_model=CommentsListResponse,
    summary="Get comments for a news post",
)
async def get_comments(
    post_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    post = await service.get_by_id(post_id)
    if not post or post.status.value == "draft":
        raise HTTPException(status_code=404, detail="News post not found")

    total, items = await service.get_comments(post_id, page=page, page_size=page_size)
    total_pages = (total + page_size - 1) // page_size if total else 0
    return CommentsListResponse(
        total=total, page=page, page_size=page_size,
        total_pages=total_pages,
        items=[CommentResponse(**i) for i in items],
    )


@router.post(
    "/{post_id}/comments",
    response_model=CommentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a comment to a news post",
)
async def add_comment(
    post_id: int,
    request: AddCommentRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    post = await service.get_by_id(post_id)
    if not post or post.status.value == "draft":
        raise HTTPException(status_code=404, detail="News post not found")

    comment = await service.add_comment(
        post_id=post_id,
        user_id=current_user.id,
        text=request.text,
    )
    return CommentResponse(
        id=comment.id,
        post_id=comment.post_id,
        user_id=comment.user_id,
        username=current_user.username,
        text=comment.text,
        created_at=comment.created_at,
        updated_at=comment.updated_at,
    )


@router.delete(
    "/{post_id}/comments/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a comment (own or admin)",
)
async def delete_comment(
    post_id: int,
    comment_id: int,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    is_admin = current_user.role in (UserRole.admin, UserRole.moderator)
    service = NewsService(db)
    deleted = await service.delete_comment(
        comment_id=comment_id,
        requesting_user_id=current_user.id,
        is_admin=is_admin,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Comment not found or not allowed")


# ── Reactions ─────────────────────────────────────────────────────────────────

@router.get(
    "/{post_id}/reactions",
    response_model=ReactionsResponse,
    summary="Get reactions for a news post",
)
async def get_reactions(
    post_id: int,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    post = await service.get_by_id(post_id)
    if not post or post.status.value == "draft":
        raise HTTPException(status_code=404, detail="News post not found")

    return ReactionsResponse(**(await service.get_reactions(post_id, current_user.id)))


@router.post(
    "/{post_id}/reactions",
    response_model=ReactionsResponse,
    summary="Add or change reaction on a news post",
)
async def set_reaction(
    post_id: int,
    request: SetReactionRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    post = await service.get_by_id(post_id)
    if not post or post.status.value == "draft":
        raise HTTPException(status_code=404, detail="News post not found")

    return ReactionsResponse(**(await service.set_reaction(post_id, current_user.id, request.reaction.value)))


@router.delete(
    "/{post_id}/reactions",
    response_model=ReactionsResponse,
    summary="Remove own reaction from a news post",
)
async def remove_reaction(
    post_id: int,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    service = NewsService(db)
    await service.remove_reaction(post_id, current_user.id)
    return ReactionsResponse(**(await service.get_reactions(post_id, current_user.id)))
