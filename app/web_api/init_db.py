"""
Database initialization script.
Creates tables for web_users, web_users_requests, and refresh_tokens.

Usage:
    python init_db.py                    # Initialize database
    python init_db.py drop               # Drop all tables
    python init_db.py --create-admin     # Init DB + create first admin
"""
import asyncio
import logging
import sys
import getpass
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import select

from config import settings
from models import Base, WebUser, UserRole, PasswordResetToken
from utils.password import PasswordHandler

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def init_database():
    """Initialize database tables"""
    logger.info("Initializing database...")
    logger.info(f"Database URL: {settings.db_url_async}")

    try:
        # Create async engine
        engine = create_async_engine(
            settings.db_url_async,
            echo=True
        )

        # Create all tables
        async with engine.begin() as conn:
            logger.info("Creating tables...")
            await conn.run_sync(Base.metadata.create_all)
            logger.info("Tables created successfully!")

        await engine.dispose()
        logger.info("Database initialization completed!")

    except Exception as e:
        logger.error(f"Database initialization failed: {e}", exc_info=True)
        sys.exit(1)


async def drop_database():
    """Drop all tables (use with caution!)"""
    logger.warning("⚠️  WARNING: This will drop all web_api tables!")
    response = input("Are you sure you want to continue? (yes/no): ")

    if response.lower() != "yes":
        logger.info("Operation cancelled")
        return

    logger.info("Dropping database tables...")
    logger.info(f"Database URL: {settings.db_url_async}")

    try:
        engine = create_async_engine(
            settings.db_url_async,
            echo=True
        )

        async with engine.begin() as conn:
            logger.info("Dropping tables...")
            await conn.run_sync(Base.metadata.drop_all)
            logger.info("Tables dropped successfully!")

        await engine.dispose()

    except Exception as e:
        logger.error(f"Failed to drop tables: {e}", exc_info=True)
        sys.exit(1)


async def create_first_admin():
    """
    Создает первого admin пользователя после инициализации БД.
    Интерактивно запрашивает данные.
    """
    logger.info("")
    logger.info("=" * 60)
    logger.info("Creating First Admin User")
    logger.info("=" * 60)
    logger.info("")

    # Запрашиваем данные
    username = input("Admin username: ").strip()
    if not username or len(username) < 3:
        logger.error("Username должен быть минимум 3 символа")
        return False

    email = input("Admin email: ").strip()
    if not email or '@' not in email:
        logger.error("Некорректный email")
        return False

    password = getpass.getpass("Password: ")
    password_confirm = getpass.getpass("Confirm password: ")

    if password != password_confirm:
        logger.error("Пароли не совпадают!")
        return False

    if len(password) < 6:
        logger.error("Пароль должен содержать минимум 6 символов")
        return False

    try:
        engine = create_async_engine(settings.db_url_async, echo=False)
        async_session_maker = sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False
        )

        async with async_session_maker() as session:
            # Проверяем существование
            result = await session.execute(
                select(WebUser).where(WebUser.username == username)
            )
            if result.scalar_one_or_none():
                logger.error(f"Пользователь '{username}' уже существует!")
                await engine.dispose()
                return False

            # Создаем admin
            admin = WebUser(
                username=username,
                password_hash=PasswordHandler.hash_password(password),
                email=email,
                role=UserRole.admin,
                balance=0.0,
                free_requests_count=0
            )

            session.add(admin)
            await session.commit()

            logger.info("")
            logger.info("✅ Первый admin успешно создан!")
            logger.info(f"  Username: {username}")
            logger.info(f"  Email: {email}")
            logger.info("")

        await engine.dispose()
        return True

    except Exception as e:
        logger.error(f"Ошибка создания admin: {e}", exc_info=True)
        return False


if __name__ == "__main__":
    if len(sys.argv) > 1:
        if sys.argv[1] == "drop":
            asyncio.run(drop_database())
        elif sys.argv[1] == "--create-admin":
            asyncio.run(init_database())
            asyncio.run(create_first_admin())
        else:
            logger.error(f"Unknown argument: {sys.argv[1]}")
            logger.info("Usage: python init_db.py [drop|--create-admin]")
            sys.exit(1)
    else:
        asyncio.run(init_database())
