"""
Decorator to check if user is approved by admin.
Users with pending/rejected registration cannot use protected features.
"""
import logging
from functools import wraps
from aiogram.types import Message, CallbackQuery

from services.web_api_client import WebAPIClient
from admins.admin_list import ADMINS

logger = logging.getLogger(__name__)


def is_approved(handler):
    """
    Decorator to check if user's registration is approved by admin.

    Users with 'pending' or 'rejected' status cannot access protected features.
    Only users with 'approved' status can proceed to the handler.
    Admins from the ADMINS list bypass this check entirely.

    Should be applied AFTER @is_not_blocked decorator.
    """
    @wraps(handler)
    async def wrapper(update: Message | CallbackQuery, *args, **kwargs):
        # Get telegram_id from Message or CallbackQuery
        if isinstance(update, Message):
            if not update.from_user:
                await update.answer("❌ Не удалось определить пользователя")
                return
            telegram_id = update.from_user.id
            answer_func = update.answer
        elif isinstance(update, CallbackQuery):
            if not update.from_user:
                await update.answer("❌ Не удалось определить пользователя", show_alert=True)
                return
            telegram_id = update.from_user.id
            # For CallbackQuery, we need to answer the callback and send message
            async def answer_func(text, **kw):
                await update.answer()
                if update.message:
                    await update.message.answer(text, **kw)
        else:
            logger.error(f"is_approved: unexpected update type: {type(update)}")
            return

        # Admins bypass registration check
        if telegram_id in ADMINS:
            return await handler(update, *args, **kwargs)

        try:
            web_api_client = WebAPIClient()
            status_data = await web_api_client.get_registration_status(telegram_id)
            status = status_data.get("status")

            if status == "approved":
                # User is approved, proceed to handler
                return await handler(update, *args, **kwargs)

            elif status == "pending":
                await answer_func(
                    "⏳ <b>Ожидание подтверждения</b>\n\n"
                    "Ваш аккаунт ожидает подтверждения администратором.\n"
                    "Пожалуйста, дождитесь уведомления."
                )
                logger.info(f"User {telegram_id} denied access: registration pending")

            elif status == "rejected":
                reason = status_data.get("rejection_reason", "")
                reason_text = f"\n📝 Причина: {reason}" if reason else ""
                await answer_func(
                    f"❌ <b>Заявка отклонена</b>\n\n"
                    f"Ваша заявка на регистрацию была отклонена.{reason_text}"
                )
                logger.info(f"User {telegram_id} denied access: registration rejected")

            else:  # not_found or unknown
                await answer_func(
                    "❌ <b>Регистрация не найдена</b>\n\n"
                    "Вы не зарегистрированы в системе.\n"
                    "Используйте /start для регистрации."
                )
                logger.info(f"User {telegram_id} denied access: registration not found")

        except Exception as e:
            logger.error(f"Error checking registration status for {telegram_id}: {e}")
            # On error, allow access to avoid blocking users due to API issues
            # This is a fail-open approach - adjust if stricter security is needed
            return await handler(update, *args, **kwargs)

    return wrapper
