"""
Pytest fixtures for Web API tests.
Provides database, test client, and mock objects for testing.
"""
import pytest
import asyncio
from typing import AsyncGenerator, Generator
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from httpx import AsyncClient, ASGITransport
import sys
import os

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from main import app
from models import Base, WebUser, UserRole, RefreshToken
from utils.password import PasswordHandler
from utils.jwt_handler import JWTHandler
from config import settings

# Отключаем rate limiter для тестов
settings.rate_limit_enabled = False


# ============================================================================
# Database Fixtures
# ============================================================================

@pytest.fixture(scope="session")
def event_loop() -> Generator:
    """Create an instance of the default event loop for the test session."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="function")
async def test_db_engine():
    """
    Create a test database engine with SQLite file-based DB.
    Each test gets a fresh database.
    Using file mode instead of :memory: to avoid connection pooling issues.
    """
    import tempfile
    import os

    # Create a temporary file for the database
    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    os.close(db_fd)

    # Use SQLite file-based for testing (file:// mode with shared cache)
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        echo=False,
        connect_args={"check_same_thread": False}
    )

    # Create all tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    # Cleanup
    await engine.dispose()

    # Remove temp file
    try:
        os.unlink(db_path)
    except OSError:
        pass


@pytest.fixture(scope="function")
async def test_db_session(test_db_engine) -> AsyncGenerator[AsyncSession, None]:
    """
    Create a test database session.
    Each test gets its own session that commits changes.
    """
    async_session_maker = async_sessionmaker(
        test_db_engine,
        class_=AsyncSession,
        expire_on_commit=False
    )

    async with async_session_maker() as session:
        yield session
        # Don't rollback - let changes persist for the test
        # The database is recreated for each test anyway


# ============================================================================
# Test Client Fixtures
# ============================================================================

@pytest.fixture(scope="function")
async def test_client(test_db_session) -> AsyncGenerator[AsyncClient, None]:
    """
    Create a test HTTP client for FastAPI app.
    Overrides the database dependency to use test database.
    """
    from dependencies import get_db_session

    async def override_get_db():
        yield test_db_session

    app.dependency_overrides[get_db_session] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver"
    ) as client:
        yield client

    app.dependency_overrides.clear()


# ============================================================================
# User Fixtures
# ============================================================================

@pytest.fixture
async def test_user(test_db_session: AsyncSession) -> WebUser:
    """Create a test user with default settings."""
    user = WebUser(
        username="testuser",
        password_hash=PasswordHandler.hash_password("testpassword123"),
        email="test@example.com",
        first_name="Test",
        last_name="User",
        role=UserRole.user,
        balance=100.0,
        free_requests_count=5,
        registration_date=datetime.now(timezone.utc)
    )

    test_db_session.add(user)
    await test_db_session.commit()
    await test_db_session.refresh(user)

    return user


@pytest.fixture
async def test_admin(test_db_session: AsyncSession) -> WebUser:
    """Create a test admin user."""
    admin = WebUser(
        username="admin",
        password_hash=PasswordHandler.hash_password("adminpass123"),
        email="admin@example.com",
        first_name="Admin",
        last_name="User",
        role=UserRole.admin,
        balance=0.0,
        free_requests_count=0,
        registration_date=datetime.now(timezone.utc)
    )

    test_db_session.add(admin)
    await test_db_session.commit()
    await test_db_session.refresh(admin)

    return admin


@pytest.fixture
async def test_user_blocked(test_db_session: AsyncSession) -> WebUser:
    """Create a blocked test user."""
    user = WebUser(
        username="blockeduser",
        password_hash=PasswordHandler.hash_password("blockedpass123"),
        email="blocked@example.com",
        role=UserRole.user,
        is_blocked=True,
        balance=50.0,
        free_requests_count=0,
        registration_date=datetime.now(timezone.utc)
    )

    test_db_session.add(user)
    await test_db_session.commit()
    await test_db_session.refresh(user)

    return user


@pytest.fixture
async def test_user_no_balance(test_db_session: AsyncSession) -> WebUser:
    """Create a user with no balance or free requests."""
    user = WebUser(
        username="pooruser",
        password_hash=PasswordHandler.hash_password("poorpass123"),
        email="poor@example.com",
        role=UserRole.user,
        balance=0.0,
        free_requests_count=0,
        registration_date=datetime.now(timezone.utc)
    )

    test_db_session.add(user)
    await test_db_session.commit()
    await test_db_session.refresh(user)

    return user


# ============================================================================
# Authentication Fixtures
# ============================================================================

@pytest.fixture
def test_access_token(test_user: WebUser) -> str:
    """Generate a valid access token for test user."""
    return JWTHandler.create_access_token(
        data={
            "sub": str(test_user.id),
            "username": test_user.username,
            "role": test_user.role.value
        }
    )


@pytest.fixture
def test_admin_token(test_admin: WebUser) -> str:
    """Generate a valid access token for admin user."""
    return JWTHandler.create_access_token(
        data={
            "sub": str(test_admin.id),
            "username": test_admin.username,
            "role": test_admin.role.value
        }
    )


@pytest.fixture
async def test_refresh_token(test_user: WebUser, test_db_session: AsyncSession) -> str:
    """Create a valid refresh token for test user."""
    refresh_token = JWTHandler.create_refresh_token(
        data={
            "sub": str(test_user.id),
            "username": test_user.username
        }
    )

    import hashlib
    token_hash = hashlib.sha256(refresh_token.encode()).hexdigest()

    refresh_token_record = RefreshToken(
        user_id=test_user.id,
        token_hash=token_hash,
        expires_at=datetime.now() + timedelta(days=7),
        user_agent="pytest",
        ip_address="127.0.0.1"
    )

    test_db_session.add(refresh_token_record)
    await test_db_session.commit()

    return refresh_token


@pytest.fixture
def expired_token() -> str:
    """Generate an expired access token."""
    return JWTHandler.create_access_token(
        data={"sub": "999", "username": "expired"},
        expires_delta=timedelta(seconds=-1)  # Already expired
    )


# ============================================================================
# Mock Service Fixtures
# ============================================================================

@pytest.fixture
def mock_opensearch(mocker):
    """Mock OpenSearch client for search tests."""
    mock = mocker.Mock()
    mock.search = mocker.AsyncMock(return_value={
        "hits": {
            "total": {"value": 0},
            "hits": []
        }
    })
    return mock


@pytest.fixture
def mock_email_service(mocker):
    """Mock email service to prevent actual email sending in tests."""
    mock = mocker.patch("services.email_service.EmailService.send_email")
    mock.return_value = True
    return mock


@pytest.fixture
def mock_gateway(mocker):
    """Mock Gateway service for integration tests."""
    # Mock SearchService methods instead of httpx directly
    mock_search_response = {
        "status": "success",
        "results": [],
        "total": 0,
        "count": 0,
        "page": 1,
        "page_size": 10,
        "total_pages": 0
    }

    mocker.patch("services.search_service.SearchService.search_by_name", return_value=mock_search_response)
    mocker.patch("services.search_service.SearchService.search_by_phone", return_value=mock_search_response)
    mocker.patch("services.search_service.SearchService.search_by_email", return_value=mock_search_response)

    return mock_search_response


# ============================================================================
# Test Data Fixtures
# ============================================================================

@pytest.fixture
def sample_user_data() -> dict:
    """Sample user registration data."""
    return {
        "username": "newuser",
        "password": "SecurePass123!",
        "email": "newuser@example.com",
        "first_name": "New",
        "last_name": "User"
    }


@pytest.fixture
def sample_login_data() -> dict:
    """Sample login credentials."""
    return {
        "username": "testuser",
        "password": "testpassword123"
    }


@pytest.fixture
def sample_search_data() -> dict:
    """Sample search query data."""
    return {
        "name": "Иванов Иван",
        "phone": "+79001234567",
        "email": "ivanov@example.com"
    }


# ============================================================================
# Cleanup Fixtures
# ============================================================================

@pytest.fixture(autouse=True)
async def cleanup_after_test():
    """Cleanup after each test."""
    yield
    # Add any cleanup logic here if needed
