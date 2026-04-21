from decimal import Decimal
from aiogram.types import CallbackQuery, Message
from aiogram.fsm.context import FSMContext
from states.admin_states import AdminActionStates
from buttons.kb import admin_panel_kb

from services.data_service import UserDataService
from db.database_manager import DatabaseManager

from config import config

import logging

logger = logging.getLogger(__name__)


# ------------------ Пользователи -------------------
async def search_user(callback: CallbackQuery, state: FSMContext):
    if not callback.message:
        return
    await callback.message.answer("🔍 Введите имя или Telegram username для поиска:")
    await state.set_state(AdminActionStates.search_user_input)


async def update_user_balance(callback: CallbackQuery, state: FSMContext):
    if not callback.message:
        return
    await callback.message.answer("💰 Введите username и сумму для корректировки баланса:")
    await state.set_state(AdminActionStates.update_balance_username_input)


async def block_user(callback: CallbackQuery, state: FSMContext):
    """Шаг 1: Запрос username для блокировки"""
    if not callback.message:
        return

    await callback.message.answer("⛔ Введите username пользователя, которого хотите заблокировать:")
    await state.set_state(AdminActionStates.block_user_input)

# ------------------ Финансы -----------------------
async def transactions_history(callback: CallbackQuery):

    if not callback.message:
        return
    
    try: 
        db_url = config.DB_URL
        db = DatabaseManager(db_url)
        await db.connect()
        service = UserDataService(db)

        results = await service.view_25_transactions_logs()
    
        text_lines = ["📊 <b>Последние 25 транзакций</b>:\n"]
        for record in results:
            req_date = record.get("request_date")
            date_str = req_date.strftime('%d.%m.%Y %H:%M') if req_date else "-"
            cost = record.get("request_cost")
            if isinstance(cost, Decimal):
                cost_str = f"{cost:.2f} ₽"
            else:
                cost_str = str(cost)
            
            text_lines.append(
                f"▫️ ID: {record.get('id')} | User ID: {record.get('user_id')}\n"
                f"   Тип: {record.get('request_type')} | Стоимость: {cost_str}\n"
                f"   Статус: {record.get('status')} | Дата: {date_str}\n"
            )

        final_text = "\n".join(text_lines)
        await callback.message.answer(final_text, parse_mode="HTML")

    except Exception as e:
        await callback.message.answer(f"❌ Ошибка при получении транзакций: {e}")
        return


# ------------------ Статистика --------------------
async def users_stats(callback: CallbackQuery):
    if not callback.message:
        return

    # Здесь твой объект для работы с БД
    db_url = config.DB_URL
    db = DatabaseManager(db_url)
    await db.connect()
    service = UserDataService(db)

    total_users = await service.count_users()
    free_users = await service.count_free_users()
    paid_users = await service.count_paid_users()
    new_users = await service.get_new_users(limit=5)  # последние 5 пользователей

    # Формируем текст
    text = (
        f"👥 <b>Статистика пользователей</b>\n\n"
        f"▫️ Всего пользователей: {total_users}\n"
        f"▫️ Пользователий с бесплатными запросами: {free_users}\n"
        f"▫️ Пользователи внесшие депозит: {paid_users}\n\n"
        f"🆕 Последние регистрации:\n"
    )

    for u in new_users:
        registration_date = u['registration_date'].strftime('%d.%m.%Y') if u['registration_date'] else '-'
        text += f"▫️ @{u['username']} – {registration_date}\n"

    await callback.message.answer(text, parse_mode="HTML")
    await callback.answer()


async def view_stats(callback: CallbackQuery):
    if not callback.message:
        return

    db_url = config.DB_URL
    if not db_url:
        await callback.message.answer("❌ Ошибка конфигурации сервера. Невозможно подключиться к базе данных.")
        return

    try:
        db = DatabaseManager(db_url)
        await db.connect()
        service = UserDataService(db)

        total_requests = await service.count_total_requests()
        free_requests = await service.count_free_requests()
        paid_requests = await service.count_paid_requests()
        last_requests = await service.get_last_requests(limit=5)  # последние 5 запросов

        text = (
            f"📈 Активность запросов пользователей:\n\n"
            f"▫️ Всего запросов: {total_requests}\n"
            f"▫️ Бесплатных запросов: {free_requests}\n"
            f"▫️ Платных запросов: {paid_requests}\n"
            f"▫️ Последние запросы:\n"
        )
            
        for req in last_requests:
            request_date = req.get('request_date')
            if request_date is not None:
                date_str = request_date.strftime('%d.%m.%Y %H:%M')
            else:
                date_str = "-"

            text += (
                f"   • Пользователь: @{req.get('username', '-')}\n"
                f"     Тип запроса: {req.get('request_type', '-')}\n"
                f"     Стоимость: {Decimal(req.get('request_cost', 0))} ₽\n"
                f"     Статус: {req.get('status', '-')}\n"
                f"     Дата: {date_str}\n\n"
            )

        await callback.message.answer(text)
    except Exception as e:
        await callback.message.answer(f"❌ Ошибка при получении статистики: {e}")


# ------------------ Техническое -------------------
async def view_logs(callback: CallbackQuery):
    if not callback.message:
        return

    if not callback.message:
        return

    try:
        with open("bot.log", "r", encoding="utf-8") as f:
            lines = f.readlines()[-20:] 
            text = "📝 Последние логи бота:\n\n" + "".join(lines)
        await callback.message.answer(f"<pre>{text}</pre>", parse_mode="HTML")
    except Exception as e:
        await callback.message.answer(f"❌ Не удалось получить логи: {e}")


async def check_status(callback: CallbackQuery):
    if not callback.message:
        return

    status_text = "🛠 <b>Проверка состояния бота</b>\n\n"

    db_status = "❌ Не подключено"
    try:
        db = DatabaseManager(config.DB_URL)
        await db.connect()
        db_status = "✅ Подключено"
        await db.disconnect()
    except Exception as e:
        logger.warning(f"Ошибка подключения к БД: {e}")

    status_text += f"💾 База данных: {db_status}\n"
    status_text += "✅ Состояние бота: работает"

    await callback.message.answer(status_text, parse_mode="HTML")
    await callback.answer()


# ------------------ Универсальные -----------------
async def back_to_admin_panel(callback: CallbackQuery):
    if callback.message:
        await callback.message.answer("⬅️ Возврат в главное меню", reply_markup=admin_panel_kb)


# ------------------ Add Entity --------------------
async def add_entity(callback: CallbackQuery, state: FSMContext):
    """Import and delegate to add_entity_handler"""
    from handlers.add_entity_handler import add_entity_start
    await add_entity_start(callback, state)


# ------------------ Mapping -----------------------
ACTION_MAPPING = {
    # Пользователи
    "search": search_user,
    "update_balance": update_user_balance,
    "block_user": block_user,
    # Финансы
    "transactions_history": transactions_history,
    # Статистика
    "users_stats": users_stats,
    "requests_stats": view_stats,
    # Техническое
    "view_logs": view_logs,
    "check_status": check_status,
    "add_entity": add_entity,
    # Универсальное
    "back": back_to_admin_panel
}
