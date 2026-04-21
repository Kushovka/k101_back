"""
Pytest fixtures for Admin Panel tests.
"""
import sys
import os
import asyncio
import pytest
from typing import AsyncGenerator
from datetime import datetime, timezone
from decimal import Decimal

# Set test env vars BEFORE importing any app modules (config reads them at import time)
os.environ.setdefault("DEBUG", "true")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-testing-only-32chars!")
os.environ.setdefault("INTERNAL_API_KEY", "test-internal-api-key-for-testing!")
os.environ.setdefault("DB_URL_ASYNC", "sqlite+aiosqlite:///test.db")

# Add admin and web_api directories to path so their local imports resolve
admin_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
web_api_path = os.path.join(os.path.dirname(admin_path), "web_api")
for path in (web_api_path, admin_path):  # admin_path inserted last → ends up first
    if path not in sys.path:
        sys.path.insert(0, path)

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from httpx import AsyncClient, ASGITransport

from main import app
from dependencies import get_current_admin_user, get_db_session
from models import Base, WebUser, WebUserRequest, UserRole


# ============================================================================
# Event loop
# ============================================================================

@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


# ============================================================================
# Database
# ============================================================================

@pytest.fixture(scope="function")
async def test_db_engine():
    import tempfile
    db_fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(db_fd)

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        echo=False,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    await engine.dispose()
    try:
        os.unlink(db_path)
    except OSError:
        pass


@pytest.fixture(scope="function")
async def test_db_session(test_db_engine) -> AsyncGenerator[AsyncSession, None]:
    maker = async_sessionmaker(test_db_engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        yield session


# ============================================================================
# Admin test client
# ============================================================================

@pytest.fixture(scope="function")
async def admin_client(test_db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """HTTP test client for the admin FastAPI app with auth and DB overridden."""

    async def override_get_db():
        yield test_db_session

    async def override_get_admin_user():
        return {"id": 1, "username": "admin", "role": "admin"}

    app.dependency_overrides[get_db_session] = override_get_db
    app.dependency_overrides[get_current_admin_user] = override_get_admin_user

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        yield client

    app.dependency_overrides.clear()


# ============================================================================
# User fixtures
# ============================================================================

@pytest.fixture
async def db_user(test_db_session: AsyncSession) -> WebUser:
    """Regular user without last_login."""
    user = WebUser(
        username="testuser",
        password_hash="$2b$12$fakehashfortesting000000000000000000000000000000000000",
        email="user@example.com",
        role=UserRole.user,
        balance=Decimal("100.00"),
        free_requests_count=5,
        registration_date=datetime.now(timezone.utc),
        last_login=None,
    )
    test_db_session.add(user)
    await test_db_session.commit()
    await test_db_session.refresh(user)
    return user


@pytest.fixture
async def db_user_with_login(test_db_session: AsyncSession) -> WebUser:
    """User that has a last_login timestamp set."""
    user = WebUser(
        username="activeuser",
        password_hash="$2b$12$fakehashfortesting000000000000000000000000000000000000",
        email="active@example.com",
        role=UserRole.user,
        balance=Decimal("50.00"),
        free_requests_count=0,
        registration_date=datetime.now(timezone.utc),
        last_login=datetime(2026, 4, 10, 12, 0, 0, tzinfo=timezone.utc),
    )
    test_db_session.add(user)
    await test_db_session.commit()
    await test_db_session.refresh(user)
    return user


@pytest.fixture
async def db_user_with_requests(test_db_session: AsyncSession, db_user: WebUser) -> WebUser:
    """User with 3 search requests in history."""
    from datetime import timedelta
    requests = [
        WebUserRequest(
            user_id=db_user.id,
            request_type="search_name",
            search_query="Иванов Иван",
            request_cost=Decimal("15.00"),
            status="success",
            results_count=3,
            request_date=datetime.now(timezone.utc) - timedelta(hours=2),
        ),
        WebUserRequest(
            user_id=db_user.id,
            request_type="search_phone",
            search_query="+79001234567",
            request_cost=Decimal("10.00"),
            status="success",
            results_count=1,
            request_date=datetime.now(timezone.utc) - timedelta(hours=1),
        ),
        WebUserRequest(
            user_id=db_user.id,
            request_type="search_email",
            search_query="test@mail.ru",
            request_cost=Decimal("10.00"),
            status="insufficient_funds",
            results_count=None,
            request_date=datetime.now(timezone.utc),
        ),
    ]
    test_db_session.add_all(requests)
    await test_db_session.commit()
    return db_user
