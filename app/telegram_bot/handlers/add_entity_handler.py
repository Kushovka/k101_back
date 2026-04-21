"""
Handler for adding entities manually to the index via Telegram bot
"""
import logging
import httpx
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

from states.admin_states import AdminActionStates
from handlers.is_admin import is_admin_only
from config import config
from buttons.kb import admin_panel_kb

logger = logging.getLogger(__name__)
router = Router()

# Gateway URL
GATEWAY_URL = config.GATEWAY_URL

# Cancel keyboard
cancel_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="❌ Отмена")]],
    resize_keyboard=True,
    one_time_keyboard=False
)


# ================== Start adding entity ==================
async def add_entity_start(callback: CallbackQuery, state: FSMContext):
    """Start adding entity - request phone"""
    if not callback.message:
        return

    await callback.message.answer(
        "➕ <b>Добавление пользователя в индекс</b>\n\n"
        "Введите телефон пользователя в любом формате:\n"
        "• +79001234567\n"
        "• 89001234567\n"
        "• 9001234567\n\n"
        "Или введите 'пропустить' если телефона нет.",
        parse_mode="HTML",
        reply_markup=cancel_kb
    )
    await state.set_state(AdminActionStates.add_entity_phone)


# ================== Phone input ==================
@router.message(AdminActionStates.add_entity_phone)
@is_admin_only
async def add_entity_phone_handler(message: Message, state: FSMContext):
    """Handle phone input"""
    if not message.text:
        return

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Добавление отменено", reply_markup=admin_panel_kb)
        return

    phone = None if message.text.lower() == "пропустить" else message.text.strip()

    await state.update_data(phone=phone)

    await message.answer(
        "📝 Введите имя пользователя:\n"
        "Или 'пропустить' если не знаете",
        reply_markup=cancel_kb
    )
    await state.set_state(AdminActionStates.add_entity_first_name)


# ================== First name input ==================
@router.message(AdminActionStates.add_entity_first_name)
@is_admin_only
async def add_entity_first_name_handler(message: Message, state: FSMContext):
    """Handle first name input"""
    if not message.text:
        return

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Добавление отменено", reply_markup=admin_panel_kb)
        return

    first_name = None if message.text.lower() == "пропустить" else message.text.strip()

    await state.update_data(first_name=first_name)

    await message.answer(
        "📝 Введите фамилию пользователя:\n"
        "Или 'пропустить' если не знаете",
        reply_markup=cancel_kb
    )
    await state.set_state(AdminActionStates.add_entity_last_name)


# ================== Last name input ==================
@router.message(AdminActionStates.add_entity_last_name)
@is_admin_only
async def add_entity_last_name_handler(message: Message, state: FSMContext):
    """Handle last name input"""
    if not message.text:
        return

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Добавление отменено", reply_markup=admin_panel_kb)
        return

    last_name = None if message.text.lower() == "пропустить" else message.text.strip()

    await state.update_data(last_name=last_name)

    await message.answer(
        "📝 Введите отчество пользователя:\n"
        "Или 'пропустить' если не знаете",
        reply_markup=cancel_kb
    )
    await state.set_state(AdminActionStates.add_entity_middle_name)


# ================== Middle name input ==================
@router.message(AdminActionStates.add_entity_middle_name)
@is_admin_only
async def add_entity_middle_name_handler(message: Message, state: FSMContext):
    """Handle middle name input"""
    if not message.text:
        return

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Добавление отменено", reply_markup=admin_panel_kb)
        return

    middle_name = None if message.text.lower() == "пропустить" else message.text.strip()

    await state.update_data(middle_name=middle_name)

    await message.answer(
        "📧 Введите email пользователя:\n"
        "Или 'пропустить' если не знаете",
        reply_markup=cancel_kb
    )
    await state.set_state(AdminActionStates.add_entity_email)


