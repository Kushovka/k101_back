"""
Централизованный обработчик ошибок для бота.
Ловит все необработанные исключения и отправляет понятные сообщения пользователям.
"""
import logging
from aiogram import Router
from aiogram.types import ErrorEvent, Message, CallbackQuery
from aiogram.fsm.context import FSMContext

logger = logging.getLogger(__name__)
router = Router()


@router.error()
async def error_handler(event: ErrorEvent):
    """
    Глобальный обработчик ошибок.
    Ловит все необработанные исключения в handlers.
    """
    logger.exception(
        f"Unhandled error: {event.exception}",
        exc_info=event.exception
    )

    # Пытаемся отправить сообщение пользователю
    try:
        if event.update.message:
            message: Message = event.update.message
            await message.answer(
                "❌ <b>Произошла ошибка</b>\n\n"
                "К сожалению, при обработке вашего запроса произошла ошибка.\n\n"
                "💡 <b>Что можно сделать:</b>\n"
                "  • Попробуйте повторить запрос\n"
                "  • Проверьте правильность ввода\n"
                "  • Обратитесь в поддержку, если проблема повторяется\n\n"
                "🔄 Используйте /start для возврата в главное меню"
            )

        elif event.update.callback_query:
            callback: CallbackQuery = event.update.callback_query
            await callback.answer(
                "❌ Произошла ошибка. Попробуйте еще раз.",
                show_alert=True
            )

            if callback.message:
                await callback.message.answer(
                    "❌ <b>Произошла ошибка</b>\n\n"
                    "Пожалуйста, попробуйте еще раз или используйте /start"
                )

    except Exception as send_error:
        # Если не удалось отправить сообщение пользователю, просто логируем
        logger.error(
            f"Failed to send error message to user: {send_error}",
            exc_info=True
        )

    # Возвращаем True чтобы ошибка не прерывала работу бота
    return True
