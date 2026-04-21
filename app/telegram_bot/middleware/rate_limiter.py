"""
Rate Limiting Middleware для защиты от спама и DDoS атак.
"""
import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Callable, Dict, Any, Awaitable

from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, TelegramObject

logger = logging.getLogger(__name__)


class RateLimitMiddleware(BaseMiddleware):
    """
    Middleware для ограничения частоты запросов от пользователей.

    Использует алгоритм sliding window для отслеживания запросов.
    """

    def __init__(
        self,
        rate_limit: int = 10,  # Максимум запросов
        time_window: int = 60,  # За период (секунды)
        block_duration: int = 300  # Время блокировки при превышении (секунды)
    ):
        """
        Args:
            rate_limit: Максимальное количество запросов
            time_window: Временное окно в секундах
            block_duration: Время блокировки при превышении лимита (секунды)
        """
        super().__init__()
        self.rate_limit = rate_limit
        self.time_window = time_window
        self.block_duration = block_duration

        # Хранилище запросов: {user_id: [timestamp1, timestamp2, ...]}
        self.user_requests: Dict[int, list[datetime]] = defaultdict(list)

        # Заблокированные пользователи: {user_id: block_until_timestamp}
        self.blocked_users: Dict[int, datetime] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any]
    ) -> Any:
        """Обработчик middleware"""

        # Определяем user_id
        user_id = None
        if isinstance(event, Message) and event.from_user:
            user_id = event.from_user.id
        elif isinstance(event, CallbackQuery) and event.from_user:
            user_id = event.from_user.id

        if not user_id:
            # Если не удалось определить user_id, пропускаем
            return await handler(event, data)

        # Проверяем, заблокирован ли пользователь
        if user_id in self.blocked_users:
            block_until = self.blocked_users[user_id]
            if datetime.now() < block_until:
                # Пользователь всё ещё заблокирован
                remaining_seconds = int((block_until - datetime.now()).total_seconds())
                logger.warning(f"User {user_id} is rate limited. Blocked for {remaining_seconds}s more")

                # Отправляем предупреждение
                if isinstance(event, Message):
                    await event.answer(
                        f"⚠️ <b>Превышен лимит запросов</b>\n\n"
                        f"Вы временно заблокированы за слишком частые запросы.\n\n"
                        f"⏱ Разблокировка через: <b>{remaining_seconds} сек</b>\n\n"
                        f"💡 Пожалуйста, используйте бот умеренно."
                    )
                elif isinstance(event, CallbackQuery):
                    await event.answer(
                        f"⚠️ Превышен лимит. Подождите {remaining_seconds} сек",
                        show_alert=True
                    )

                return  # Блокируем выполнение handler'а
            else:
                # Время блокировки истекло, удаляем из заблокированных
                del self.blocked_users[user_id]
                logger.info(f"User {user_id} unblocked after rate limit timeout")

        # Очищаем старые запросы (за пределами временного окна)
        now = datetime.now()
        cutoff_time = now - timedelta(seconds=self.time_window)

        if user_id in self.user_requests:
            self.user_requests[user_id] = [
                ts for ts in self.user_requests[user_id]
                if ts > cutoff_time
            ]

        # Проверяем количество запросов
        request_count = len(self.user_requests[user_id])

        if request_count >= self.rate_limit:
            # Превышен лимит - блокируем пользователя
            block_until = now + timedelta(seconds=self.block_duration)
            self.blocked_users[user_id] = block_until

            logger.warning(
                f"User {user_id} exceeded rate limit ({request_count}/{self.rate_limit} in {self.time_window}s). "
                f"Blocked until {block_until}"
            )

            # Отправляем предупреждение о блокировке
            if isinstance(event, Message):
                await event.answer(
                    f"⚠️ <b>Превышен лимит запросов!</b>\n\n"
                    f"Вы сделали слишком много запросов за короткое время.\n\n"
                    f"⏱ Временная блокировка: <b>{self.block_duration} сек</b>\n\n"
                    f"💡 Лимит: {self.rate_limit} запросов в {self.time_window} секунд"
                )
            elif isinstance(event, CallbackQuery):
                await event.answer(
                    f"⚠️ Превышен лимит! Блокировка на {self.block_duration} сек",
                    show_alert=True
                )

            return  # Блокируем выполнение handler'а

        # Добавляем текущий запрос
        self.user_requests[user_id].append(now)

        # Логируем для мониторинга
        if request_count > self.rate_limit * 0.7:  # Предупреждение при 70% лимита
            logger.info(
                f"User {user_id} approaching rate limit: {request_count + 1}/{self.rate_limit}"
            )

        # Выполняем handler
        return await handler(event, data)

    def get_user_stats(self, user_id: int) -> Dict[str, Any]:
        """
        Получить статистику запросов пользователя (для мониторинга).

        Returns:
            Dict с информацией о количестве запросов и статусе блокировки
        """
        now = datetime.now()
        cutoff_time = now - timedelta(seconds=self.time_window)

        # Очищаем старые запросы
        if user_id in self.user_requests:
            self.user_requests[user_id] = [
                ts for ts in self.user_requests[user_id]
                if ts > cutoff_time
            ]

        request_count = len(self.user_requests.get(user_id, []))

        is_blocked = user_id in self.blocked_users
        block_until = self.blocked_users.get(user_id)

        return {
            "user_id": user_id,
            "requests_in_window": request_count,
            "rate_limit": self.rate_limit,
            "time_window": self.time_window,
            "is_blocked": is_blocked,
            "block_until": block_until,
            "remaining_time": int((block_until - now).total_seconds()) if block_until and is_blocked else 0
        }

    def reset_user(self, user_id: int):
        """Сбросить ограничения для пользователя (для админов)"""
        if user_id in self.user_requests:
            del self.user_requests[user_id]
        if user_id in self.blocked_users:
            del self.blocked_users[user_id]
        logger.info(f"Rate limit reset for user {user_id}")
