"""
Handlers для меню поиска и различных типов поиска.
"""
import logging
from aiogram import Router, F
from aiogram.types import Message
from aiogram.fsm.context import FSMContext

from buttons.kb import search_menu_kb, main_kb
from buttons.cancel_kb import cancel_kb
from handlers.is_not_blocked import is_not_blocked
from handlers.is_approved import is_approved
from states.user_states import UserStates
from texts.texts import find_by_phone_text, find_by_name_text, find_by_email_text

logger = logging.getLogger(__name__)
router = Router()


@router.message(F.text == "🔍 Поиск")
@is_not_blocked
@is_approved
async def show_search_menu(message: Message, state: FSMContext, **kwargs):
    """Начать поиск (упрощенное UX - сразу в режим ввода)"""
    # Сразу переводим в режим поиска
    await state.set_state(UserStates.waiting_for_universal_search)

    await message.answer(
        "🔍 <b>Универсальный поиск</b>\n\n"
        "Введите данные для поиска:\n\n"
        "📞 <b>Телефон:</b> +79161234567\n"
        "📧 <b>Email:</b> user@mail.ru\n"
        "👤 <b>ФИО:</b> Иван Петров\n"
        "📍 <b>Адрес:</b> Москва, ул. Ленина, 1\n"
        "🆔 <b>СНИЛС:</b> 123-456-789 01\n"
        "🆔 <b>ИНН:</b> 1234567890\n\n"
        "💡 Система автоматически определит тип данных",
        reply_markup=cancel_kb
    )


@router.message(F.text == "⬅️ Назад к главному меню")
@is_not_blocked
async def back_to_main_menu(message: Message, state: FSMContext, **kwargs):
    """Вернуться в главное меню"""
    # Очищаем состояние, если оно было активно
    await state.clear()

    await message.answer(
        "🏠 <b>Главное меню</b>\n\n"
        "Вы вернулись в главное меню.",
        reply_markup=main_kb
    )


@router.message(F.text == "❌ Отмена")
async def cancel_action(message: Message, state: FSMContext):
    """Отменить текущее действие"""
    current_state = await state.get_state()

    if current_state is None:
        await message.answer(
            "ℹ️ Нет активных операций для отмены.",
            reply_markup=main_kb
        )
        return

    await state.clear()
    await message.answer(
        "✅ <b>Операция отменена</b>\n\n"
        "Вы вернулись в главное меню.",
        reply_markup=main_kb
    )
    logger.info(f"User {message.from_user.id if message.from_user else 'Unknown'} cancelled action from state: {current_state}")
