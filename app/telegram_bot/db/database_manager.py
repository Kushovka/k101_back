import logging
from typing import Optional
import asyncpg
from asyncpg import Pool

logger = logging.getLogger(__name__)


class DatabaseManager:
    def __init__(self, dsn: Optional[str]):
        self.dsn = dsn
        self.pool: Optional[Pool] = None

    async def connect(self):
        """Создание пула соединений"""
        try: 
            self.pool = await asyncpg.create_pool(
                dsn=self.dsn,
                min_size=1,
                max_size=5,
                command_timeout=30,
                ssl=None,
                statement_cache_size=0
            )

            if not self.pool:
                raise RuntimeError("Failed to create database connection pool")

            logger.info("Database connection pool created successfully")

            async with self.pool.acquire() as conn:
                version = await conn.fetchval('SELECT version()')
                logger.info(f"PostgreSQL version: {version}")

        except Exception as e:
            logger.error(f'Database connection failed: {e}')
            raise

    async def get_pool(self):
        """Получение пула соединений"""
        if not self.pool:
            raise RuntimeError("Database not connected")
        return self.pool

    async def disconnect(self):
        """Закрытие соединений"""
        if self.pool:
            await self.pool.close()
            self.pool = None
            logger.info("Database connection pool closed")