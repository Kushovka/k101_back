import asyncio
import logging
from typing import Optional, Dict, Any, List, Tuple
from db.database_manager import DatabaseManager
from validator import PhoneValidator

logger = logging.getLogger(__name__)


def db_safe(func):
    """Декоратор для безопасного вызова методов с БД, логирует ошибки и фиксирует user_request при наличии telegram_id."""
    async def wrapper(self, *args, **kwargs):
        try:
            return await func(self, *args, **kwargs)
        except Exception as e:
            logger.error(f"Database error in {func.__name__}: {e}")
            telegram_id = kwargs.get("telegram_id") or (args[0] if args else None)
            if isinstance(telegram_id, int):
                await self.log_user_request(telegram_id, func.__name__, 0.0, "failed_db_error")
            return None
    return wrapper


class UserDataService:
    def __init__(self, db_manager: DatabaseManager):
        self.db_manager = db_manager

    # ----------------------
    # Вспомогательные методы
    # ----------------------

    async def _get_pool(self):
        pool = await self.db_manager.get_pool()
        if not pool:
            raise RuntimeError("Database connection pool not established")
        return pool

    async def _fetch_record(self, query: str, *args) -> Optional[Dict[str, Any]]:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            record = await conn.fetchrow(query, *args)
            return dict(record) if record else None

    async def _fetch_records(self, query: str, *args) -> List[Dict[str, Any]]:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            records = await conn.fetch(query, *args)
            return [dict(r) for r in records] if records else []

    async def _execute(self, query: str, *args) -> Any:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            return await conn.execute(query, *args)

    # ----------------------
    # Работа с пользователем
    # ----------------------

    @db_safe
    async def get_or_create_user(
        self,
        telegram_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        status: Optional[str] = None,
        referred_by: Optional[int] = None,
    ) -> Tuple[Dict[str, Any], bool]:
        """Возвращает пользователя или создаёт нового."""
        user = await self.get_user_data(telegram_id)
        if user:
            logger.info(f"User {telegram_id} found in DB.")
            return user, False

        insert_query = """
            INSERT INTO users (
                user_telegram_id, username, first_name, last_name, role,
                balance, free_requests_count, registration_date, is_blocked, referred_by
            )
            VALUES ($1, $2, $3, $4, $5, 0.0, 5, CURRENT_TIMESTAMP, FALSE, $6)
            RETURNING id, user_telegram_id, username, first_name, last_name, role,
                    balance, free_requests_count, registration_date, is_blocked, referred_by
        """
        new_user = await self._fetch_record(
            insert_query,
            telegram_id, username, first_name, last_name, status, referred_by
        )
        if not new_user:
            raise RuntimeError(f"Failed to create user {telegram_id}")

        logger.info(f"New user {telegram_id} created with 5 free requests. Referred by: {referred_by}")
        return new_user, True

    @db_safe
    async def get_user_data(self, telegram_id: int) -> Optional[Dict[str, Any]]:
        """Получает полные данные пользователя по telegram_id."""
        query = """
            SELECT id, user_telegram_id, username, first_name, last_name, role, balance, free_requests_count, registration_date, is_blocked
            FROM users
            WHERE user_telegram_id = $1
        """
        return await self._fetch_record(query, telegram_id)
    
    @db_safe
    async def get_user_data_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        """Получает полные данные пользователя по username."""
        query = """
            SELECT username, first_name, last_name, role, balance, free_requests_count, registration_date, is_blocked
            FROM users
            WHERE username = $1
        """
        return await self._fetch_record(query, username)

    @db_safe
    async def get_user_by_phone(self, phone: str) -> Optional[Dict[str, Any]]:
        """Получает данные пользователя по номеру телефона из таблицы user_phones."""
        query = """
            SELECT u.id, u.user_telegram_id, u.username, u.first_name, u.last_name,
                   u.role, u.balance, u.free_requests_count, u.registration_date, u.is_blocked
            FROM users u
            INNER JOIN user_phones up ON u.id = up.user_id
            WHERE up.phone = $1
            LIMIT 1
        """
        return await self._fetch_record(query, phone)
    
    @db_safe
    async def count_users(self) -> int:
        query = "SELECT COUNT(*) AS total FROM users"
        result = await self._fetch_record(query)
        return result["total"] if result else 0

    @db_safe
    async def count_free_users(self) -> int:
        # Кол-во пользователей с бесплатными запросами > 0
        query = "SELECT COUNT(*) AS total FROM users WHERE free_requests_count > 0"
        result = await self._fetch_record(query)
        return result["total"] if result else 0

    @db_safe
    async def count_paid_users(self) -> int:
        # Кол-во пользователей с положительным балансом
        query = "SELECT COUNT(*) AS total FROM users WHERE balance > 0"
        result = await self._fetch_record(query)
        return result["total"] if result else 0

    @db_safe
    async def get_new_users(self, limit: int = 5) -> list[dict]:
        # Валидация и ограничение limit для безопасности
        limit = max(1, min(int(limit), 100))  # От 1 до 100
        query = """
            SELECT username, first_name, last_name, registration_date
            FROM users
            ORDER BY registration_date DESC
            LIMIT $1
        """
        results = await self._fetch_records(query, limit)
        return results or []
    
    @db_safe
    async def block_user_by_username(self, username: str):
        query = "UPDATE users SET is_blocked = TRUE WHERE username = $1"
        await self._execute(query, username)


    # ----------------------
    # Работа с балансом
    # ----------------------

    @db_safe
    async def update_user_balance(self, telegram_id: int, amount: float) -> bool:
        query = """
            UPDATE users
            SET balance = balance + $1
            WHERE user_telegram_id = $2
            RETURNING balance
        """
        updated = await self._fetch_record(query, amount, telegram_id)
        if updated:
            logger.info(f"User {telegram_id} balance updated by {amount}. New balance: {updated['balance']}")
            return True
        return False
    
    @db_safe
    async def update_user_balance_by_username(self, username: str, amount: float) -> bool:
        query = """
            UPDATE users
            SET balance = balance + $1
            WHERE username = $2
            RETURNING balance
        """
        updated = await self._fetch_record(query, amount, username)
        if updated:
            logger.info(f"User {username} balance updated by {amount}. New balance: {updated['balance']}")
            return True
        return False

    @db_safe
    async def decrement_free_requests(self, telegram_id: int) -> bool:
        query = """
            UPDATE users
            SET free_requests_count = free_requests_count - 1
            WHERE user_telegram_id = $1 AND free_requests_count > 0
        """
        result = await self._execute(query, telegram_id)
        if result == "UPDATE 1":
            logger.info(f"Free request decremented for user {telegram_id}")
            return True
        return False

    # ----------------------
    # Обработка стоимости запроса
    # ----------------------

    async def process_request_cost(self, telegram_id: int, request_type: str, cost: float) -> Tuple[bool, Optional[str]]:
        """Обрабатывает бесплатные запросы и списание баланса."""
        user_data = await self.get_user_data(telegram_id)
        if not user_data:
            await self.log_user_request(telegram_id, request_type, cost, "failed_no_user")
            return False, "User not found."

        if user_data["free_requests_count"] > 0 and await self.decrement_free_requests(telegram_id):
            await self.log_user_request(telegram_id, request_type, 0.0, "free_success")
            return True, None

        if user_data["balance"] >= cost:
            if await self.update_user_balance(telegram_id, -cost):
                await self.log_user_request(telegram_id, request_type, cost, "paid_success")
                return True, None
            else:
                await self.log_user_request(telegram_id, request_type, cost, "failed_payment")
                return False, "Payment failed."

        await self.log_user_request(telegram_id, request_type, cost, "failed_insufficient_funds")
        return False, "Insufficient funds."

    # ----------------------
    # Логирование запросов
    # ----------------------

    @db_safe
    async def log_user_request(self, telegram_id: int, request_type: str, request_cost: float, status: str):
        user = await self.get_user_data(telegram_id)
        if not user:
            logger.error(f"Cannot log request: user {telegram_id} not found.")
            return

        query = """INSERT INTO users_requests (user_id, request_type, request_cost, status)
        VALUES ($1, $2, $3, $4)"""
        await self._execute(query, user["id"], request_type, request_cost, status)
        logger.info(f"Logged request for user {telegram_id}: {request_type}, cost={request_cost}, status={status}")

    @db_safe
    async def view_25_transactions_logs(self): 
        query = """
        SELECT *
        FROM users_requests
        ORDER BY request_date DESC
        LIMIT 25
        """
        records = await self._fetch_records(query=query)
        logger.info(f"Logged request for view to last 25 transactions, got {len(records)} records")
        return records
    
    @db_safe
    async def count_total_requests(self) -> int:
        query = "SELECT COUNT(*) AS total FROM users_requests"
        result = await self._fetch_record(query)
        return result["total"] if result else 0

    @db_safe
    async def count_free_requests(self) -> int:
        query = "SELECT COUNT(*) AS total FROM users_requests WHERE request_cost = 0"
        result = await self._fetch_record(query)
        return result["total"] if result else 0

    @db_safe
    async def count_paid_requests(self) -> int:
        query = "SELECT COUNT(*) AS total FROM users_requests WHERE request_cost > 0"
        result = await self._fetch_record(query)
        return result["total"] if result else 0

    @db_safe
    async def get_last_requests(self, limit: int = 5) -> list[dict]:
        # Валидация и ограничение limit для безопасности
        limit = max(1, min(int(limit), 100))  # От 1 до 100
        query = """
        SELECT ur.*, u.username
        FROM users_requests ur
        LEFT JOIN users u ON ur.user_id = u.id
        ORDER BY ur.request_date DESC
        LIMIT $1
        """
        results = await self._fetch_records(query, limit)
        return results or []

    @db_safe
    async def get_user_requests(self, telegram_id: int, limit: int = 10) -> list[dict]:
        """Получает историю запросов конкретного пользователя по telegram_id."""
        limit = max(1, min(int(limit), 50))  # От 1 до 50
        query = """
        SELECT ur.id, ur.request_type, ur.request_cost, ur.status, ur.request_date
        FROM users_requests ur
        INNER JOIN users u ON ur.user_id = u.id
        WHERE u.user_telegram_id = $1
        ORDER BY ur.request_date DESC
        LIMIT $2
        """
        results = await self._fetch_records(query, telegram_id, limit)
        return results or []

    @db_safe
    async def count_user_requests(self, telegram_id: int) -> int:
        """Получает общее количество запросов пользователя."""
        query = """
        SELECT COUNT(*) AS total
        FROM users_requests ur
        INNER JOIN users u ON ur.user_id = u.id
        WHERE u.user_telegram_id = $1
        """
        result = await self._fetch_record(query, telegram_id)
        return result["total"] if result else 0

    # ----------------------
    # Реферальная система
    # ----------------------

    @db_safe
    async def count_referrals(self, telegram_id: int) -> int:
        """Получает количество приглашенных пользователей."""
        query = """
        SELECT COUNT(*) AS total
        FROM users
        WHERE referred_by = $1
        """
        result = await self._fetch_record(query, telegram_id)
        return result["total"] if result else 0

    @db_safe
    async def get_referrals(self, telegram_id: int, limit: int = 10) -> list[dict]:
        """Получает список приглашенных пользователей."""
        limit = max(1, min(int(limit), 50))
        query = """
        SELECT user_telegram_id, username, first_name, registration_date
        FROM users
        WHERE referred_by = $1
        ORDER BY registration_date DESC
        LIMIT $2
        """
        results = await self._fetch_records(query, telegram_id, limit)
        return results or []

    @db_safe
    async def add_referral_bonus(self, telegram_id: int, bonus_requests: int = 2) -> bool:
        """Начисляет бонусные бесплатные запросы за реферала."""
        query = """
        UPDATE users
        SET free_requests_count = free_requests_count + $1
        WHERE user_telegram_id = $2
        RETURNING free_requests_count
        """
        result = await self._fetch_record(query, bonus_requests, telegram_id)
        if result:
            logger.info(f"Added {bonus_requests} bonus requests to user {telegram_id}. New total: {result['free_requests_count']}")
            return True
        return False


    # ----------------------
    # Поиск информации
    # ----------------------



    