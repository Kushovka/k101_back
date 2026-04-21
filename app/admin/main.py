"""
K101 Admin Panel - Refactored Version 2.0
Main entry point with improved architecture and extensibility
"""
from fastapi import FastAPI, UploadFile, File, HTTPException, Request, Depends, status, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from typing import List, Optional
import logging
import sys
import os
import asyncio
import json
import httpx
from uuid import UUID
from pathlib import Path
from contextlib import asynccontextmanager
from sqlalchemy.ext.asyncio import AsyncSession

# Import admin modules first (before path modification)
from config import settings
from gateway_service import gateway_service
from dependencies import get_current_admin_user, get_current_admin_user_sse, get_db_session
from schemas import (
    AdminUserListResponse, AdminUserListItem,
    AdminUserDetailResponse, UpdateUserRequest,
    ToggleUserActiveRequest, ToggleUserActiveResponse,
    DeleteUserResponse, CreateUserRequest, CreateUserResponse,
    RegistrationRequestsListResponse, RegistrationRequestItem,
    ApproveRegistrationResponse, RejectRegistrationResponse,
    PricingConfigResponse, UpdatePricingRequest, UpdatePricingResponse,
    SystemStatsResponse, UserStats, RequestStats, FinancialStats,
    PaymentStats, RegistrationStats, FileProcessingStats, OpenSearchStats,
    AdminTopUpRequest, AdminTopUpResponse,
    AdminUserRequestItem, AdminUserRequestsResponse
)

# Now add web_api to Python path for UserService import
web_api_path = Path(__file__).parent.parent / "web_api"
if str(web_api_path) not in sys.path:
    sys.path.insert(0, str(web_api_path))

# Import web_api UserService, AuthService, FileService and RegistrationService
try:
    from services.user_service import UserService
    from models import RequestType
    from services.auth_service import AuthService
    from services.file_service import FileService
    from services.registration_service import RegistrationService
except ImportError as e:
    logging.error(f"Failed to import services from web_api: {e}")
    logging.error(f"sys.path: {sys.path}")
    raise

