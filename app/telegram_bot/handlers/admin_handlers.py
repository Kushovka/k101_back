import logging
from functools import wraps
import inspect

from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from buttons.kb import admin_panel_kb, make_admin_inline_kb
from callbacks.admin_callbacks import AdminCallbackData
from services.admin_actions import ACTION_MAPPING
from handlers.is_admin import is_admin_only

logger = logging.getLogger(__name__)
router = Router()


# ------------------ Главное меню ------------------
@router.message(Command("admin"))
@router.message(F.text == "Админ-панель")
@is_admin_only
async def admin_panel(message: Message):
    await message.answer("Приветствую вас в боте! Выберите действие!", reply_markup=admin_panel_kb)


@router.message(F.text == "⬅️ Назад")
@is_admin_only
async def admin_back(message: Message):
    await message.answer("Возврат в главное меню", reply_markup=admin_panel_kb)


# ------------------ Обработка разделов ------------------
@router.message(F.text.in_({"👤 Пользователи", "💰 Финансы", "📊 Статистика", "🛠 Техническое"}))
@is_admin_only
async def handle_admin_sections(message: Message):
    section_map = {
        "👤 Пользователи": "users",
        "💰 Финансы": "finance",
        "📊 Статистика": "stats",
        "🛠 Техническое": "tech"
    }
    text_map = {
        "users": "👤 Раздел Пользователи:\nВыберите действие:",
        "finance": "💰 Раздел Финансы:\nВыберите действие:",
        "stats": "📊 Раздел Статистика:\nВыберите действие:",
        "tech": "🛠 Раздел Техническое:\nВыберите действие:"
    }

    if not message.text:
        return

    section = section_map.get(message.text)
    if section:
        inline_kb = make_admin_inline_kb(section)
        await message.answer(text_map[section], reply_markup=inline_kb)


# ------------------ Универсальная обработка Callback ------------------
@router.callback_query(AdminCallbackData.filter())
@is_admin_only
async def handle_admin_callbacks(callback: CallbackQuery, callback_data: AdminCallbackData, state: FSMContext):
    action = callback_data.action
    action_func = ACTION_MAPPING.get(action)

    if not action_func:
        if callback.message:
            await callback.message.answer(f"❌ Действие '{action}' пока не реализовано.")
        await callback.answer()
        return

    sig = inspect.signature(action_func)
    params = sig.parameters

    if "state" in params:
        await action_func(callback, state)
    else:
        await action_func(callback)

    # Закрываем "часики"
    await callback.answer()
