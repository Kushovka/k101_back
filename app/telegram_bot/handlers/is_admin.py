from functools import wraps
from aiogram.types import Message, CallbackQuery
from admins.admin_list import ADMINS

def is_admin_only(handler):
    @wraps(handler)
    async def wrapper(event: Message | CallbackQuery, *args, **kwargs):
        user_id = getattr(event.from_user, "id", None)
        if not user_id or user_id not in ADMINS:
            if isinstance(event, Message):
                await event.answer("У вас нет прав администратора.")
            elif isinstance(event, CallbackQuery) and event.message:
                await event.message.answer("У вас нет прав администратора.")
                await event.answer()
            return
        return await handler(event, *args, **kwargs)
    return wrapper