# Configure logging
logging.basicConfig(
    level=getattr(logging, settings.log_level),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


async def get_opensearch_count(index_name: str) -> int:
    """
    Get document count from OpenSearch index.

    Args:
        index_name: Name of the index (e.g., 'parsed_files', 'entities')

    Returns:
        Document count in the index
    """
    try:
        async with httpx.AsyncClient(auth=settings.opensearch_auth, verify=False) as client:
            url = f"{settings.opensearch_url}/{index_name}/_count"
            response = await client.get(url, timeout=10.0)
            response.raise_for_status()
            data = response.json()
            count = data.get("count", 0)
            logger.debug(f"OpenSearch {index_name} count: {count}")
            return count
    except Exception as e:
        logger.error(f"Failed to get OpenSearch count for {index_name}: {e}")
        return 0


async def get_all_opensearch_indices_count() -> int:
    """
    Get total document count from all OpenSearch indices.

    Returns:
        Total document count across all indices
    """
    try:
        async with httpx.AsyncClient(auth=settings.opensearch_auth, verify=False) as client:
            count_url = f"{settings.opensearch_url}/_count"
            response = await client.get(count_url, timeout=10.0)
            response.raise_for_status()
            total_count = response.json().get("count", 0)
            logger.info(f"Total documents across all OpenSearch indices: {total_count}")
            return total_count
    except Exception as e:
        logger.error(f"Failed to get total OpenSearch count: {e}")
        return 0


async def get_opensearch_indices_size() -> tuple[int, str]:
    """
    Get total store size across all non-system OpenSearch indices.

    Returns:
        Tuple of (size_bytes, human_readable_size)
    """
    try:
        async with httpx.AsyncClient(auth=settings.opensearch_auth, verify=False) as client:
            # bytes=b returns sizes as integers
            indices_url = f"{settings.opensearch_url}/_cat/indices/*,-.*?format=json&bytes=b"
            response = await client.get(indices_url, timeout=10.0)
            response.raise_for_status()
            indices = response.json()

            total_bytes = 0
            for index in indices:
                total_bytes += int(index.get("store.size") or 0)

            # Format human-readable
            size = float(total_bytes)
            for unit in ["B", "KB", "MB", "GB", "TB"]:
                if size < 1024:
                    human = f"{size:.1f} {unit}"
                    break
                size /= 1024
            else:
                human = f"{size:.1f} PB"

            logger.info(f"Total OpenSearch indices size: {total_bytes} bytes ({human})")
            return total_bytes, human
    except Exception as e:
        logger.error(f"Failed to get OpenSearch indices size: {e}")
        return 0, "0 B"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for startup and shutdown"""
    # Startup
    logger.info("=" * 60)
    logger.info(f"Starting {settings.app_name} v{settings.app_version}")
    logger.info(f"Gateway URL: {settings.gateway_url}")
    logger.info(f"Debug mode: {settings.debug}")
    logger.info("=" * 60)

    # Check Gateway health
    health = await gateway_service.health_check()
    if health["status"] == "healthy":
        logger.info("✓ Gateway is healthy")
    else:
        logger.warning(f"⚠ Gateway health check failed: {health.get('error')}")

    yield

    # Shutdown
    logger.info("Shutting down Admin Panel")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Admin panel for K101 ETL system - file uploads, search, and monitoring",
    debug=settings.debug,
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/admin-openapi.json" if settings.debug else None,
    root_path="/admin-api",
    lifespan=lifespan
)

templates = Jinja2Templates(directory=settings.templates_dir)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


# ============================================================================
# UI Endpoints
# ============================================================================

@app.get(
    "/",
    response_class=HTMLResponse,
    tags=["UI"],
    summary="Root page",
    description="Root endpoint - admin UI",
    include_in_schema=False
)
async def root(request: Request):
    """Root endpoint - redirect to admin UI"""
    return templates.TemplateResponse("upload.html", {
        "request": request,
        "version": settings.app_version
    })


@app.get(
    "/admin",
    response_class=HTMLResponse,
    tags=["UI"],
    summary="Admin page",
    description="Main admin page with file upload interface",
    include_in_schema=False
)
async def admin_page(request: Request):
    """Main admin page with file upload interface"""
    return templates.TemplateResponse("upload.html", {
        "request": request,
        "version": settings.app_version,
        "max_files": settings.max_files_per_request,
        "max_size_mb": settings.max_file_size // 1024 // 1024,
        "allowed_extensions": settings.allowed_extensions
    })


# ============================================================================
# API Endpoints
# ============================================================================

@app.post(
    "/admin/upload",
    tags=["File Operations"],
    summary="Upload files for parsing",
    description="Upload files to Gateway for parsing and indexing. **Requires admin authentication.**"
)
async def upload_files(
    files: List[UploadFile] = File(...),
    current_user: dict = Depends(get_current_admin_user)
):
    """
    Upload files to Gateway for parsing and indexing.
    **Requires admin authentication.**

    Args:
        files: List of files to upload
        current_user: Authenticated admin user

    Returns:
        Parse results from Gateway
    """
    logger.info(f"File upload by admin: {current_user.get('username')}")
    try:
        result = await gateway_service.upload_files(files)
        logger.info(f"Successfully uploaded {len(files)} files")
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Unexpected error during file upload: {e}")
        raise HTTPException(status_code=500, detail="Failed to upload files. Please try again or contact support.")


@app.post(
    "/admin/search",
    tags=["Search"],
    summary="Search for person data",
    description="Search for person data via Gateway with pagination. **Requires admin authentication.**"
)
async def search_person(
    name: Optional[str] = None,
    phone: Optional[str] = None,
    email: Optional[str] = None,
    person_id: Optional[str] = None,
    address: Optional[str] = None,
    page: int = Query(1, ge=1, description="Page number (starting from 1)"),
    page_size: int = Query(10, ge=1, le=100, description="Items per page (max 100)"),
    current_user: dict = Depends(get_current_admin_user)
):
    """
    Search for person data via Gateway with pagination.
    **Requires admin authentication.**

    Args:
        name: Person full name
        phone: Phone number
        email: Email address
        person_id: OpenSearch document ID
        address: Address
        page: Page number (default: 1)
        page_size: Items per page (default: 10, max: 100)
        current_user: Authenticated admin user

    Returns:
        Paginated search results
    """
    logger.info(f"Search by admin: {current_user.get('username')} (page {page}, size {page_size})")
    try:
        results = await gateway_service.search(
            name=name,
            phone=phone,
            email=email,
            person_id=person_id,
            address=address,
            page=page,
            page_size=page_size
        )
        return results
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Unexpected error during search: {e}")
        raise HTTPException(status_code=500, detail="Search failed. Please try again or contact support.")


@app.post(
    "/admin/cascade/search",
    tags=["Search"],
    summary="Cascade search for linked data",
    description="Advanced cascade search with automatic grouping of linked data. **Requires admin authentication.**"
)
async def cascade_search_person(
    phone: Optional[str] = None,
    email: Optional[str] = None,
    person_id: Optional[str] = None,
    snils: Optional[str] = None,
    ipn: Optional[str] = None,
    cascade_mode: str = Query("quick", description="quick (2-3 уровня) или full (до насыщения)"),
    max_depth: Optional[int] = Query(None, description="Максимальная глубина каскада"),
    max_total_records: Optional[int] = Query(None, description="Максимум записей"),
    timeout_seconds: Optional[int] = Query(None, description="Timeout в секундах"),
    link_fields: Optional[str] = Query(None, description="Поля для связывания (comma-separated)"),
    page: int = Query(1, ge=1, description="Page number (starting from 1)"),
    page_size: int = Query(10, ge=1, le=100, description="Items per page (max 100)"),
    current_user: dict = Depends(get_current_admin_user)
):
    """
    Cascade Search - поиск по связанным данным с автоматической группировкой.
    **Requires admin authentication.**

    Алгоритм:
    1. Начальный поиск по запросу (phone/email/name/person_id)
    2. Извлечение всех идентификаторов из найденных записей
    3. Итеративный поиск по новым идентификаторам (каскад)
    4. Объединение всех результатов в единое досье

    Режимы:
    - quick: 2-3 уровня, ~30 сек (по умолчанию)
    - full: до насыщения (пока находятся новые связи), до 2 мин

    Результат:
    - Объединенное досье с массивами телефонов, email, адресов и т.д.
    - Информация о глубине каскада и источниках данных
    - Метаданные о выполнении (время, количество записей)

    Args:
        name: Person full name
        phone: Phone number
        email: Email address
        person_id: OpenSearch document ID
        cascade_mode: "quick" or "full"
        max_depth: Maximum cascade depth (optional)
        max_total_records: Maximum records to find (optional)
        timeout_seconds: Timeout in seconds (optional)
        link_fields: Fields to use for linking (comma-separated, optional)
        page: Page number (default: 1)
        page_size: Items per page (default: 10, max: 100)
        current_user: Authenticated admin user

    Returns:
        Cascade search results with unified entity dossier
    """
    logger.info(
        f"Cascade search by admin: {current_user.get('username')} "
        f"(mode: {cascade_mode}, page {page}, size {page_size})"
    )

    # Parse link_fields if provided
    parsed_link_fields = None
    if link_fields:
        parsed_link_fields = [f.strip() for f in link_fields.split(",")]

    try:
        result = await gateway_service.cascade_search(
            phone=phone,
            email=email,
            person_id=person_id,
            snils=snils,
            ipn=ipn,
            cascade_mode=cascade_mode,
            max_depth=max_depth,
            max_total_records=max_total_records,
            timeout_seconds=timeout_seconds,
            link_fields=parsed_link_fields,
            page=page,
            page_size=page_size
        )

        logger.info(
            f"Cascade search completed: {result.get('total_records_found')} records, "
            f"depth {result.get('cascade_depth_reached')}, "
            f"{result.get('execution_time_ms')}ms"
        )

        # Always calculate age from birthdays (ignore stored age - often incorrect)
        entity = result.get("entity", {})
        if entity.get("birthdays"):
            from utils.age_calculator import calculate_age_from_birthdays
            calculated_age = calculate_age_from_birthdays(entity["birthdays"])
            result.setdefault("entity", {})["age"] = calculated_age
        else:
            result.setdefault("entity", {})["age"] = None

        # Build grouped_data for the entity
        from services.search_service import SearchService
        grouped_data = SearchService.build_grouped_data(
            entity.get("additional_data"),
            entity.get("source_files")
        )
        if grouped_data is not None:
            result.setdefault("entity", {})["grouped_data"] = grouped_data

        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Unexpected error during cascade search: {e}")
        raise HTTPException(
            status_code=500,
            detail="Cascade search failed. Please try again or contact support."
        )


@app.get(
    "/health",
    tags=["System"],
    summary="Health check",
    description="Service status and Gateway connectivity check"
)
async def health_check():
    """
    Health check endpoint.

    Returns:
        Service status and Gateway connectivity
    """
    gateway_health = await gateway_service.health_check()

    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "status": "healthy",
        "gateway": gateway_health
    }


@app.get(
    "/api/stats",
    response_model=SystemStatsResponse,
    tags=["System"],
    summary="Get system statistics",
    description="Retrieve comprehensive system statistics and metrics. **Requires admin authentication.**"
)
async def get_stats(
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get comprehensive system statistics.

    **Admin only endpoint.**

    Returns detailed statistics about:
    - Users (total, active, blocked, new registrations)
    - Requests (total, by type, by period, success/failure rate)
    - Financial data (balances, payments, spending)
    - Registration requests (pending, approved, rejected)
    - Files (uploaded, parsed records, processing status)
    - Gateway health status

    Args:
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Complete system statistics
    """
    logger.info(f"Admin {current_user.get('username')} requesting system statistics")

    try:
        from models import WebUser, WebUserRequest, CryptoPayment, RegistrationRequest, PaymentStatus
        from sqlalchemy import select, func, and_
        from datetime import datetime, timedelta, timezone
        from decimal import Decimal

        # === User Statistics ===
        # Total users
        total_users_stmt = select(func.count(WebUser.id))
        total_users = (await db.execute(total_users_stmt)).scalar_one()

        # Active users (not blocked)
        active_users_stmt = select(func.count(WebUser.id)).where(WebUser.is_blocked == False)
        active_users = (await db.execute(active_users_stmt)).scalar_one()

        # Blocked users
        blocked_users = total_users - active_users

        # New users in different periods
        now = datetime.now(timezone.utc)
        day_ago = now - timedelta(days=1)
        week_ago = now - timedelta(days=7)
        month_ago = now - timedelta(days=30)

        new_24h_stmt = select(func.count(WebUser.id)).where(WebUser.registration_date >= day_ago)
        new_24h = (await db.execute(new_24h_stmt)).scalar_one()

        new_7d_stmt = select(func.count(WebUser.id)).where(WebUser.registration_date >= week_ago)
        new_7d = (await db.execute(new_7d_stmt)).scalar_one()

        new_30d_stmt = select(func.count(WebUser.id)).where(WebUser.registration_date >= month_ago)
        new_30d = (await db.execute(new_30d_stmt)).scalar_one()

        user_stats = UserStats(
            total=total_users,
            active=active_users,
            blocked=blocked_users,
            new_last_24h=new_24h,
            new_last_7d=new_7d,
            new_last_30d=new_30d
        )

        # === Request Statistics ===
        # Total requests
        total_requests_stmt = select(func.count(WebUserRequest.id))
        total_requests = (await db.execute(total_requests_stmt)).scalar_one()

        # Successful requests
        successful_requests_stmt = select(func.count(WebUserRequest.id)).where(
            WebUserRequest.status == "success"
        )
        successful_requests = (await db.execute(successful_requests_stmt)).scalar_one()

        # Failed requests
        failed_requests = total_requests - successful_requests

        # Requests by period
        requests_24h_stmt = select(func.count(WebUserRequest.id)).where(
            WebUserRequest.request_date >= day_ago
        )
        requests_24h = (await db.execute(requests_24h_stmt)).scalar_one()

        requests_7d_stmt = select(func.count(WebUserRequest.id)).where(
            WebUserRequest.request_date >= week_ago
        )
        requests_7d = (await db.execute(requests_7d_stmt)).scalar_one()

        requests_30d_stmt = select(func.count(WebUserRequest.id)).where(
            WebUserRequest.request_date >= month_ago
        )
        requests_30d = (await db.execute(requests_30d_stmt)).scalar_one()

        # Requests by type
        requests_by_type_stmt = select(
            WebUserRequest.request_type,
            func.count(WebUserRequest.id)
        ).group_by(WebUserRequest.request_type)
        requests_by_type_result = await db.execute(requests_by_type_stmt)
        requests_by_type = {row[0]: row[1] for row in requests_by_type_result.fetchall()}

        request_stats = RequestStats(
            total=total_requests,
            successful=successful_requests,
            failed=failed_requests,
            last_24h=requests_24h,
            last_7d=requests_7d,
            last_30d=requests_30d,
            by_type=requests_by_type
        )

        # === Financial Statistics ===
        # Total user balance
        total_balance_stmt = select(func.sum(WebUser.balance))
        total_balance_result = (await db.execute(total_balance_stmt)).scalar_one()
        total_balance = total_balance_result if total_balance_result else Decimal("0.00")

        # Average user balance
        avg_balance = int(total_balance / Decimal(str(total_users))) if total_users > 0 else 0

        # Total spent (sum of all request costs)
        total_spent_stmt = select(func.sum(WebUserRequest.request_cost))
        total_spent_result = (await db.execute(total_spent_stmt)).scalar_one()
        total_spent = total_spent_result if total_spent_result else Decimal("0.00")

        # Payment statistics
        total_payments_stmt = select(func.count(CryptoPayment.id))
        total_payments = (await db.execute(total_payments_stmt)).scalar_one()

        total_payment_amount_stmt = select(func.sum(CryptoPayment.amount_fiat))
        total_payment_amount_result = (await db.execute(total_payment_amount_stmt)).scalar_one()
        total_payment_amount = total_payment_amount_result if total_payment_amount_result else Decimal("0.00")

        # Payments by status
        payments_by_status_stmt = select(
            CryptoPayment.status,
            func.count(CryptoPayment.id)
        ).group_by(CryptoPayment.status)
        payments_by_status_result = await db.execute(payments_by_status_stmt)
        payments_by_status = {row[0].value: row[1] for row in payments_by_status_result.fetchall()}

        # Completed payment amount
        completed_payment_amount_stmt = select(func.sum(CryptoPayment.amount_fiat)).where(
            CryptoPayment.status == PaymentStatus.completed
        )
        completed_payment_amount_result = (await db.execute(completed_payment_amount_stmt)).scalar_one()
        completed_payment_amount = completed_payment_amount_result if completed_payment_amount_result else Decimal("0.00")

        payment_stats = PaymentStats(
            total_payments=total_payments,
            total_amount=total_payment_amount,
            by_status=payments_by_status,
            completed_amount=completed_payment_amount
        )

        financial_stats = FinancialStats(
            total_user_balance=total_balance,
            average_user_balance=avg_balance,
            total_spent=total_spent,
            payments=payment_stats
        )

        # === Registration Request Statistics ===
        total_reg_requests_stmt = select(func.count(RegistrationRequest.id))
        total_reg_requests = (await db.execute(total_reg_requests_stmt)).scalar_one()

        pending_reg_stmt = select(func.count(RegistrationRequest.id)).where(
            RegistrationRequest.status == "pending"
        )
        pending_reg = (await db.execute(pending_reg_stmt)).scalar_one()

        approved_reg_stmt = select(func.count(RegistrationRequest.id)).where(
            RegistrationRequest.status == "approved"
        )
        approved_reg = (await db.execute(approved_reg_stmt)).scalar_one()

        rejected_reg_stmt = select(func.count(RegistrationRequest.id)).where(
            RegistrationRequest.status == "rejected"
        )
        rejected_reg = (await db.execute(rejected_reg_stmt)).scalar_one()

        registration_stats = RegistrationStats(
            total=total_reg_requests,
            pending=pending_reg,
            approved=approved_reg,
            rejected=rejected_reg
        )

        # === File Processing Statistics ===
        # Defaults in case file stats block fails
        opensearch_size_bytes, opensearch_size_human = 0, "0 B"

        # Импортируем модель RawFile из web_api
        try:
            # Добавляем путь к web_api models если еще не добавлен
            web_api_models_path = Path(__file__).parent.parent / "web_api"
            if str(web_api_models_path) not in sys.path:
                sys.path.insert(0, str(web_api_models_path))

            # Создаем Base для raw_files таблицы
            from sqlalchemy.orm import declarative_base
            from sqlalchemy import Column, Integer, BigInteger, Text, TIMESTAMP
            from sqlalchemy.dialects.postgresql import UUID as PGUUID

            RawFilesBase = declarative_base()

            class RawFile(RawFilesBase):
                __tablename__ = "raw_files"
                id = Column(PGUUID(as_uuid=True), primary_key=True)
                processing_status = Column(Text)
                extracted_entities = Column(Integer)
                file_size = Column(BigInteger)

            # Всего загруженных файлов и суммарный объём
            total_files_stmt = select(func.count(RawFile.id))
            total_files = (await db.execute(total_files_stmt)).scalar_one()

            total_size_stmt = select(func.coalesce(func.sum(RawFile.file_size), 0))
            total_raw_size = (await db.execute(total_size_stmt)).scalar_one()

            # Всего распарсенных записей - только из parsed_files индекса
            total_records, (opensearch_size_bytes, opensearch_size_human) = await asyncio.gather(
                get_opensearch_count("parsed_files*"),
                get_opensearch_indices_size()
            )

            # Файлы в процессе обработки
            files_processing_stmt = select(func.count(RawFile.id)).where(
                RawFile.processing_status.in_(['extracting', 'reprocessing'])
            )
            files_processing = (await db.execute(files_processing_stmt)).scalar_one()

            # Успешно обработанные файлы
            files_completed_stmt = select(func.count(RawFile.id)).where(
                RawFile.processing_status == 'extracted'
            )
            files_completed = (await db.execute(files_completed_stmt)).scalar_one()

            # Файлы с ошибками
            files_failed_stmt = select(func.count(RawFile.id)).where(
                RawFile.processing_status == 'failed'
            )
            files_failed = (await db.execute(files_failed_stmt)).scalar_one()

            file_stats = FileProcessingStats(
                total_files_uploaded=total_files,
                total_records_parsed=total_records,
                files_processing=files_processing,
                files_completed=files_completed,
                files_failed=files_failed,
                total_raw_files_size_bytes=total_raw_size,
                total_raw_files_size_gb=round(total_raw_size / (1024 * 1024 * 1024), 2)
            )

        except Exception as e:
            logger.warning(f"Failed to retrieve file statistics: {e}")
            # Fallback к нулям если не удалось получить статистику
            file_stats = FileProcessingStats(
                total_files_uploaded=0,
                total_records_parsed=0,
                files_processing=0,
                files_completed=0,
                files_failed=0,
                total_raw_files_size_bytes=0,
                total_raw_files_size_mb=0.0,
                total_raw_files_size_gb=0.0
            )

        # === Gateway Status ===
        gateway_health = await gateway_service.health_check()
        gateway_status = gateway_health.get("status", "unknown")

        # Build response
        stats_response = SystemStatsResponse(
            users=user_stats,
            requests=request_stats,
            financial=financial_stats,
            registration_requests=registration_stats,
            files=file_stats,
            opensearch=OpenSearchStats(
                size_bytes=opensearch_size_bytes,
                size_human=opensearch_size_human,
                size_gb=round(opensearch_size_bytes / (1024 * 1024 * 1024), 2)
            ),
            gateway_status=gateway_status
        )

        logger.info(f"Successfully retrieved system statistics for admin {current_user.get('username')}")

        return stats_response

    except Exception as e:
        logger.exception(f"Error retrieving system statistics: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve system statistics. Please try again or contact support."
        )


# ============================================================================
# User Management Endpoints (Admin Only)
# ============================================================================

@app.get(
    "/admin/users",
    response_model=AdminUserListResponse,
    tags=["User Management"],
    summary="Get all users with pagination",
    description="Retrieve paginated list of all users. **Requires admin authentication.**"
)
async def get_all_users(
    page: int = Query(1, ge=1, description="Page number (starting from 1)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page (max 100)"),
    search: Optional[str] = Query(None, description="Search by username, email, or name"),
    sort_by: str = Query("id", description="Sort field: id, first_name, last_name, username, email, role, last_login"),
    sort_order: str = Query("asc", description="Sort order: asc, desc"),
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get all users with pagination and optional search.

    **Admin only endpoint.**

    Args:
        page: Page number (default: 1)
        page_size: Items per page (default: 20, max: 100)
        search: Optional search query for filtering users
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Paginated list of users with basic information
    """
    logger.info(f"Admin {current_user.get('username')} requesting user list (page {page}, size {page_size})")

    try:
        user_service = UserService(db)
        total, users, total_pages = await user_service.get_all_users(
            page=page,
            page_size=page_size,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order
        )

        # Convert to response model
        user_items = [
            AdminUserListItem(
                id=user.id,
                username=user.username,
                email=user.email,
                first_name=user.first_name,
                last_name=user.last_name,
                is_blocked=user.is_blocked,
                role=user.role.value,
                registration_date=user.registration_date,
                last_login=user.last_login,
                telegram_username=user.telegram_username
            )
            for user in users
        ]

        return AdminUserListResponse(
            total=total,
            users=user_items,
            page=page,
            page_size=page_size,
            total_pages=total_pages
        )

    except Exception as e:
        logger.exception(f"Error retrieving users: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve users. Please try again or contact support."
        )


@app.get(
    "/admin/users/{user_id}",
    response_model=AdminUserDetailResponse,
    tags=["User Management"],
    summary="Get user details with statistics",
    description="Retrieve detailed information about specific user. **Requires admin authentication.**"
)
async def get_user_detail(
    user_id: int,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get detailed user information with statistics.

    **Admin only endpoint.**

    Args:
        user_id: User ID
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Detailed user information including statistics and recent requests
    """
    logger.info(f"Admin {current_user.get('username')} requesting details for user ID {user_id}")

    try:
        user_service = UserService(db)
        user_detail = await user_service.get_user_detail_with_stats(user_id)

        if not user_detail:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID {user_id} not found"
            )

        return AdminUserDetailResponse(**user_detail)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error retrieving user detail: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve user details. Please try again or contact support."
        )