# ================== Email input ==================
@router.message(AdminActionStates.add_entity_email)
@is_admin_only
async def add_entity_email_handler(message: Message, state: FSMContext):
    """Handle email input"""
    if not message.text:
        return

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Добавление отменено", reply_markup=admin_panel_kb)
        return

    email = None if message.text.lower() == "пропустить" else message.text.strip()

    await state.update_data(email=email)

    await message.answer(
        "🔢 Введите возраст пользователя (число от 1 до 120):\n"
        "Или 'пропустить' если не знаете",
        reply_markup=cancel_kb
    )
    await state.set_state(AdminActionStates.add_entity_age)


# ================== Age input ==================
@router.message(AdminActionStates.add_entity_age)
@is_admin_only
async def add_entity_age_handler(message: Message, state: FSMContext):
    """Handle age input"""
    if not message.text:
        return

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Добавление отменено", reply_markup=admin_panel_kb)
        return

    age = None
    if message.text.lower() != "пропустить":
        try:
            age = int(message.text.strip())
            if age < 1 or age > 120:
                await message.answer("❌ Возраст должен быть от 1 до 120. Попробуйте снова:")
                return
        except ValueError:
            await message.answer("❌ Введите число или 'пропустить'. Попробуйте снова:")
            return

    await state.update_data(age=age)

    # Gender keyboard
    gender_kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👨 Мужской"), KeyboardButton(text="👩 Женский")],
            [KeyboardButton(text="Пропустить"), KeyboardButton(text="❌ Отмена")]
        ],
        resize_keyboard=True,
        one_time_keyboard=False
    )

    await message.answer(
        "👤 Выберите пол пользователя:",
        reply_markup=gender_kb
    )
    await state.set_state(AdminActionStates.add_entity_gender)


# ================== Gender input ==================
@router.message(AdminActionStates.add_entity_gender)
@is_admin_only
async def add_entity_gender_handler(message: Message, state: FSMContext):
    """Handle gender input"""
    if not message.text:
        return

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Добавление отменено", reply_markup=admin_panel_kb)
        return

    gender = None
    if message.text == "👨 Мужской":
        gender = "male"
    elif message.text == "👩 Женский":
        gender = "female"

    await state.update_data(gender=gender)

    await message.answer(
        "📝 Введите дополнительные данные в формате JSON:\n"
        "Например: {\"birthday\": \"1990-01-15\", \"passport\": \"1234 567890\"}\n\n"
        "Или 'пропустить' если дополнительных данных нет",
        reply_markup=cancel_kb
    )
    await state.set_state(AdminActionStates.add_entity_additional)


# ================== Additional data input ==================
@router.message(AdminActionStates.add_entity_additional)
@is_admin_only
async def add_entity_additional_handler(message: Message, state: FSMContext):
    """Handle additional data input"""
    if not message.text:
        return

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Добавление отменено", reply_markup=admin_panel_kb)
        return

    additional_data = {}
    if message.text.lower() != "пропустить":
        try:
            import json
            additional_data = json.loads(message.text.strip())
        except json.JSONDecodeError:
            await message.answer("❌ Неверный формат JSON. Попробуйте снова или введите 'пропустить':")
            return

    await state.update_data(additional_data=additional_data)

    # Get all data and show confirmation
    data = await state.get_data()

    # Validate that we have at least one identifier
    if not data.get("phone") and not data.get("email") and not (data.get("first_name") and data.get("last_name")):
        await message.answer(
            "❌ Необходимо указать хотя бы один идентификатор:\n"
            "• Телефон\n"
            "• Email\n"
            "• Имя + Фамилия\n\n"
            "Начните заново с /admin",
            reply_markup=admin_panel_kb
        )
        await state.clear()
        return

    # Format confirmation message
    confirmation = "✅ <b>Подтверждение данных</b>\n\n"

    if data.get("phone"):
        confirmation += f"📱 Телефон: {data['phone']}\n"
    if data.get("first_name"):
        confirmation += f"👤 Имя: {data['first_name']}\n"
    if data.get("last_name"):
        confirmation += f"👤 Фамилия: {data['last_name']}\n"
    if data.get("middle_name"):
        confirmation += f"👤 Отчество: {data['middle_name']}\n"
    if data.get("email"):
        confirmation += f"📧 Email: {data['email']}\n"
    if data.get("age"):
        confirmation += f"🔢 Возраст: {data['age']}\n"
    if data.get("gender"):
        gender_text = "Мужской" if data["gender"] == "male" else "Женский"
        confirmation += f"👤 Пол: {gender_text}\n"
    if data.get("additional_data"):
        import json
        confirmation += f"📝 Доп. данные: {json.dumps(data['additional_data'], ensure_ascii=False, indent=2)}\n"

    confirmation += "\n❓ Всё верно?"

    # Confirmation keyboard
    confirm_kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✅ Подтвердить"), KeyboardButton(text="❌ Отмена")]
        ],
        resize_keyboard=True,
        one_time_keyboard=False
    )

    await message.answer(confirmation, parse_mode="HTML", reply_markup=confirm_kb)
    await state.set_state(AdminActionStates.add_entity_confirm)


