"""
User endpoints: profile, balance, statistics, request history.
"""
import logging
import secrets
import httpx
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from dependencies import get_db_session, get_current_active_user, get_current_admin_user
from models import WebUser, UserRole, TelegramLinkToken, RegistrationRequest
from services import UserService, DossierService, ExportService
from services import dossier_cache
from services.registration_service import RegistrationService
from config import settings
from schemas import (
    UserProfile,
    UpdateProfileRequest,
    DepositRequest,
    DepositResponse,
    UserRequestsResponse,
    UserStatistics,
    UserRequest,
    UserRequestDetail,
    TelegramLinkResponse
)
from schemas.telegram_v2 import (
    RegistrationRequestsListResponse,
    RegistrationRequestSchema,
    ApproveRegistrationRequest,
    ApproveRegistrationResponse,
    RejectRegistrationRequest,
    RejectRegistrationResponse
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["Users"])


@router.get(
    "/profile",
    response_model=UserProfile,
    summary="Get user profile",
    description="Get current user profile information."
)
async def get_profile(
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get current user profile.

    Returns user information including balance, free requests, role, etc.
    """
    user_service = UserService(db)
    user = await user_service.get_user_profile(current_user.id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    return UserProfile(
        id=user.id,
        username=user.username,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        role=user.role.value,
        balance=user.balance,
        free_requests_count=user.free_requests_count,
        registration_date=user.registration_date,
        is_blocked=user.is_blocked
    )


@router.put(
    "/profile",
    response_model=UserProfile,
    summary="Update user profile",
    description="Update user profile information (email, first name, last name)."
)
async def update_profile(
    update_request: UpdateProfileRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update user profile.

    - **email**: New email address (optional)
    - **first_name**: New first name (optional)
    - **last_name**: New last name (optional)

    Returns updated user profile.
    """
    user_service = UserService(db)

    try:
        user = await user_service.update_profile(
            user_id=current_user.id,
            email=update_request.email,
            first_name=update_request.first_name,
            last_name=update_request.last_name
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )

        logger.info(f"Profile updated for user: {user.username}")

        return UserProfile(
            id=user.id,
            username=user.username,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            role=user.role.value,
            balance=user.balance,
            free_requests_count=user.free_requests_count,
            registration_date=user.registration_date,
            is_blocked=user.is_blocked
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )


@router.post(
    "/balance/deposit",
    response_model=DepositResponse,
    summary="Deposit balance",
    description="Add funds to user account balance."
)
async def deposit_balance(
    deposit_request: DepositRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Deposit amount to user balance.

    - **amount**: Amount to deposit in RUB (must be positive)

    Returns new balance after deposit.
    """
    user_service = UserService(db)

    try:
        new_balance = await user_service.deposit_balance(
            user_id=current_user.id,
            amount=deposit_request.amount
        )

        if new_balance is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )

        logger.info(f"Balance deposited for user {current_user.username}: +{deposit_request.amount} RUB")

        return DepositResponse(
            success=True,
            amount=deposit_request.amount,
            new_balance=new_balance,
            message=f"Successfully deposited {deposit_request.amount} RUB"
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )


@router.get(
    "/requests",
    response_model=UserRequestsResponse,
    summary="Get request history",
    description="Get user's search request history with pagination."
)
async def get_requests(
    page: int = 1,
    page_size: int = 10,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get user request history.

    - **page**: Page number (default: 1)
    - **page_size**: Results per page (default: 10, max: 100)

    Returns paginated list of user requests.
    """
    if page < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Page must be >= 1"
        )

    if page_size < 1 or page_size > 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Page size must be between 1 and 100"
        )

    user_service = UserService(db)
    total, requests, total_pages = await user_service.get_user_requests(
        user_id=current_user.id,
        page=page,
        page_size=page_size
    )

    return UserRequestsResponse(
        total=total,
        requests=[
            UserRequest(
                id=req.id,
                request_type=req.request_type,
                request_cost=req.request_cost,
                status=req.status,
                request_date=req.request_date,
                search_query=req.search_query,
                results_count=req.results_count
            )
            for req in requests
        ],
        page=page,
        page_size=page_size,
        total_pages=total_pages
    )