@app.get(
    "/admin/users/{user_id}/requests",
    response_model=AdminUserRequestsResponse,
    tags=["User Management"],
    summary="Get user search history",
    description="Retrieve paginated search request history for a specific user. **Requires admin authentication.**"
)
async def get_user_requests(
    user_id: int,
    page: int = Query(1, ge=1, description="Page number (starting from 1)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page (max 100)"),
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get paginated search request history for a specific user.

    **Admin only endpoint.**

    Args:
        user_id: User ID
        page: Page number (default: 1)
        page_size: Items per page (default: 20, max: 100)
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Paginated list of user's search requests
    """
    logger.info(f"Admin {current_user.get('username')} requesting search history for user ID {user_id}")

    try:
        user_service = UserService(db)

        # Verify user exists
        if not await user_service.get_user_by_id(user_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID {user_id} not found"
            )

        total, search_requests, total_pages = await user_service.get_user_requests(
            user_id=user_id,
            page=page,
            page_size=page_size,
            exclude_types=frozenset({RequestType.DOSSIER}),
        )

        request_items = [
            AdminUserRequestItem.model_validate(req)
            for req in search_requests
        ]

        return AdminUserRequestsResponse(
            total=total,
            requests=request_items,
            page=page,
            page_size=page_size,
            total_pages=total_pages
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error retrieving user search history: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve user search history. Please try again or contact support."
        )


@app.patch(
    "/admin/users/{user_id}",
    response_model=AdminUserDetailResponse,
    tags=["User Management"],
    summary="Update user information",
    description="Update user's email, first name, or last name. **Requires admin authentication.**"
)
async def update_user(
    user_id: int,
    update_data: UpdateUserRequest,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update user information.

    **Admin only endpoint.**

    Admins can update:
    - Email address (will reset email verification unless explicitly set)
    - First name
    - Last name
    - Email verification status

    Args:
        user_id: User ID
        update_data: Fields to update
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Updated user details
    """
    logger.info(f"Admin {current_user.get('username')} updating user ID {user_id}")

    try:
        user_service = UserService(db)

        # Update user
        updated_user = await user_service.update_user_by_admin(
            user_id=user_id,
            email=update_data.email,
            first_name=update_data.first_name,
            last_name=update_data.last_name
        )

        if not updated_user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID {user_id} not found"
            )

        # Get updated details with stats
        user_detail = await user_service.get_user_detail_with_stats(user_id)

        logger.info(f"Admin {current_user.get('username')} successfully updated user ID {user_id}")

        return AdminUserDetailResponse(**user_detail)

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error updating user: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update user. Please try again or contact support."
        )