# ================== Confirmation ==================
@router.message(AdminActionStates.add_entity_confirm)
@is_admin_only
async def add_entity_confirm_handler(message: Message, state: FSMContext):
    """Handle confirmation and send to Gateway API"""
    if not message.text:
        return

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Добавление отменено", reply_markup=admin_panel_kb)
        return

    if message.text != "✅ Подтвердить":
        await message.answer("❌ Пожалуйста, выберите '✅ Подтвердить' или '❌ Отмена'")
        return

    # Get data
    data = await state.get_data()

    # Prepare request
    request_data = {}
    if data.get("phone"):
        request_data["phone"] = data["phone"]
    if data.get("first_name"):
        request_data["first_name"] = data["first_name"]
    if data.get("last_name"):
        request_data["last_name"] = data["last_name"]
    if data.get("middle_name"):
        request_data["middle_name"] = data["middle_name"]
    if data.get("email"):
        request_data["email"] = data["email"]
    if data.get("age"):
        request_data["age"] = data["age"]
    if data.get("gender"):
        request_data["gender"] = data["gender"]
    if data.get("additional_data"):
        request_data["additional_data"] = data["additional_data"]

    request_data["source_description"] = "Добавлено администратором через Telegram Bot"

    # Send to Gateway API
    try:
        await message.answer("⏳ Отправка данных в индекс...", reply_markup=admin_panel_kb)

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{GATEWAY_URL}/entities/manual",
                json=request_data
            )
            response.raise_for_status()
            result = response.json()

        # Format success message
        success_msg = "✅ <b>Пользователь успешно добавлен в индекс!</b>\n\n"
        success_msg += f"🆔 Entity ID: <code>{result['entity_id'][:16]}...</code>\n"
        success_msg += f"📊 Статус: {result['status']}\n"
        success_msg += f"🔄 Действие: {result['action']}\n\n"
        success_msg += f"ℹ️ {result['message']}\n\n"
        success_msg += "Теперь этот пользователь доступен для поиска через бота!"

        await message.answer(success_msg, parse_mode="HTML")

        logger.info(f"[ADD_ENTITY] Successfully added entity: {result['entity_id']}")

    except httpx.HTTPStatusError as e:
        error_detail = "Неизвестная ошибка"
        try:
            error_detail = e.response.json().get("detail", str(e))
        except (ValueError, AttributeError):
            error_detail = str(e)

        await message.answer(
            f"❌ Ошибка при добавлении в индекс:\n{error_detail}",
            reply_markup=admin_panel_kb
        )
        logger.error(f"[ADD_ENTITY] HTTP error: {e}")

    except httpx.RequestError as e:
        await message.answer(
            f"❌ Ошибка подключения к Gateway:\n{e}",
            reply_markup=admin_panel_kb
        )
        logger.error(f"[ADD_ENTITY] Connection error: {e}")

    except Exception as e:
        await message.answer(
            f"❌ Произошла ошибка:\n{e}",
            reply_markup=admin_panel_kb
        )
        logger.error(f"[ADD_ENTITY] Unexpected error: {e}", exc_info=True)

    finally:
        await state.clear()