@router.get(
    "/admin/{user_id}/requests",
    response_model=UserRequestsResponse,
    summary="[Admin] Get user request history",
    description="Get search request history for any user. Admin only."
)
async def admin_get_user_requests(
    user_id: int,
    page: int = 1,
    page_size: int = 10,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get request history for any user (admin only).

    - **user_id**: Target user ID
    - **page**: Page number (default: 1)
    - **page_size**: Results per page (default: 10, max: 100)
    """
    if page < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Page must be >= 1"
        )
    if page_size < 1 or page_size > 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Page size must be between 1 and 100"
        )

    user_service = UserService(db)

    # Verify target user exists
    target_user = await user_service.get_user_profile(user_id)
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User {user_id} not found"
        )

    total, requests, total_pages = await user_service.get_user_requests(
        user_id=user_id,
        page=page,
        page_size=page_size
    )

    return UserRequestsResponse(
        total=total,
        requests=[
            UserRequest(
                id=req.id,
                request_type=req.request_type,
                request_cost=req.request_cost,
                status=req.status,
                request_date=req.request_date,
                search_query=req.search_query,
                results_count=req.results_count
            )
            for req in requests
        ],
        page=page,
        page_size=page_size,
        total_pages=total_pages
    )


@router.get(
    "/requests/{request_id}",
    response_model=UserRequestDetail,
    summary="Get request details",
    description="Get full details of a specific request including the result snapshot."
)
async def get_request_detail(
    request_id: int,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get full details of a single request by ID.

    Returns:
    - Search query (what was searched)
    - Request type and cost
    - Status and date
    - Number of results found
    - Full result snapshot (as returned at the time of the original search)

    Access is restricted to the owner of the request.
    """
    user_service = UserService(db)
    req = await user_service.get_request_detail(
        user_id=current_user.id,
        request_id=request_id
    )

    if not req:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Request not found"
        )

    return UserRequestDetail(
        id=req.id,
        request_type=req.request_type,
        request_cost=req.request_cost,
        status=req.status,
        request_date=req.request_date,
        search_query=req.search_query,
        results_count=req.results_count,
        has_results=bool(req.results_count and req.results_count > 0),
        result_snapshot=req.result_snapshot
    )


@router.get(
    "/requests/{request_id}/dossier",
    summary="Download dossier from history",
    description=(
        "Download the dossier file (PDF, DOCX, or TXT) for a completed dossier request. "
        "The file is served from disk cache if previously generated; "
        "otherwise it is rebuilt from the stored snapshot (no LLM call, no extra charge)."
    ),
)
async def download_dossier_from_history(
    request_id: int,
    export_format: str = Query(
        "pdf",
        alias="format",
        description="Export format: 'pdf', 'docx', or 'txt'",
    ),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    fmt = export_format.lower().strip()
    if fmt not in ("pdf", "txt", "docx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid format. Supported values: 'pdf', 'txt', 'docx'.",
        )

    user_service = UserService(db)
    req = await user_service.get_request_detail(
        user_id=current_user.id,
        request_id=request_id,
    )
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")

    if req.request_type != "dossier":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This request is not a dossier request",
        )

    snapshot = req.result_snapshot or {}
    entity_id = snapshot.get("person_id")
    dossier_text = snapshot.get("dossier", "")

    # Fallback for old cache-hit history entries where snapshot was never saved:
    # check_and_deduct_balance stores the raw entity_id in search_query.
    # These entries have no spaces (no display name was set yet).
    if not entity_id and req.search_query:
        sq = req.search_query.strip()
        if sq and " " not in sq:
            entity_id = sq

    if not entity_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Person ID not found in request snapshot",
        )

    # ── If dossier_text is missing, try the text cache ──────────────────
    if not dossier_text:
        from services import dossier_cache as _dc
        dossier_text = _dc.get_text(entity_id) or ""

    # ── Fetch person data for file sections ────────────────────────────
    # Prefer the cached person_data (saved at dossier generation time) so
    # source_files count matches what was originally shown to the user.
    from services import dossier_cache as _dc
    person_data = _dc.get_person_data(entity_id)
    if not person_data:
        person_data = await _fetch_person_data_for_export(entity_id)
    if not person_data:
        person_data = {}

    # ── Rebuild file from stored dossier text (no LLM call) ───────────
    try:
        content = _build_dossier_file(fmt, entity_id, dossier_text, person_data)
        logger.info(
            f"[HISTORY DOSSIER] User '{current_user.username}' "
            f"rebuilt dossier #{request_id} as {fmt.upper()}"
        )
        return _make_dossier_response(content, fmt, entity_id)

    except ImportError as e:
        logger.error(f"[HISTORY DOSSIER] Missing library: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PDF generation library is not available. Please contact support.",
        )
    except Exception as e:
        logger.error(f"[HISTORY DOSSIER] File generation failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Dossier file generation failed.",
        )


# ── Helpers used by the history dossier endpoint ─────────────────────────────