@app.post(
    "/admin/users/{user_id}/toggle-active",
    response_model=ToggleUserActiveResponse,
    tags=["User Management"],
    summary="Toggle user active/blocked status",
    description="Activate or block user account. **Requires admin authentication.**"
)
async def toggle_user_active(
    user_id: int,
    toggle_data: ToggleUserActiveRequest,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Toggle user blocked status (activate/deactivate account).

    **Admin only endpoint.**

    Args:
        user_id: User ID
        toggle_data: New blocked status (True = blocked, False = active)
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Operation result with new status
    """
    logger.info(
        f"Admin {current_user.get('username')} toggling user ID {user_id} "
        f"to {'blocked' if toggle_data.is_blocked else 'active'}"
    )

    try:
        user_service = UserService(db)

        updated_user = await user_service.toggle_user_blocked(
            user_id=user_id,
            is_blocked=toggle_data.is_blocked
        )

        if not updated_user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID {user_id} not found"
            )

        status_text = "blocked" if toggle_data.is_blocked else "activated"
        message = f"User {updated_user.username} successfully {status_text}"

        logger.info(f"Admin {current_user.get('username')} {status_text} user ID {user_id}")

        return ToggleUserActiveResponse(
            success=True,
            user_id=user_id,
            is_blocked=toggle_data.is_blocked,
            message=message
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error toggling user status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to toggle user status. Please try again or contact support."
        )


@app.post(
    "/admin/users/{user_id}/top-up",
    response_model=AdminTopUpResponse,
    tags=["User Management"],
    summary="Top-up user balance (admin)",
    description="Add balance to user account without payment. **Requires admin authentication.**"
)
async def admin_topup_user_balance(
    user_id: int,
    topup_data: AdminTopUpRequest,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Top-up user balance by admin without actual payment.

    **Admin only endpoint.**

    Use this for:
    - Granting bonuses
    - Compensating for issues
    - Testing purposes
    - Manual balance adjustments

    Args:
        user_id: User ID to top-up
        topup_data: Amount and optional reason
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Operation result with balance details
    """
    logger.info(
        f"Admin {current_user.get('username')} (ID: {current_user.get('id')}) "
        f"topping up user ID {user_id} with {topup_data.amount} RUB"
    )

    try:
        user_service = UserService(db)

        result = await user_service.admin_topup_balance(
            user_id=user_id,
            amount=topup_data.amount,
            admin_id=current_user.get('id'),
            reason=topup_data.reason
        )

        if not result:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID {user_id} not found"
            )

        message = f"Successfully added {topup_data.amount} RUB to user {result['username']}"
        if topup_data.reason:
            message += f" (reason: {topup_data.reason})"

        logger.info(
            f"Admin {current_user.get('username')} topped up user {result['username']}: "
            f"+{topup_data.amount} RUB"
        )

        return AdminTopUpResponse(
            success=True,
            user_id=result['user_id'],
            username=result['username'],
            previous_balance=result['previous_balance'],
            amount_added=result['amount_added'],
            new_balance=result['new_balance'],
            reason=topup_data.reason,
            message=message
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error topping up user balance: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to top-up user balance. Please try again or contact support."
        )


