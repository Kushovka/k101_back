import os
import sys
import asyncio
import logging
from logging.handlers import RotatingFileHandler
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from sqlalchemy.ext.asyncio import create_async_engine
from models import Base

from services.data_service import UserDataService
from db.database_manager import DatabaseManager
from handlers.user_handlers import router as user_router
from handlers.common_handlers import router as common_router
from handlers.search_menu_handlers import router as search_menu_router
from handlers.value_tracking_handlers import router as value_tracking_router
from handlers.payment_handlers import router as payment_router
from handlers.admin_handlers import router as admin_router
from handlers.admin_fsm import router as admin_fsm_router
from handlers.add_entity_handler import router as add_entity_router
from handlers.error_handler import router as error_router
from handlers.smart_search_handler import router as smart_search_router
from handlers.appeal_handler import router as appeal_router
from middleware import DbSessionMiddleware, RateLimitMiddleware
from config import config

load_dotenv()

root_logger = logging.getLogger()
root_logger.setLevel(logging.DEBUG)  

file_handler = RotatingFileHandler(
    "bot.log",
    maxBytes=10_000, 
    backupCount=3,
    encoding="utf-8"
)
file_formatter = logging.Formatter(
    "%(asctime)s - %(levelname)s - %(name)s - %(message)s"
)
file_handler.setFormatter(file_formatter)
root_logger.addHandler(file_handler)

console_handler = logging.StreamHandler(sys.stdout)
console_formatter = logging.Formatter(
    "%(asctime)s - %(levelname)s - %(name)s - %(message)s"
)
console_handler.setFormatter(console_formatter)
root_logger.addHandler(console_handler)


async def main():
    async_db_url = os.getenv("DB_URL_ASYNC")
    db_url = os.getenv("DB_URL")

    if not async_db_url:
        root_logger.error("DB_URL_ASYNC не установлен! Завершение работы.")
        sys.exit(1)

    if not db_url:
        root_logger.error("DB_URL не установлен! Завершение работы.")
        sys.exit(1)

    engine = create_async_engine(async_db_url, echo=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()
    root_logger.info("✅ Таблицы успешно созданы (без Alembic)")

    db_manager = DatabaseManager(db_url)
    await db_manager.connect()
    user_data_service = UserDataService(db_manager=db_manager)

    try:
        if not config.BOT_TOKEN:
            root_logger.error("BOT_TOKEN не установлен! Завершение работы.")
            sys.exit(1)

        proxy_url = os.getenv("PROXY_URL")  # e.g. socks5://user:pass@host:port or http://host:port
        session = AiohttpSession(proxy=proxy_url) if proxy_url else None

        bot = Bot(
            token=config.BOT_TOKEN,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
            session=session,
        )

        dp = Dispatcher()

        # Добавляем middleware
        dp.update.middleware(DbSessionMiddleware(db_manager=db_manager))
        dp.update.middleware(RateLimitMiddleware(
            rate_limit=15,  # 15 запросов
            time_window=60,  # За 60 секунд
            block_duration=120  # Блокировка на 2 минуты
        ))


        # Порядок роутеров важен! Более специфичные должны быть первыми
        dp.include_router(admin_router)
        dp.include_router(admin_fsm_router)
        dp.include_router(add_entity_router)  # Add entity to index
        dp.include_router(payment_router)  # Payment handlers (CryptoCloud)
        dp.include_router(search_menu_router)  # Меню поиска
        dp.include_router(value_tracking_router)  # Value tracking (где встречается значение)
        dp.include_router(user_router)  # Поиск handlers
        dp.include_router(appeal_router)  # Обращения в поддержку
        dp.include_router(common_router)  # Общие команды (start, profile, help)
        dp.include_router(smart_search_router)  # Умный поиск (любые сообщения) - перед error!
        dp.include_router(error_router)  # Error handler должен быть последним!

        root_logger.info("Бот успешно запущен!")

        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)

    except Exception as e:
        root_logger.exception(f"Ошибка при запуске бота: {e}")

    finally:
        await db_manager.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        root_logger.info("Бот остановлен вручную")
