"""
Декоратор для проверки оплаты перед выполнением handler'а.
Автоматически проверяет баланс, списывает средства и логирует запрос.
"""
import logging
from functools import wraps
from typing import Callable, Any, Optional
from decimal import Decimal

from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext

from ..services.data_service import UserDataService
from ..texts.texts import insufficient_funds_text

logger = logging.getLogger(__name__)


def require_payment(cost: float, request_type: str):
    """
    Декоратор для проверки оплаты перед выполнением handler'а.

    Args:
        cost: Стоимость операции в рублях
        request_type: Тип запроса для логирования (например, "search_by_name")

    Usage:
        @require_payment(cost=15.0, request_type="search_by_name")
        async def handle_name_search(message: Message, state: FSMContext, user_service: UserDataService, **kwargs):
            # Оплата уже проверена и списана, можно выполнять логику
            ...
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs) -> Any:
            # Извлекаем параметры из args/kwargs
            message: Optional[Message] = None
            state: Optional[FSMContext] = None
            user_service: Optional[UserDataService] = None

            # Ищем в args
            for arg in args:
                if isinstance(arg, Message):
                    message = arg
                elif isinstance(arg, FSMContext):
                    state = arg
                elif isinstance(arg, UserDataService):
                    user_service = arg

            # Ищем в kwargs
            if not message:
                message = kwargs.get('message')
            if not state:
                state = kwargs.get('state')
            if not user_service:
                user_service = kwargs.get('user_service')

            # Проверяем наличие необходимых параметров
            if not message:
                logger.error(f"require_payment decorator: message not found in {func.__name__}")
                return

            if not user_service:
                logger.error(f"require_payment decorator: user_service not found in {func.__name__}")
                await message.answer("❌ Ошибка сервиса. Попробуйте позже.")
                if state:
                    await state.clear()
                return

            # Получаем telegram_id
            user_telegram_id = message.from_user.id if message.from_user else None
            if not user_telegram_id:
                logger.error(f"require_payment decorator: user_telegram_id not found")
                await message.answer("❌ Не удалось определить пользователя.")
                if state:
                    await state.clear()
                return

            # Проверяем баланс и списываем средства
            try:
                success, error_msg = await user_service.process_request_cost(
                    user_telegram_id,
                    request_type,
                    cost
                )

                if not success:
                    logger.info(f"Payment failed for user {user_telegram_id}: {error_msg}")
                    await message.answer(insufficient_funds_text)
                    if state:
                        await state.clear()
                    return

                # Оплата прошла успешно, выполняем handler
                logger.info(f"Payment successful for user {user_telegram_id}: {request_type}, cost={cost}")
                return await func(*args, **kwargs)

            except Exception as e:
                logger.exception(f"Error in require_payment for {func.__name__}: {e}")
                await message.answer("❌ Произошла ошибка при обработке платежа. Попробуйте позже.")
                if state:
                    await state.clear()
                return

        return wrapper
    return decorator


def require_payment_callback(cost: float, request_type: str):
    """
    Декоратор для проверки оплаты для callback handlers.

    Args:
        cost: Стоимость операции в рублях
        request_type: Тип запроса для логирования

    Usage:
        @require_payment_callback(cost=15.0, request_type="details_request")
        async def handle_details_callback(callback: CallbackQuery, state: FSMContext, user_service: UserDataService, **kwargs):
            # Оплата уже проверена и списана
            ...
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs) -> Any:
            # Извлекаем параметры
            callback: Optional[CallbackQuery] = None
            state: Optional[FSMContext] = None
            user_service: Optional[UserDataService] = None

            for arg in args:
                if isinstance(arg, CallbackQuery):
                    callback = arg
                elif isinstance(arg, FSMContext):
                    state = arg
                elif isinstance(arg, UserDataService):
                    user_service = arg

            if not callback:
                callback = kwargs.get('callback')
            if not state:
                state = kwargs.get('state')
            if not user_service:
                user_service = kwargs.get('user_service')

            if not callback or not callback.message:
                logger.error(f"require_payment_callback decorator: callback or message not found")
                return

            if not user_service:
                logger.error(f"require_payment_callback decorator: user_service not found")
                await callback.message.answer("❌ Ошибка сервиса. Попробуйте позже.")
                await callback.answer()
                if state:
                    await state.clear()
                return

            user_telegram_id = callback.from_user.id if callback.from_user else None
            if not user_telegram_id:
                logger.error(f"require_payment_callback decorator: user_telegram_id not found")
                await callback.message.answer("❌ Не удалось определить пользователя.")
                await callback.answer()
                if state:
                    await state.clear()
                return

            try:
                success, error_msg = await user_service.process_request_cost(
                    user_telegram_id,
                    request_type,
                    cost
                )

                if not success:
                    logger.info(f"Payment failed for user {user_telegram_id}: {error_msg}")
                    await callback.message.answer(insufficient_funds_text)
                    await callback.answer()
                    if state:
                        await state.clear()
                    return

                logger.info(f"Payment successful for user {user_telegram_id}: {request_type}, cost={cost}")
                return await func(*args, **kwargs)

            except Exception as e:
                logger.exception(f"Error in require_payment_callback for {func.__name__}: {e}")
                await callback.message.answer("❌ Произошла ошибка при обработке платежа. Попробуйте позже.")
                await callback.answer()
                if state:
                    await state.clear()
                return

        return wrapper
    return decorator
