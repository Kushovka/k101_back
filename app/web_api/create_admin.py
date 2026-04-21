"""
CLI утилита для создания admin аккаунтов.

Использование:
    python create_admin.py --username admin --email admin@example.com --password secretpass
    python create_admin.py --username admin --email admin@example.com  # Спросит пароль интерактивно
"""
import asyncio
import argparse
import sys
import logging
import getpass
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import select

from config import settings
from models import WebUser, UserRole
from utils.password import PasswordHandler

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def create_admin_user(
    username: str,
    email: str,
    password: str,
    first_name: str = None,
    last_name: str = None
) -> bool:
    """
    Создает нового admin пользователя в базе данных.

    Args:
        username: Имя пользователя (уникальное)
        email: Email адрес (уникальный)
        password: Пароль (будет захеширован)
        first_name: Имя (опционально)
        last_name: Фамилия (опционально)

    Returns:
        True если пользователь создан, False если возникла ошибка
    """
    logger.info("=" * 60)
    logger.info("Creating Admin User")
    logger.info(f"Database: {settings.db_url_async}")
    logger.info("=" * 60)

    # Создаем async engine
    engine = create_async_engine(
        settings.db_url_async,
        echo=False
    )

    async_session_maker = sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False
    )

    try:
        async with async_session_maker() as session:
            # Проверяем существование username
            result = await session.execute(
                select(WebUser).where(WebUser.username == username)
            )
            existing_user = result.scalar_one_or_none()

            if existing_user:
                logger.error(f"❌ Пользователь с username '{username}' уже существует!")
                return False

            # Проверяем существование email
            if email:
                result = await session.execute(
                    select(WebUser).where(WebUser.email == email)
                )
                existing_email = result.scalar_one_or_none()

                if existing_email:
                    logger.error(f"❌ Пользователь с email '{email}' уже существует!")
                    return False

            # Хешируем пароль
            password_hash = PasswordHandler.hash_password(password)

            # Создаем нового admin пользователя
            new_admin = WebUser(
                username=username,
                password_hash=password_hash,
                email=email,
                first_name=first_name,
                last_name=last_name,
                role=UserRole.admin,
                balance=0.0,
                free_requests_count=0
            )

            session.add(new_admin)
            await session.commit()

            logger.info("")
            logger.info("✅ Admin пользователь успешно создан!")
            logger.info("")
            logger.info(f"  Username: {username}")
            logger.info(f"  Email: {email}")
            logger.info(f"  Role: admin")
            logger.info("")
            logger.info("=" * 60)

            return True

    except Exception as e:
        logger.error(f"❌ Ошибка при создании admin пользователя: {e}", exc_info=True)
        return False
    finally:
        await engine.dispose()


def validate_input(username: str, email: str, password: str) -> bool:
    """Валидация входных данных"""

    # Username validation
    if not username or len(username) < 3 or len(username) > 30:
        logger.error("❌ Username должен быть от 3 до 30 символов")
        return False

    # Email validation (basic)
    if email and '@' not in email:
        logger.error("❌ Некорректный email адрес")
        return False

    # Password validation
    if not password or len(password) < 6:
        logger.error("❌ Пароль должен содержать минимум 6 символов")
        return False

    return True


async def main():
    """Main CLI function"""
    parser = argparse.ArgumentParser(
        description='Создание admin аккаунта для K101 Web API',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Примеры использования:

  # Создать admin с паролем в командной строке
  python create_admin.py --username admin --email admin@example.com --password MySecretPass123

  # Создать admin с интерактивным вводом пароля (рекомендуется)
  python create_admin.py --username admin --email admin@example.com

  # С указанием имени и фамилии
  python create_admin.py --username admin --email admin@k101.com --first-name "Никита" --last-name "Иванов"
        """
    )

    parser.add_argument(
        '--username',
        required=True,
        help='Имя пользователя (3-30 символов, уникальное)'
    )

    parser.add_argument(
        '--email',
        required=True,
        help='Email адрес (уникальный)'
    )

    parser.add_argument(
        '--password',
        help='Пароль (минимум 6 символов). Если не указан - будет запрошен интерактивно'
    )

    parser.add_argument(
        '--first-name',
        help='Имя (опционально)'
    )

    parser.add_argument(
        '--last-name',
        help='Фамилия (опционально)'
    )

    args = parser.parse_args()

    # Получаем пароль
    if args.password:
        password = args.password
    else:
        # Интерактивный ввод пароля (более безопасно)
        password = getpass.getpass('Введите пароль для admin: ')
        password_confirm = getpass.getpass('Подтвердите пароль: ')

        if password != password_confirm:
            logger.error("❌ Пароли не совпадают!")
            sys.exit(1)

    # Валидация
    if not validate_input(args.username, args.email, password):
        sys.exit(1)

    # Создаем admin
    success = await create_admin_user(
        username=args.username,
        email=args.email,
        password=password,
        first_name=args.first_name,
        last_name=args.last_name
    )

    if success:
        logger.info("🎉 Теперь можете использовать эти данные для входа в admin панель!")
        sys.exit(0)
    else:
        logger.error("❌ Не удалось создать admin пользователя")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
