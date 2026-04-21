"""
Handler для умного поиска - автоматическое определение данных в сообщении.
Срабатывает на любое сообщение без активного FSM состояния.
"""
import os
import logging
from decimal import Decimal
from typing import Optional

from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from utils.smart_input_detector import detect_searchable_data, DetectedData
from utils.field_formatter import format_fields_by_category
from callbacks.user_callbacks import UserCallbackData, QuickSearchCallbackData
from services.search_client import PeopleSearchClient
from services.data_service import UserDataService
from db.database_manager import DatabaseManager
from handlers.is_not_blocked import is_not_blocked
from handlers.is_approved import is_approved
from texts.texts import insufficient_funds_text

logger = logging.getLogger(__name__)
router = Router()

# Стоимость запросов
REQUEST_COST_PHONE = Decimal("10.0")
REQUEST_COST_EMAIL = Decimal("10.0")
REQUEST_COST_NAME = Decimal("15.0")
REQUEST_COST_ADDRESS = Decimal("10.0")


def escape_html(text: str) -> str:
    """Экранирует HTML спецсимволы"""
    return (str(text)
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&#x27;'))


def format_brief_person_info(core: dict, result_number: int, total_sources: int = 1, total_records: int = 1) -> str:
    """Форматирует краткую информацию о человеке."""
    first_name = core.get('first_name', 'Не указано')
    last_name = core.get('last_name', '')
    middle_name = core.get('middle_name', '')
    full_name_parts = [p for p in [last_name, first_name, middle_name] if p]
    full_name = ' '.join(full_name_parts) if full_name_parts else first_name

    # Получаем телефоны и emails как массивы
    phones_data = core.get('phones') or core.get('phone')
    emails_data = core.get('emails') or core.get('email')

    # Преобразуем в списки если это не массивы
    phones = phones_data if isinstance(phones_data, list) else ([phones_data] if phones_data else [])
    emails = emails_data if isinstance(emails_data, list) else ([emails_data] if emails_data else [])

    response = (
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔍 <b>Результат #{result_number}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>ФИО:</b> {full_name}\n"
    )

    birthday_data = core.get("birthday") or core.get("birthdays")
    if birthday_data:
        if isinstance(birthday_data, list) and birthday_data:
            birthday_str = str(birthday_data[0])
        else:
            birthday_str = str(birthday_data)
        if ' ' in birthday_str:
            birthday_str = birthday_str.split(' ')[0]
        response += f"🎂 <b>Дата рождения:</b> {escape_html(birthday_str)}\n"
    else:
        response += f"🎂 <b>Дата рождения:</b> —\n"

    # Показываем ВСЕ телефоны
    if phones:
        if len(phones) == 1:
            response += f"📞 <b>Телефон:</b> <code>{phones[0]}</code>\n"
        else:
            response += f"📞 <b>Телефоны:</b>\n"
            for phone in phones[:5]:  # Максимум 5 телефонов
                response += f"   • <code>{phone}</code>\n"
            if len(phones) > 5:
                response += f"   <i>...и еще {len(phones) - 5}</i>\n"
    else:
        response += f"📞 <b>Телефон:</b> <code>—</code>\n"

    # Показываем ВСЕ emails
    if emails:
        if len(emails) == 1:
            response += f"📧 <b>Email:</b> <code>{emails[0]}</code>\n"
        else:
            response += f"📧 <b>Email:</b>\n"
            for email in emails[:5]:  # Максимум 5 emails
                response += f"   • <code>{email}</code>\n"
            if len(emails) > 5:
                response += f"   <i>...и еще {len(emails) - 5}</i>\n"
    else:
        response += f"📧 <b>Email:</b> <code>—</code>\n"

    response += f"\n📊 Найдено <b>{total_records}</b> запис(ей) из <b>{total_sources}</b> источник(ов)"

    return response


def _truncate_for_callback(value: str, search_type: str, max_bytes: int = 64) -> str:
    """Обрезает значение чтобы callback_data не превышал лимит Telegram (64 байта)."""
    prefix = f"qsearch:{search_type}:"
    available = max_bytes - len(prefix.encode('utf-8'))
    encoded = value.encode('utf-8')
    if len(encoded) <= available:
        return value
    # Обрезаем по байтам, не ломая UTF-8 символы
    truncated = encoded[:available].decode('utf-8', errors='ignore')
    return truncated


def build_quick_search_keyboard(detected: DetectedData, store_addresses: bool = False) -> InlineKeyboardMarkup:
    """Создает клавиатуру с кнопками быстрого поиска.

    Аргументы:
        detected: Обнаруженные данные.
        store_addresses: Если True, для кнопок адресов используется индексный ключ
                         (__addr_0__, __addr_1__) вместо самого значения. Полный
                         адрес при этом должен быть сохранён в FSM state под ключом
                         'quick_search_addresses' до вызова этой функции.
    """
    buttons = []

    # Кнопки для телефонов
    for phone in detected.phones[:3]:  # Максимум 3 телефона
        display = phone if len(phone) <= 20 else phone[:17] + "..."
        cb_value = _truncate_for_callback(phone, "phone")
        buttons.append([InlineKeyboardButton(
            text=f"📞 Поиск: {display}",
            callback_data=QuickSearchCallbackData(search_type="phone", value=cb_value).pack()
        )])

    # Кнопки для email
    for email in detected.emails[:3]:  # Максимум 3 email
        display = email if len(email) <= 25 else email[:22] + "..."
        cb_value = _truncate_for_callback(email, "email")
        buttons.append([InlineKeyboardButton(
            text=f"📧 Поиск: {display}",
            callback_data=QuickSearchCallbackData(search_type="email", value=cb_value).pack()
        )])

    # Кнопки для имен
    for name in detected.names[:2]:  # Максимум 2 имени
        display = name if len(name) <= 25 else name[:22] + "..."
        cb_value = _truncate_for_callback(name, "name")
        buttons.append([InlineKeyboardButton(
            text=f"👤 Поиск: {display}",
            callback_data=QuickSearchCallbackData(search_type="name", value=cb_value).pack()
        )])

    # Кнопки для адресов
    for i, addr in enumerate(detected.addresses[:2]):  # Максимум 2 адреса
        display = addr if len(addr) <= 25 else addr[:22] + "..."
        if store_addresses:
            # Адрес сохранён в FSM state — передаём только индекс (не вмещается в 64 байта)
            cb_value = f"__addr_{i}__"
        else:
            cb_value = _truncate_for_callback(addr, "address")
        buttons.append([InlineKeyboardButton(
            text=f"📍 Поиск: {display}",
            callback_data=QuickSearchCallbackData(search_type="address", value=cb_value).pack()
        )])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def build_search_menu_keyboard() -> InlineKeyboardMarkup:
    """Создает inline клавиатуру для перехода к поиску."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="📞 Поиск по телефону",
            callback_data=UserCallbackData(action="try_again_phone").pack()
        )],
        [InlineKeyboardButton(
            text="📧 Поиск по email",
            callback_data=UserCallbackData(action="try_again_email").pack()
        )],
        [InlineKeyboardButton(
            text="👤 Поиск по имени",
            callback_data=UserCallbackData(action="try_again_name").pack()
        )],
        [InlineKeyboardButton(
            text="📍 Поиск по адресу",
            callback_data=UserCallbackData(action="try_again_address").pack()
        )],
    ])


@router.message(F.text)
@is_not_blocked
@is_approved
async def smart_search_handler(message: Message, state: FSMContext, **kwargs):
    """
    Обработчик любых текстовых сообщений.
    Анализирует текст и предлагает поиск если найдены данные.
    """
    # Проверяем, что нет активного FSM состояния
    current_state = await state.get_state()
    if current_state is not None:
        # Есть активное состояние - пропускаем, другой handler обработает
        return

    if not message.text:
        return

    text = message.text.strip()

    # Игнорируем команды и кнопки меню
    if text.startswith('/'):
        return

    menu_buttons = {
        "🔍 Поиск", "👤 Личный кабинет", "💰 Пополнить баланс", "ℹ️ Помощь",
        "🔍 Начать поиск", "🔎 Где встречается?", "🔥 Подозрительные значения",
        "⬅️ Назад к главному меню", "👨‍💼 Админ-панель", "⬅️ Назад",
        "👤 Пользователи", "💰 Финансы", "📊 Статистика", "🛠 Техническое",
        "Найти по телефону!", "📞 Найти по телефону", "Найти по ФИО!", "👤 Найти по имени",
    }
    if text in menu_buttons:
        return

    # Детектируем данные в сообщении
    detected = detect_searchable_data(text)

    if detected.has_data:
        # Нашли данные для поиска
        # Длинные адреса не вмещаются в 64-байтный лимит Telegram callback_data.
        # Сохраняем их в FSM state и передаём в кнопки только индекс (__addr_0__, ...).
        if detected.addresses:
            await state.update_data(quick_search_addresses=detected.addresses)
        keyboard = build_quick_search_keyboard(detected, store_addresses=bool(detected.addresses))

        parts = []
        if detected.phones:
            parts.append(f"📞 Телефон: {len(detected.phones)}")
        if detected.emails:
            parts.append(f"📧 Email: {len(detected.emails)}")
        if detected.names:
            parts.append(f"👤 ФИО: {len(detected.names)}")
        if detected.addresses:
            parts.append(f"📍 Адрес: {len(detected.addresses)}")

        await message.answer(
            f"🔍 <b>Обнаружены данные для поиска</b>\n\n"
            f"{', '.join(parts)}\n\n"
            f"Выберите по чему выполнить поиск:",
            reply_markup=keyboard
        )
    else:
        # Не нашли данных - показываем подсказку
        keyboard = build_search_menu_keyboard()

        await message.answer(
            "🤔 <b>Не удалось распознать данные для поиска</b>\n\n"
            "Введите телефон, email, ФИО или адрес для поиска.\n\n"
            "📌 <b>Примеры:</b>\n"
            "  • <code>+79161234567</code>\n"
            "  • <code>ivan@mail.ru</code>\n"
            "  • <code>Иванов Иван Иванович</code>\n"
            "  • <code>Москва, ул. Ленина, д. 1</code>\n\n"
            "Или воспользуйтесь меню:",
            reply_markup=keyboard
        )


@router.callback_query(QuickSearchCallbackData.filter())
@is_not_blocked
@is_approved
async def quick_search_callback(callback: CallbackQuery, callback_data: QuickSearchCallbackData, state: FSMContext, **kwargs):
    """Обработчик быстрого поиска по нажатию кнопки."""
    if not callback.message or not callback.from_user:
        await callback.answer("❌ Ошибка")
        return

    user_telegram_id = callback.from_user.id
    search_type = callback_data.search_type
    value = callback_data.value

    # Адреса хранятся в FSM state под индексным ключом (__addr_N__) —
    # восстанавливаем полное значение до выполнения поиска.
    if search_type == "address" and value.startswith("__addr_") and value.endswith("__"):
        try:
            idx = int(value[len("__addr_"):-2])
            state_data = await state.get_data()
            addresses = state_data.get("quick_search_addresses", [])
            if idx < len(addresses):
                value = addresses[idx]
            else:
                await callback.answer("❌ Адрес не найден, попробуйте снова")
                return
        except (ValueError, IndexError):
            await callback.answer("❌ Ошибка при получении адреса")
            return

    await callback.answer(f"🔍 Ищу...")

    db_url = os.getenv("DB_URL")
    if not db_url:
        logger.error("DB_URL не установлена!")
        await callback.message.answer("❌ Ошибка конфигурации сервера.")
        return

    # Определяем стоимость
    cost_map = {
        "phone": REQUEST_COST_PHONE,
        "email": REQUEST_COST_EMAIL,
        "name": REQUEST_COST_NAME,
        "address": REQUEST_COST_ADDRESS,
    }
    request_cost = cost_map.get(search_type, REQUEST_COST_PHONE)

    db_manager: Optional[DatabaseManager] = None
    try:
        db_manager = DatabaseManager(db_url)
        await db_manager.connect()
        user_service = UserDataService(db_manager)

        # Проверяем баланс
        user_data = await user_service.get_user_data(user_telegram_id)
        if not user_data:
            await callback.message.answer("❌ Не удалось получить данные пользователя.")
            return

        if user_data['free_requests_count'] == 0 and user_data['balance'] < request_cost:
            await callback.message.answer(insufficient_funds_text)
            return

        # Выполняем поиск
        if callback.bot:
            await callback.bot.send_chat_action(callback.message.chat.id, "typing")

        async with PeopleSearchClient() as search_client:
            # Используем dynamic_search для всех типов поиска
            # dynamic_search всегда возвращает данные в формате entity
            if search_type == "phone":
                search_result = await search_client.dynamic_search(phone=value)
            elif search_type == "email":
                search_result = await search_client.dynamic_search(email=value)
            elif search_type == "name":
                search_result = await search_client.dynamic_search(name=value)
            elif search_type == "address":
                search_result = await search_client.dynamic_search(address=value)
            else:
                search_result = {"results": [], "total": 0}

            results = search_result.get("results", [])
            source = search_result.get("source", "unknown")
            logger.info(f"[SEARCH] dynamic_search returned {len(results)} results (source: {source})")

        if not results:
            type_names = {"phone": "телефону", "email": "email", "name": "имени", "address": "адресу"}
            type_name = type_names.get(search_type, "запросу")

            try_again_actions = {
                "phone": "try_again_phone",
                "email": "try_again_email",
                "name": "try_again_name",
                "address": "try_again_address",
            }

            try_again_kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="🔄 Попробовать еще",
                    callback_data=UserCallbackData(action=try_again_actions.get(search_type, "try_again_phone")).pack()
                )]
            ])

            await callback.message.answer(
                f"❌ <b>Ничего не найдено</b>\n\n"
                f"По {type_name} <code>{escape_html(value)}</code> информация не найдена.\n\n"
                f"💡 <b>Советы:</b>\n"
                f"  • Проверьте правильность данных\n"
                f"  • Попробуйте другой формат\n"
                f"  • Используйте другой тип поиска",
                reply_markup=try_again_kb
            )
            return

        # Списание стоимости
        if user_data['free_requests_count'] == 0:
            await user_service.update_user_balance(user_telegram_id, float(-request_cost))

        await callback.message.answer(
            f"✅ <b>Информация найдена!</b>\n\n"
            f"📊 Найдено совпадений: <b>{len(results)}</b>\n"
            f"💰 Стоимость запроса: <b>{request_cost:.2f} RUB</b>"
        )

        total_records = len(results)
        for i, entity in enumerate(results, 1):
            # dynamic_search возвращает entity напрямую (без _source wrapper)
            # entity_id используется вместо _id
            person_id = entity.get('entity_id', '—')
            total_sources = entity.get('total_sources', 1)
            is_dynamic = entity.get('is_dynamic_entity', False)

            response = format_brief_person_info(entity, i, total_sources, total_records)

            # Добавляем индикатор если это динамическая entity
            if is_dynamic:
                response += "\n\n⚡ <i>Данные из нескольких источников</i>"

            keyboard_buttons = [
                [InlineKeyboardButton(
                    text="📋 Показать подробности",
                    callback_data=UserCallbackData(action="details", person_id=person_id).pack()
                )]
            ]
            user_additional_data_kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)

            await callback.message.answer(response, reply_markup=user_additional_data_kb)

    except Exception as e:
        logger.error(f"Error in quick_search_callback for user {user_telegram_id}: {e}")
        await callback.message.answer("❌ Произошла ошибка при поиске. Попробуйте позже.")
    finally:
        if db_manager:
            await db_manager.disconnect()