@app.delete(
    "/admin/users/{user_id}",
    response_model=DeleteUserResponse,
    tags=["User Management"],
    summary="Delete user",
    description="Permanently delete user account and all related data. **Requires admin authentication.**"
)
async def delete_user(
    user_id: int,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Delete user account permanently.

    **Admin only endpoint.**

    ⚠️ WARNING: This action cannot be undone!

    Deletes:
    - User account
    - All user requests (cascading delete)
    - All refresh tokens (cascading delete)
    - All verification tokens (cascading delete)

    Args:
        user_id: User ID
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Deletion confirmation
    """
    logger.warning(f"Admin {current_user.get('username')} attempting to delete user ID {user_id}")

    try:
        user_service = UserService(db)

        # Prevent admins from deleting themselves
        if user_id == current_user.get('id'):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot delete your own account"
            )

        deleted = await user_service.delete_user(user_id)

        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID {user_id} not found"
            )

        logger.warning(f"Admin {current_user.get('username')} deleted user ID {user_id}")

        return DeleteUserResponse(
            success=True,
            user_id=user_id,
            message=f"User ID {user_id} successfully deleted"
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error deleting user: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete user. Please try again or contact support."
        )


@app.post(
    "/admin/users/create",
    response_model=CreateUserResponse,
    tags=["User Management"],
    summary="Create new user",
    description="Create a new user with temporary password. **Requires admin authentication.**"
)
async def create_user(
    create_data: CreateUserRequest,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Create a new user account by admin.

    **Admin only endpoint.**

    The endpoint will:
    - Generate a secure temporary password
    - Create the user with specified role (default: user)
    - Auto-verify the user's email
    - Return the temporary password (MUST be saved/sent to user)

    Args:
        create_data: User creation data (username, email, first_name, last_name, role)
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Created user information with temporary password
    """
    logger.info(f"Admin {current_user.get('username')} creating new user: {create_data.username}")

    try:
        auth_service = AuthService(db)

        # Create user with temporary password
        new_user, temp_password = await auth_service.create_user_by_admin(
            username=create_data.username,
            email=create_data.email,
            first_name=create_data.first_name,
            last_name=create_data.last_name,
            role=create_data.role
        )

        logger.info(f"Admin {current_user.get('username')} successfully created user: {new_user.username} (ID: {new_user.id})")

        return CreateUserResponse(
            success=True,
            user_id=new_user.id,
            username=new_user.username,
            email=new_user.email,
            role=new_user.role.value,
            temporary_password=temp_password,
            message=f"User '{new_user.username}' created successfully. Temporary password has been generated."
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error creating user: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create user. Please try again or contact support."
        )


# ============================================================================
# Registration Request Management Endpoints (Admin Only) - Telegram V2
# ============================================================================

@app.get(
    "/admin/registration-requests",
    response_model=RegistrationRequestsListResponse,
    tags=["Registration Requests"],
    summary="Get registration requests list",
    description="Retrieve paginated list of Telegram registration requests. **Requires admin authentication.**"
)
async def get_registration_requests(
    page: int = Query(1, ge=1, description="Page number (starting from 1)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page (max 100)"),
    status_filter: Optional[str] = Query(None, description="Filter by status: pending, approved, rejected"),
    search: Optional[str] = Query(None, description="Search by telegram_id or telegram_username"),
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get all registration requests with pagination and filtering.

    **Admin only endpoint.**

    Args:
        page: Page number (default: 1)
        page_size: Items per page (default: 20, max: 100)
        status_filter: Filter by status (pending/approved/rejected)
        search: Search by telegram_id or telegram_username
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Paginated list of registration requests
    """
    logger.info(
        f"Admin {current_user.get('username')} requesting registration requests "
        f"(page {page}, size {page_size}, status: {status_filter})"
    )

    try:
        registration_service = RegistrationService(db)
        requests_list, total = await registration_service.get_registration_requests(
            page=page,
            page_size=page_size,
            status_filter=status_filter,
            search=search
        )

        # Convert to response model
        request_items = [
            RegistrationRequestItem(
                id=req["id"],
                telegram_id=req["telegram_id"],
                telegram_username=req.get("telegram_username"),
                status=req["status"],
                created_at=req["created_at"],
                reviewed_at=req.get("reviewed_at")
            )
            for req in requests_list
        ]

        total_pages = (total + page_size - 1) // page_size

        return RegistrationRequestsListResponse(
            total=total,
            requests=request_items,
            page=page,
            page_size=page_size,
            total_pages=total_pages
        )

    except Exception as e:
        logger.exception(f"Error retrieving registration requests: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve registration requests. Please try again or contact support."
        )


@app.post(
    "/admin/registration-requests/{request_id}/approve",
    response_model=ApproveRegistrationResponse,
    tags=["Registration Requests"],
    summary="Approve registration request",
    description="Approve Telegram registration request and create web user. **Requires admin authentication.**"
)
async def approve_registration_request(
    request_id: int,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Approve a registration request and create web user account.

    **Admin only endpoint.**

    The endpoint will:
    - Update registration request status to 'approved'
    - Create web_user with telegram_id and temporary password
    - Username will be auto-generated as telegram_{telegram_id} or from telegram_username
    - Temporary password will be sent to user via Telegram bot

    Args:
        request_id: Registration request ID
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Approval result with created user info
    """
    logger.info(f"=== APPROVE DEBUG START === request_id={request_id}")
    logger.info(f"Admin user: {current_user}")
    logger.info(f"Admin {current_user.get('username')} approving registration request ID {request_id}")

    try:
        registration_service = RegistrationService(db)

        # Returns: success, link_token, None, telegram_id
        success, link_token, _, telegram_id = await registration_service.approve_request(
            request_id=request_id,
            admin_id=current_user.get("id")
        )

        if not success:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=link_token  # Error message in this case
            )

        logger.info(
            f"Admin {current_user.get('username')} successfully approved registration request ID {request_id}, "
            f"telegram_id={telegram_id}, link_token generated"
        )

        # Send notification to Telegram user with registration link
        try:
            # Generate frontend URL with token
            frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000")
            registration_link = f"{frontend_url}/register?token={link_token}"

            notification_url = f"{settings.telegram_bot_url}/internal/notify-registration-approved"
            notification_payload = {
                "telegram_id": telegram_id,
                "username": None,  # User will choose username
                "temp_password": None,  # User will set password
                "link_url": registration_link
            }
            headers = {"X-Internal-API-Key": settings.internal_api_key}

            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(
                    notification_url,
                    json=notification_payload,
                    headers=headers
                )
                if response.status_code == 200:
                    logger.info(f"Registration link sent to telegram_id={telegram_id}")
                else:
                    logger.warning(
                        f"Failed to send notification to telegram_id={telegram_id}: "
                        f"status={response.status_code}"
                    )
        except Exception as e:
            logger.error(f"Error sending Telegram notification: {e}")
            # Don't fail the approval if notification fails

        return ApproveRegistrationResponse(
            success=True,
            user_id=0,  # No user created yet
            telegram_id=telegram_id,
            username="",  # User will choose
            message="Registration link sent to Telegram"
        )

    except HTTPException as he:
        logger.error(f"=== APPROVE HTTPException === status={he.status_code}, detail={he.detail}")
        raise
    except Exception as e:
        logger.exception(f"=== APPROVE UNEXPECTED ERROR === type={type(e).__name__}, error={e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to approve registration request: {type(e).__name__}"
        )


@app.post(
    "/admin/registration-requests/{request_id}/reject",
    response_model=RejectRegistrationResponse,
    tags=["Registration Requests"],
    summary="Reject registration request",
    description="Reject Telegram registration request with optional reason. **Requires admin authentication.**"
)
async def reject_registration_request(
    request_id: int,
    reason: Optional[str] = Query(None, description="Rejection reason to send to user"),
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Reject a registration request.

    **Admin only endpoint.**

    The endpoint will:
    - Update registration request status to 'rejected'
    - Optionally record rejection reason
    - Rejection reason will be sent to user via Telegram bot

    Args:
        request_id: Registration request ID
        reason: Optional rejection reason
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Rejection result
    """
    logger.info(f"Admin {current_user.get('username')} rejecting registration request ID {request_id}")

    try:
        registration_service = RegistrationService(db)

        success, message, telegram_id = await registration_service.reject_request(
            request_id=request_id,
            admin_id=current_user.get("id"),
            reason=reason
        )

        if not success:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=message
            )

        logger.info(f"Admin {current_user.get('username')} successfully rejected registration request ID {request_id}")

        return RejectRegistrationResponse(
            success=True,
            telegram_id=telegram_id,
            reason=reason,
            message=message
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error rejecting registration request: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to reject registration request. Please try again or contact support."
        )


# ============================================================================
# Pricing Configuration Endpoints (Admin Only)
# ============================================================================

@app.get(
    "/admin/pricing",
    response_model=PricingConfigResponse,
    tags=["Pricing"],
    summary="Get current pricing configuration",
    description="Retrieve current search costs and new user settings. **Requires admin authentication.**"
)
async def get_pricing_config(
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get current pricing configuration.

    **Admin only endpoint.**

    Returns:
        Current pricing configuration with all search costs
    """
    logger.info(f"Admin {current_user.get('username')} requesting pricing configuration")

    try:
        # Import models here to avoid circular imports
        from models import PricingConfig
        from sqlalchemy import select

        # Get pricing config (should be only one row)
        stmt = select(PricingConfig).limit(1)
        result = await db.execute(stmt)
        pricing = result.scalar_one_or_none()

        if not pricing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Pricing configuration not found. Please run database migration."
            )

        return PricingConfigResponse(
            id=pricing.id,
            search_cost_name=pricing.search_cost_name,
            search_cost_phone=pricing.search_cost_phone,
            search_cost_email=pricing.search_cost_email,
            search_cost_dossier=pricing.search_cost_dossier,
            new_user_free_requests=pricing.new_user_free_requests,
            new_user_initial_balance=pricing.new_user_initial_balance,
            updated_at=pricing.updated_at,
            updated_by_admin_id=pricing.updated_by_admin_id
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error retrieving pricing config: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve pricing configuration. Please try again or contact support."
        )


@app.put(
    "/admin/pricing",
    response_model=UpdatePricingResponse,
    tags=["Pricing"],
    summary="Update pricing configuration",
    description="Update search costs and new user settings. **Requires admin authentication.**"
)
async def update_pricing_config(
    update_data: UpdatePricingRequest,
    current_user: dict = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update pricing configuration.

    **Admin only endpoint.**

    Allows updating:
    - Search costs for name, phone, email searches
    - AI dossier generation cost
    - Free requests count for new users
    - Initial balance for new users

    Args:
        update_data: Fields to update (all optional)
        current_user: Authenticated admin user
        db: Database session

    Returns:
        Updated pricing configuration
    """
    logger.info(f"Admin {current_user.get('username')} updating pricing configuration")

    try:
        # Import models here to avoid circular imports
        from models import PricingConfig
        from sqlalchemy import select
        from datetime import datetime

        # Get pricing config
        stmt = select(PricingConfig).limit(1)
        result = await db.execute(stmt)
        pricing = result.scalar_one_or_none()

        if not pricing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Pricing configuration not found. Please run database migration."
            )

        # Update fields if provided
        updated_fields = []
        if update_data.search_cost_name is not None:
            pricing.search_cost_name = update_data.search_cost_name
            updated_fields.append(f"search_cost_name={update_data.search_cost_name}")
        if update_data.search_cost_phone is not None:
            pricing.search_cost_phone = update_data.search_cost_phone
            updated_fields.append(f"search_cost_phone={update_data.search_cost_phone}")
        if update_data.search_cost_email is not None:
            pricing.search_cost_email = update_data.search_cost_email
            updated_fields.append(f"search_cost_email={update_data.search_cost_email}")
        if update_data.search_cost_dossier is not None:
            pricing.search_cost_dossier = update_data.search_cost_dossier
            updated_fields.append(f"search_cost_dossier={update_data.search_cost_dossier}")
        if update_data.new_user_free_requests is not None:
            pricing.new_user_free_requests = update_data.new_user_free_requests
            updated_fields.append(f"new_user_free_requests={update_data.new_user_free_requests}")
        if update_data.new_user_initial_balance is not None:
            pricing.new_user_initial_balance = update_data.new_user_initial_balance
            updated_fields.append(f"new_user_initial_balance={update_data.new_user_initial_balance}")

        if not updated_fields:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No fields provided for update"
            )

        # Update metadata
        pricing.updated_at = datetime.utcnow()
        pricing.updated_by_admin_id = current_user.get('id')

        await db.commit()
        await db.refresh(pricing)

        logger.info(f"Admin {current_user.get('username')} updated pricing: {', '.join(updated_fields)}")

        return UpdatePricingResponse(
            success=True,
            pricing=PricingConfigResponse(
                id=pricing.id,
                search_cost_name=pricing.search_cost_name,
                search_cost_phone=pricing.search_cost_phone,
                search_cost_email=pricing.search_cost_email,
                search_cost_dossier=pricing.search_cost_dossier,
                new_user_free_requests=pricing.new_user_free_requests,
                new_user_initial_balance=pricing.new_user_initial_balance,
                updated_at=pricing.updated_at,
                updated_by_admin_id=pricing.updated_by_admin_id
            ),
            message=f"Pricing updated successfully: {', '.join(updated_fields)}"
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error updating pricing config: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update pricing configuration. Please try again or contact support."
        )


# ============================================================================
# SSE (Server-Sent Events) Endpoints - Admin Only
# ============================================================================

async def file_status_event_generator(
    file_id: UUID,
    db: AsyncSession,
    interval: int = 2
):
    """
    Generator for SSE events with file status updates (Admin only).
    """
    file_service = FileService(db)
    previous_status = None

    try:
        while True:
            try:
                # Get current file status
                file_data = await file_service.get_file_by_id(file_id)

                if not file_data:
                    yield f"event: error\ndata: {json.dumps({'error': 'File not found'})}\n\n"
                    break

                # Extract status info
                current_status = {
                    "file_id": str(file_id),
                    "file_name": file_data["file_name"],
                    "file_description": file_data.get("file_description"),
                    "processing_status": file_data["processing_status"],
                    "total_rows": file_data.get("total_rows"),
                    "extracted_entities": file_data.get("extracted_entities"),
                    "error_message": file_data.get("error_message"),
                    "processing_started_at": file_data.get("processing_started_at").isoformat() if file_data.get("processing_started_at") else None,
                    "processing_completed_at": file_data.get("processing_completed_at").isoformat() if file_data.get("processing_completed_at") else None,
                }

                # Calculate progress
                if current_status["total_rows"] and current_status["extracted_entities"]:
                    current_status["progress_percent"] = round(
                        (current_status["extracted_entities"] / current_status["total_rows"]) * 100,
                        2
                    )
                else:
                    current_status["progress_percent"] = None

                # Calculate parsing speed and estimated time remaining
                processing_started_at = file_data.get("processing_started_at")
                processing_status = file_data["processing_status"]
                extracted_entities = current_status["extracted_entities"]
                total_rows = current_status["total_rows"]

                if processing_started_at and processing_status == "extracting" and extracted_entities and extracted_entities > 0:
                    from datetime import datetime, timezone

                    # Calculate elapsed time
                    now = datetime.now(timezone.utc)
                    if processing_started_at.tzinfo is None:
                        processing_started_at = processing_started_at.replace(tzinfo=timezone.utc)

                    elapsed_seconds = (now - processing_started_at).total_seconds()

                    if elapsed_seconds > 0:
                        # Calculate speed: extracted_entities / elapsed_time
                        parsing_speed = round(extracted_entities / elapsed_seconds, 2)
                        current_status["parsing_speed_rows_per_sec"] = parsing_speed

                        # Estimate remaining time
                        if parsing_speed > 0 and total_rows:
                            remaining_rows = total_rows - extracted_entities
                            estimated_time_remaining = int(remaining_rows / parsing_speed)
                            current_status["estimated_time_remaining_sec"] = estimated_time_remaining
                        else:
                            current_status["estimated_time_remaining_sec"] = None
                    else:
                        current_status["parsing_speed_rows_per_sec"] = None
                        current_status["estimated_time_remaining_sec"] = None
                else:
                    current_status["parsing_speed_rows_per_sec"] = None
                    current_status["estimated_time_remaining_sec"] = None

                # Send update only if status changed
                if current_status != previous_status:
                    yield f"event: status\ndata: {json.dumps(current_status)}\n\n"
                    previous_status = current_status
                    logger.debug(f"SSE: Sent status update for file {file_id}: {current_status['processing_status']}")

                # If file processing is complete or failed, send final event and close
                if current_status["processing_status"] in ["extracted", "failed"]:
                    yield f"event: complete\ndata: {json.dumps(current_status)}\n\n"
                    logger.info(f"SSE: File {file_id} processing complete, closing stream")
                    break

                await asyncio.sleep(interval)

            except Exception as e:
                logger.error(f"Error in SSE generator: {e}", exc_info=True)
                yield f"event: error\ndata: {json.dumps({'error': str(e)})}\n\n"
                break

    except asyncio.CancelledError:
        logger.info(f"SSE stream cancelled for file {file_id}")
        raise
    except Exception as e:
        logger.error(f"Unexpected error in SSE generator: {e}", exc_info=True)


@app.get(
    "/api/sse/file-status/{file_id}",
    tags=["SSE"],
    summary="Stream file processing status (Admin)",
    description="Server-Sent Events stream for real-time file processing status updates. Admin only."
)
async def stream_file_status(
    file_id: UUID,
    interval: int = Query(default=2, ge=1, le=10, description="Polling interval in seconds"),
    current_user: dict = Depends(get_current_admin_user_sse),
    db: AsyncSession = Depends(get_db_session)
):
    """
    SSE endpoint for real-time file processing status (Admin only).

    - **file_id**: UUID of the file to track
    - **interval**: Polling interval (1-10 seconds, default: 2)
    - **token**: JWT token (optional query parameter for EventSource compatibility)

    Returns SSE stream with events:
    - `status`: File status update
    - `complete`: Processing complete (final event)
    - `error`: Error occurred

    Example usage in JavaScript:
    ```javascript
    const token = 'your-jwt-token';
    const eventSource = new EventSource(`/api/sse/file-status/UUID?token=${token}&interval=2`);

    eventSource.addEventListener('status', (e) => {
        const data = JSON.parse(e.data);
        console.log('Status:', data.processing_status, data.progress_percent + '%');
    });

    eventSource.addEventListener('complete', (e) => {
        const data = JSON.parse(e.data);
        console.log('Complete:', data);
        eventSource.close();
    });
    ```
    """
    logger.info(f"Admin {current_user.get('username')} started SSE stream for file {file_id}")

    return StreamingResponse(
        file_status_event_generator(file_id, db, interval),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )


async def files_list_event_generator(
    db: AsyncSession,
    status_filter: Optional[str] = None,
    interval: int = 5
):
    """
    Generator for SSE events with files list updates (Admin only).
    """
    file_service = FileService(db)
    previous_files = None

    try:
        while True:
            try:
                # Get all files (admin sees all)
                files, total_count = await file_service.get_files_list(
                    page=1,
                    page_size=100,
                    status_filter=status_filter,
                    user_id=None  # None = all files
                )

                # Create summary
                current_summary = {
                    "total": total_count,
                    "files": [
                        {
                            "id": str(f["id"]),
                            "file_name": f["file_name"],
                            "processing_status": f["processing_status"],
                            "extracted_entities": f.get("extracted_entities"),
                            "total_rows": f.get("total_rows")
                        }
                        for f in files[:20]  # Send only first 20 for efficiency
                    ],
                    "timestamp": asyncio.get_event_loop().time()
                }

                # Send update if changed
                if current_summary != previous_files:
                    yield f"event: update\ndata: {json.dumps(current_summary)}\n\n"
                    previous_files = current_summary
                    logger.debug(f"SSE: Sent files list update ({total_count} files)")

                # Send heartbeat to keep connection alive
                yield f": heartbeat\n\n"

                await asyncio.sleep(interval)

            except Exception as e:
                logger.error(f"Error in files list SSE generator: {e}", exc_info=True)
                yield f"event: error\ndata: {json.dumps({'error': str(e)})}\n\n"
                break

    except asyncio.CancelledError:
        logger.info("Files list SSE stream cancelled")
        raise


@app.get(
    "/api/sse/files-list",
    tags=["SSE"],
    summary="Stream files list updates (Admin)",
    description="Server-Sent Events stream for real-time files list updates. Admin only."
)
async def stream_files_list(
    status: Optional[str] = Query(default=None, description="Filter by processing status"),
    interval: int = Query(default=5, ge=1, le=30, description="Polling interval in seconds"),
    current_user: dict = Depends(get_current_admin_user_sse),
    db: AsyncSession = Depends(get_db_session)
):
    """
    SSE endpoint for real-time files list updates (Admin only).

    - **status**: Optional status filter
    - **interval**: Polling interval (1-30 seconds, default: 5)
    - **token**: JWT token (optional query parameter for EventSource compatibility)

    Returns SSE stream with events:
    - `update`: Files list update
    - `error`: Error occurred

    Example usage in JavaScript:
    ```javascript
    const token = 'your-jwt-token';
    const eventSource = new EventSource(`/api/sse/files-list?token=${token}&interval=5`);

    eventSource.addEventListener('update', (e) => {
        const data = JSON.parse(e.data);
        console.log('Files:', data.files.length, '/', data.total);
        // Update UI with data.files
    });
    ```
    """
    logger.info(f"Admin {current_user.get('username')} started SSE stream for files list")

    return StreamingResponse(
        files_list_event_generator(db, status, interval),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8001,
        reload=settings.debug,
        log_level=settings.log_level.lower()
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8001,
        reload=settings.debug,
        log_level=settings.log_level.lower()
    )