async def _fetch_person_data_for_export(entity_id: str) -> dict | None:
    """Fetch merged person data from gateway (cascade → fallback simple search)."""
    from services import SearchService
    cascade_url = f"{settings.gateway_url}/cascade/search"
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                cascade_url,
                json={"person_id": entity_id, "cascade_mode": "quick"},
            )
            resp.raise_for_status()
            raw = resp.json()
            if raw.get("success") and raw.get("result", {}).get("entity"):
                return raw["result"]["entity"]
    except Exception as e:
        logger.warning(f"[HISTORY DOSSIER] Cascade search failed for {entity_id}: {e}")

    try:
        search_service = SearchService()
        gw = await search_service.search_by_person_id(person_id=entity_id)
        results = gw.get("results", [])
        if results:
            first = results[0]
            return first.get("_source") or first.get("source") or first
    except Exception as e:
        logger.warning(f"[HISTORY DOSSIER] Fallback search failed for {entity_id}: {e}")

    return None


_MEDIA_TYPES = {
    "pdf":  "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt":  "text/plain; charset=utf-8",
}


def _build_dossier_file(fmt: str, entity_id: str, dossier_text: str, person_data: dict) -> bytes:
    if fmt == "txt":
        return ExportService.generate_txt(entity_id, dossier_text, person_data)
    if fmt == "docx":
        return ExportService.generate_docx(entity_id, dossier_text, person_data)
    return ExportService.generate_pdf(entity_id, dossier_text, person_data)


def _make_dossier_response(content: bytes, fmt: str, entity_id: str) -> Response:
    return Response(
        content=content,
        media_type=_MEDIA_TYPES[fmt],
        headers={"Content-Disposition": f'attachment; filename="dossier_{entity_id}.{fmt}"'},
    )


@router.get(
    "/statistics",
    response_model=UserStatistics,
    summary="Get user statistics",
    description="Get user's search statistics and spending summary."
)
async def get_statistics(
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get user statistics.

    Returns:
    - Total requests made
    - Free requests used
    - Paid requests used
    - Total amount spent
    - Current balance
    - Free requests remaining
    """
    user_service = UserService(db)
    stats = await user_service.get_user_statistics(current_user.id)

    if not stats:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    return UserStatistics(**stats)


@router.post(
    "/link-telegram",
    response_model=TelegramLinkResponse,
    summary="Generate Telegram link",
    description="Generate deep link for linking Telegram account to current user."
)
async def link_telegram(
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Generate deep link for linking Telegram account.

    Creates a secure token and returns a deep link to the Telegram bot.
    User clicks the link to open Telegram and link their account.

    Token expires in 15 minutes.
    """
    # Check if user already has Telegram linked
    if current_user.telegram_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Telegram account is already linked to this account."
        )

    # Invalidate any existing unused tokens for this user
    existing_tokens_result = await db.execute(
        select(TelegramLinkToken).where(
            TelegramLinkToken.user_id == current_user.id,
            TelegramLinkToken.is_used == False
        )
    )
    for token in existing_tokens_result.scalars():
        token.is_used = True  # Mark as used to invalidate

    # Generate secure token
    token = secrets.token_urlsafe(32)  # 43 chars URL-safe

    # Create token record
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
    link_token = TelegramLinkToken(
        user_id=current_user.id,
        token=token,
        expires_at=expires_at
    )

    db.add(link_token)
    await db.commit()

    # Generate deep link
    telegram_bot_username = settings.telegram_bot_username
    deep_link = f"https://t.me/{telegram_bot_username}?start=link_{token}"

    logger.info(
        f"Telegram link token generated for user {current_user.username} (ID: {current_user.id}). "
        f"Expires at: {expires_at}"
    )

    return TelegramLinkResponse(
        deep_link=deep_link,
        expires_in=900,  # 15 minutes in seconds
        message="Click the link to open Telegram and link your account. Link expires in 15 minutes."
    )


# ============================================================================
# Admin Endpoints - Registration Management (Telegram V2)
# ============================================================================

async def require_admin(current_user: WebUser = Depends(get_current_active_user)):
    """Dependency to ensure user is admin"""
    if current_user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required"
        )
    return current_user


@router.get(
    "/api/admin/registration-requests",
    response_model=RegistrationRequestsListResponse,
    summary="Get registration requests (Admin)",
    description="Get list of registration requests for moderation. Admin only."
)
async def get_registration_requests(
    page: int = 1,
    page_size: int = 20,
    status_filter: str | None = None,
    search: str | None = None,
    db: AsyncSession = Depends(get_db_session),
    admin_user: WebUser = Depends(require_admin)
):
    """
    Get list of registration requests (Admin only).

    Filters:
    - page: Page number (default 1)
    - page_size: Results per page (default 20, max 100)
    - status_filter: Filter by status (pending, approved, rejected)
    - search: Search in telegram_username
    """
    if page < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Page must be >= 1"
        )

    if page_size < 1 or page_size > 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Page size must be between 1 and 100"
        )

    registration_service = RegistrationService(db)
    requests, total = await registration_service.get_registration_requests(
        page=page,
        page_size=page_size,
        status_filter=status_filter,
        search=search
    )

    total_pages = (total + page_size - 1) // page_size

    return RegistrationRequestsListResponse(
        total=total,
        requests=[RegistrationRequestSchema(**req) for req in requests],
        page=page,
        page_size=page_size,
        total_pages=total_pages
    )


