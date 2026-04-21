import logging
from typing import Optional
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.enums import ParseMode

from states.admin_states import AdminActionStates
from handlers.is_admin import is_admin_only
from services.data_service import UserDataService
from db.database_manager import DatabaseManager
from config import config
from buttons.kb import block_user_kb
from callbacks.admin_callbacks import AdminBlockCallback


router = Router()
logger = logging.getLogger(__name__)

# ------------------ Поиск пользователя ------------------
@router.message(AdminActionStates.search_user_input)
@is_admin_only
async def process_search_user(message: Message, state: FSMContext):
    username = None

    if message and message.text: 
        username = message.text.strip()
    else: 
        return

    try:
        db_url = config.DB_URL
        db = DatabaseManager(db_url)
        await db.connect()
        service = UserDataService(db)
        user = await service.get_user_data_by_username(username)

        if not user:
            await message.answer(f"❌ Пользователь @{username} не найден")
            await state.clear()
            return

        reg_date = user.get("registration_date")
        if reg_date:
            reg_date = reg_date.strftime("%d.%m.%Y %H:%M")

        text = (
            f"👤 <b>Пользователь найден</b>\n\n"
            f"▫️ Username: @{user.get('username')}\n"
            f"▫️ Имя: {user.get('first_name') or '-'}\n"
            f"▫️ Фамилия: {user.get('last_name') or '-'}\n"
            f"▫️ Роль: {user.get('role')}\n"
            f"▫️ Баланс: {user.get('balance')} ₽\n"
            f"▫️ Бесплатные запросы: {user.get('free_requests_count')}\n"
            f"▫️ Дата регистрации: {reg_date or '-'}"
        )

        await message.answer(text, parse_mode=ParseMode.HTML)
        await state.clear()

    except Exception as e:
        logger.error(f"process_search_user error: {e}")
        await message.answer("⚠️ Ошибка при поиске пользователя")
        await state.clear()

# ------------------ Обновление баланса ------------------
@router.message(AdminActionStates.update_balance_username_input)
@is_admin_only
async def process_update_balance(message: Message, state: FSMContext):
    try:
        username = None
        amount = 0 
        results = False
        
        if message and message.text: 
            username, amount = message.text.strip().split()
            amount = float(amount)
        try: 

            db_url = config.DB_URL
            db = DatabaseManager(db_url)
            await db.connect()

            service = UserDataService(db)

            if username != None: 
                results = await service.update_user_balance_by_username(username, amount)
            
            if results is True: 
                await message.answer(f"✅ Баланс пользователя @{username} изменён на {amount} ₽")
                await state.clear()

        except Exception as e:
            logger.info(f"Error in process_update_balance: {e}")
            await message.answer(f'❌ Произошла ошибка!')
            await state.clear() 
            return     

    except Exception:
        await message.answer("❌ Формат: username сумма")
    finally:
        await state.clear()

# ------------------ Блокировка ------------------
@router.message(AdminActionStates.block_user_input)
async def process_block_user_input(message: Message, state: FSMContext):
    username = message.text.strip() if message.text else None
    await state.update_data(username=username)

    # Подключение к БД для получения информации о пользователе
    db = DatabaseManager(config.DB_URL)
    await db.connect()
    user_service = UserDataService(db)
    if username != None: 
        user_data = await user_service.get_user_data_by_username(username)
    else:
        await message.answer(f"❌ Пользователь @{username} не найден")
        return

    if not user_data:
        await message.answer(f"❌ Пользователь @{username} не найден")
        await state.clear()
        return

    # Формируем сообщение с данными пользователя и кнопками подтверждения
    text = (
        f"⚠️ Подтверждение блокировки пользователя:\n\n"
        f"▫️ Username: @{user_data.get('username')}\n"
        f"▫️ Имя: {user_data.get('first_name') or '-'}\n"
        f"▫️ Фамилия: {user_data.get('last_name') or '-'}\n"
        f"▫️ Роль: {user_data.get('role')}\n"
        f"▫️ Баланс: {user_data.get('balance')}\n"
    )


    await message.answer(text, reply_markup=block_user_kb(username))
    await state.set_state(AdminActionStates.block_user_confirm)

@router.callback_query(AdminBlockCallback.filter())
async def handle_block_user_confirm(callback: CallbackQuery, callback_data: AdminBlockCallback, state: FSMContext):
    username = callback_data.username
    action = callback_data.action

    if callback.message:  # проверяем, что сообщение доступно
        if action == "confirm":
            db = DatabaseManager(config.DB_URL)
            await db.connect()
            user_service = UserDataService(db)

            # Логика блокировки
            await user_service.block_user_by_username(username)

            await callback.message.answer(f"✅ Пользователь @{username} успешно заблокирован.")
        else:
            await callback.message.answer(f"❌ Блокировка пользователя @{username} отменена.")

    await state.clear()
    await callback.answer()


# ------------------ Пополнение ------------------
@router.message(AdminActionStates.deposit_username_input)
@is_admin_only
async def process_deposit(message: Message, state: FSMContext):
    try:
        if not message or not message.text:
            await message.answer("Введите: username сумма")
            return

        parts = message.text.strip().split()
        if len(parts) != 2:
            await message.answer("Формат: username сумма")
            return

        username = parts[0]
        amount = float(parts[1])

        db_url = config.DB_URL
        db = DatabaseManager(db_url)
        await db.connect()
        service = UserDataService(db)
        result = await service.update_user_balance_by_username(username, amount)

        if result:
            await message.answer(f"Баланс пользователя @{username} пополнен на {amount} руб.")
        else:
            await message.answer(f"Пользователь @{username} не найден.")

    except ValueError:
        await message.answer("Формат: username сумма (сумма должна быть числом)")
    except Exception as e:
        logger.error(f"process_deposit error: {e}")
        await message.answer("Ошибка при пополнении баланса.")
    finally:
        await state.clear()