@router.post(
    "/api/admin/registration-requests/{request_id}/approve",
    response_model=ApproveRegistrationResponse,
    summary="Approve registration request (Admin)",
    description="Approve registration request and create Web user. Admin only."
)
async def approve_registration_request(
    request_id: int,
    request: ApproveRegistrationRequest,
    db: AsyncSession = Depends(get_db_session),
    admin_user: WebUser = Depends(require_admin)
):
    """
    Approve registration request (Admin only).

    NEW FLOW: Does NOT create WebUser. Only approves request, generates link token,
    and sends link to user. User creates account themselves via frontend.
    """
    import secrets
    from datetime import timedelta, timezone

    # Find registration request
    result = await db.execute(
        select(RegistrationRequest).where(RegistrationRequest.id == request_id)
    )
    registration_request = result.scalar_one_or_none()

    if not registration_request:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Registration request not found"
        )

    if registration_request.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Request already {registration_request.status}"
        )

    telegram_id = registration_request.telegram_id

    # Mark as approved (DON'T create WebUser yet!)
    registration_request.status = "approved"
    registration_request.reviewed_by_admin_id = admin_user.id
    registration_request.reviewed_at = datetime.now(timezone.utc)

    # Generate secure link token
    link_token = secrets.token_urlsafe(32)  # 43 chars URL-safe
    link_token_expires_at = datetime.now(timezone.utc) + timedelta(hours=24)

    # Save token to registration request
    registration_request.link_token = link_token
    registration_request.link_token_expires_at = link_token_expires_at
    registration_request.link_token_used = False

    await db.commit()

    # Generate link URL
    link_url = f"{settings.frontend_url}/setup?token={link_token}"

    # Send notification to bot with link_url
    try:
        telegram_bot_url = settings.telegram_bot_internal_url
        notification_url = f"{telegram_bot_url}/internal/notify-registration-approved"

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                notification_url,
                json={
                    "telegram_id": telegram_id,
                    "username": None,  # No username yet - user will create it
                    "temp_password": None,
                    "link_url": link_url
                },
                headers={"X-Internal-API-Key": settings.internal_api_key}
            )
            response.raise_for_status()

        logger.info(
            f"Registration approved and link sent: "
            f"request_id={request_id}, telegram_id={telegram_id}, link_url={link_url}"
        )

    except Exception as e:
        logger.error(
            f"Failed to send approval notification to Telegram bot: {e}",
            exc_info=True
        )
        # Don't fail the request, registration is approved
        # Admin can manually notify user if needed

    return ApproveRegistrationResponse(
        success=True,
        user_id=None,  # No user created yet
        telegram_id=telegram_id,
        username=None,
        message="Registration approved. Link sent to user."
    )


@router.post(
    "/api/admin/registration-requests/{request_id}/reject",
    response_model=RejectRegistrationResponse,
    summary="Reject registration request (Admin)",
    description="Reject registration request with optional reason. Admin only."
)
async def reject_registration_request(
    request_id: int,
    request: RejectRegistrationRequest,
    db: AsyncSession = Depends(get_db_session),
    admin_user: WebUser = Depends(require_admin)
):
    """
    Reject registration request (Admin only).

    Sends rejection notification to Telegram bot.
    """
    registration_service = RegistrationService(db)

    # Reject request
    success, error_msg, telegram_id = await registration_service.reject_request(
        request_id=request_id,
        admin_id=admin_user.id,
        reason=request.reason
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_msg
        )

    # Send notification to Telegram bot
    try:
        telegram_bot_url = settings.telegram_bot_internal_url
        notification_url = f"{telegram_bot_url}/internal/notify-registration-rejected"

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                notification_url,
                json={
                    "telegram_id": telegram_id,
                    "reason": request.reason
                },
                headers={"X-Internal-API-Key": settings.internal_api_key}
            )
            response.raise_for_status()

        logger.info(
            f"Registration rejected and notification sent: "
            f"request_id={request_id}, telegram_id={telegram_id}, reason={request.reason}"
        )

    except Exception as e:
        logger.error(
            f"Failed to send rejection notification to Telegram bot: {e}",
            exc_info=True
        )
        # Don't fail the request, rejection was successful
        # Admin can manually notify user if needed

    return RejectRegistrationResponse(
        success=True,
        telegram_id=telegram_id,
        reason=request.reason,
        message="Registration rejected successfully. User will be notified via Telegram."
    )
