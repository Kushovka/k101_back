import os
import sys
import asyncio
import logging
import re
import importlib
from decimal import Decimal
from typing import Optional
from datetime import datetime
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from validator import PhoneValidator
from services.data_service import UserDataService
from texts.texts import helper_text, find_by_name_text, find_by_phone_text, find_by_email_text, find_by_address_text, insufficient_funds_text
from utils.input_validator import InputValidator
from utils.field_formatter import (
    format_fields_by_category,
    format_categorized_output,
    should_hide_field,
    get_field_display_name,
    FIELD_CATEGORIES,
)
from db.database_manager import DatabaseManager
from handlers.is_not_blocked import is_not_blocked
from handlers.is_approved import is_approved
from states.user_states import UserStates
from callbacks.user_callbacks import UserCallbackData
from services.search_client import PeopleSearchClient
from services.dossier_client import DossierClient
from services.deduplication_helper import deduplicate_search_results

logger = logging.getLogger(__name__)
router = Router()

REQUEST_COST_NAME = Decimal("15.0")
REQUEST_COST_DETAILS = Decimal("15.0")
REQUEST_COST_PHONE = Decimal("10.0")
REQUEST_COST_EMAIL = Decimal("10.0")
REQUEST_COST_SNILS = Decimal("10.0")
REQUEST_COST_IPN = Decimal("10.0")
REQUEST_COST_ADDRESS = Decimal("10.0")

# Ключевые слова, указывающие на адрес (используются в universal search)
_ADDRESS_KEYWORDS = ('ул.', 'ул ', 'улица', 'пр.', 'проспект', 'пер.', 'переулок',
                     'б-р', 'бульвар', 'ш.', 'шоссе', 'наб.', 'набережная',
                     'д.', 'дом ', 'кв.', 'кв ', 'корп.', 'корп ', 'стр.')

# Regex паттерны
SHA1_PATTERN: re.Pattern[str] = re.compile(r'^[a-f0-9]{40}$')
EMAIL_PATTERN: re.Pattern[str] = re.compile(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')

# Вспомогательные функции
def get_first_or_default(array_or_value, default='не указан'):
    """
    Получить первое значение из массива или вернуть значение как есть.
    Для обратной совместимости и работы с новой схемой массивов.
    """
    if isinstance(array_or_value, list):
        return array_or_value[0] if array_or_value else default
    return array_or_value if array_or_value else default

def escape_markdown_v2(text: str) -> str:
    """Экранирует спецсимволы для MarkdownV2"""
    return re.sub(r'([_*\[\]()~`>#+-=|{}.!])', r'\\\1', text)

def escape_html(text: str) -> str:
    """Экранирует HTML спецсимволы для безопасного вывода"""
    return (str(text)
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&#x27;'))

def calculate_age_from_birthday(birthday_str: str) -> Optional[int]:
    """
    Вычисляет возраст по дате рождения.
    Поддерживает форматы: DD.MM.YYYY, DD/MM/YYYY, YYYY-MM-DD, DD-MM-YYYY
    """
    if not birthday_str or not isinstance(birthday_str, str):
        return None

    birthday_str = str(birthday_str).strip()

    # Если дата содержит время, берем только дату
    if ' ' in birthday_str:
        birthday_str = birthday_str.split(' ')[0]

    # Список возможных форматов даты
    date_formats = [
        '%d.%m.%Y',   # 01.01.1990
        '%d/%m/%Y',   # 01/01/1990
        '%Y-%m-%d',   # 1990-01-01
        '%d-%m-%Y',   # 01-01-1990
        '%d.%m.%y',   # 01.01.90
        '%d/%m/%y',   # 01/01/90
    ]

    birth_date = None
    for date_format in date_formats:
        try:
            birth_date = datetime.strptime(birthday_str, date_format)
            break
        except ValueError:
            continue

    if not birth_date:
        return None

    today = datetime.today()
    age = today.year - birth_date.year

    # Корректируем возраст если день рождения еще не наступил в этом году
    if (today.month, today.day) < (birth_date.month, birth_date.day):
        age -= 1

    # Валидация возраста (должен быть от 0 до 120)
    if age < 0 or age > 120:
        return None

    return age

def get_age_display(core: dict) -> str:
    """
    Получает возраст для отображения.
    Сначала проверяет поле age, если его нет - рассчитывает из birthday.

    Args:
        core: словарь с данными (_source из OpenSearch)

    Returns:
        строка с возрастом или '—' если не удалось определить
    """
    # Проверяем прямое поле age
    age = core.get('age')
    if age is not None and age != '' and str(age).strip():
        try:
            return str(int(float(age)))
        except (ValueError, TypeError):
            pass

    # Проверяем additional_data для age
    additional_data = core.get('additional_data', {})
    if isinstance(additional_data, dict):
        age_from_additional = additional_data.get('age') or additional_data.get('возраст')
        if age_from_additional and str(age_from_additional).strip():
            try:
                return str(int(float(age_from_additional)))
            except (ValueError, TypeError):
                pass

    # Пытаемся рассчитать из birthday
    birthday = core.get('birthday')
    if birthday and str(birthday).strip() not in ['', 'None', 'nan', 'NaT']:
        calculated_age = calculate_age_from_birthday(str(birthday))
        if calculated_age is not None:
            return str(calculated_age)

    # Проверяем additional_data для birthday
    if isinstance(additional_data, dict):
        birthday_from_additional = (
            additional_data.get('birthday') or
            additional_data.get('дата_рождения') or
            additional_data.get('др')
        )
        if birthday_from_additional and str(birthday_from_additional).strip() not in ['', 'None', 'nan', 'NaT']:
            calculated_age = calculate_age_from_birthday(str(birthday_from_additional))
            if calculated_age is not None:
                return str(calculated_age)

    return '—'

def format_brief_person_info(core: dict, result_number: int, total_sources: int = 1, total_records: int = 1) -> str:
    """
    Форматирует краткую информацию о человеке для первичного ответа.
    Показывает только основные поля: ФИО, дата рождения, телефон, email.

    Args:
        core: словарь с данными (_source из OpenSearch)
        result_number: номер результата в списке
        total_sources: количество источников (для entities)
        total_records: общее количество записей

    Returns:
        отформатированная строка с информацией
    """
    # ФИО
    first_name = core.get('first_name', 'Не указано')
    last_name = core.get('last_name', '')
    middle_name = core.get('middle_name', '')
    full_name_parts = [p for p in [last_name, first_name, middle_name] if p]
    full_name = ' '.join(full_name_parts) if full_name_parts else first_name

    # Телефон и Email (поддержка entities и parsed_files)
    phone = get_first_or_default(core.get('phones') or core.get('phone'))
    email = get_first_or_default(core.get('emails') or core.get('email'))

    # Базовая информация
    response = (
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔍 <b>Результат #{result_number}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>ФИО:</b> {full_name}\n"
    )

    # Дата рождения
    birthday_data = core.get("birthday") or core.get("birthdays")
    if birthday_data:
        if isinstance(birthday_data, list) and birthday_data:
            birthday_str = str(birthday_data[0])
        else:
            birthday_str = str(birthday_data)

        # Убираем время из даты
        if ' ' in birthday_str:
            birthday_str = birthday_str.split(' ')[0]

        response += f"🎂 <b>Дата рождения:</b> {escape_html(birthday_str)}\n"
    else:
        response += f"🎂 <b>Дата рождения:</b> —\n"

    # Телефон
    response += f"📞 <b>Телефон:</b> <code>{phone}</code>\n"

    # Email
    response += f"📧 <b>Email:</b> <code>{email}</code>\n"

    # Подпись о количестве записей и источников
    response += f"\n📊 Найдено <b>{total_records}</b> запис(ей) из <b>{total_sources}</b> источник(ов)"

    return response

async def format_additional_data(source_data: dict) -> list:
    """
    Форматирует дополнительные данные для вывода в сообщении.
    Возвращает список строк, разбитых по частям, если данных много.
    Принимает весь _source объект и извлекает все дополнительные поля.

    Использует утилиты из field_formatter для:
    - Группировки полей по категориям (контакты, документы, работа и т.д.)
    - Перевода названий полей на русский
    - Фильтрации технических/мусорных полей
    """
    if not source_data:
        return []

    # Список базовых полей, которые уже показаны в основном сообщении
    excluded_fields = {
        'raw_file', 'raw_data', '_metadata', 'source_file', 'parsed_at', 'raw_file_id',
        'first_name', 'last_name', 'middle_name', 'phone', 'email', 'age', 'gender',
        'birthday', 'snils', 'ipn', 'address', 'city',
        'phones', 'emails', 'birthdays', 'addresses', 'cities',
        'serial', 'number', 'passport_serial', 'passport_number',
        'total_sources', 'first_seen', 'last_updated', 'person_id',
        'entity_id', 'entity_type', 'source_files',
        'is_dynamic_entity', 'additional_data'
    }

    # Получаем маппинг file_id -> file_name
    file_metadata = {}
    additional_data_raw = source_data.get('additional_data', {})

    if additional_data_raw and isinstance(additional_data_raw, dict):
        # Собираем все file_id из источников
        all_file_ids = set()
        for field_data in additional_data_raw.values():
            if isinstance(field_data, dict) and 'sources' in field_data:
                all_file_ids.update(field_data['sources'])

        # Получаем метаданные файлов из БД
        if all_file_ids:
            try:
                from db_client import PostgresClient

                db_url = os.getenv("DB_URL")
                if db_url:
                    postgres_client = PostgresClient(db_url)
                    await postgres_client.connect()
                    files_data = await postgres_client.get_files_by_ids(list(all_file_ids))
                    file_metadata = {
                        str(f["id"]): f.get("file_description") or f.get("file_name", "Неизвестно")
                        for f in files_data
                    }
                    await postgres_client.close()
            except Exception as e:
                logger.error(f"Failed to fetch file metadata for additional_data: {e}", exc_info=True)

    # Собираем уникальные значения полей и их источники
    # {field_key: {value: set(source_names)}}
    unique_fields = {}

    if additional_data_raw and isinstance(additional_data_raw, dict):
        for key, value_data in additional_data_raw.items():
            # Пропускаем уже показанные поля
            if key.lower() in excluded_fields:
                continue

            # Пропускаем скрытые поля через утилиту
            if should_hide_field(key, value_data):
                continue

            if isinstance(value_data, dict) and 'value' in value_data:
                # Новый формат: {"value": ..., "sources": [...]}
                value = value_data['value']
                if should_hide_field(key, value):
                    continue

                value_str = str(value).strip()
                if not value_str:
                    continue

                sources = value_data.get('sources', [])

                if key not in unique_fields:
                    unique_fields[key] = {}

                if value_str not in unique_fields[key]:
                    unique_fields[key][value_str] = set()

                # Добавляем имена источников
                for source_id in sources:
                    source_name = file_metadata.get(str(source_id), "")
                    if source_name:
                        unique_fields[key][value_str].add(source_name)
            else:
                # Старый формат: просто значение
                value_str = str(value_data).strip() if value_data else ""
                if not value_str or should_hide_field(key, value_str):
                    continue

                if key not in unique_fields:
                    unique_fields[key] = {}

                if value_str not in unique_fields[key]:
                    unique_fields[key][value_str] = set()

        # Добавляем поля из корня _source (старый формат)
        for k, v in source_data.items():
            if k.lower() in excluded_fields:
                continue
            if should_hide_field(k, v):
                continue

            value_str = str(v).strip() if v else ""
            if not value_str:
                continue

            if k not in unique_fields:
                unique_fields[k] = {}

            if value_str not in unique_fields[k]:
                unique_fields[k][value_str] = set()

    if not unique_fields:
        return []

    # Преобразуем в формат для format_fields_by_category
    # Объединяем значения одного поля через разделитель, если их несколько
    merged_fields = {}
    all_sources = set()

    for field_key, values_dict in unique_fields.items():
        # Собираем все уникальные значения поля
        unique_values = list(values_dict.keys())

        # Собираем все источники для этого поля
        for sources_set in values_dict.values():
            all_sources.update(sources_set)

        if len(unique_values) == 1:
            merged_fields[field_key] = unique_values[0]
        else:
            # Несколько уникальных значений - показываем через разделитель
            # Ограничиваем до 3 значений
            if len(unique_values) > 3:
                display_values = unique_values[:3] + [f"...и еще {len(unique_values) - 3}"]
            else:
                display_values = unique_values
            merged_fields[field_key] = " | ".join(display_values)

    # Создаем единственную группу с объединенными данными
    unique_data_groups = {
        "merged": {
            "fields": merged_fields,
            "sources": list(all_sources)
        }
    }

    MAX_CHUNK_SIZE = 2000
    messages = []
    current_message = "📋 <b>Дополнительные данные:</b>\n"

    # Формируем сообщения для каждой группы
    for group_info in unique_data_groups.values():
        sources = group_info["sources"]
        fields = group_info["fields"]

        if not fields:
            continue

        # Группируем поля по категориям
        categorized = format_fields_by_category(fields)

        if not categorized:
            continue

        # Формируем заголовок источников
        sources_header = ""
        if sources:
            unique_sources = list(set(sources))
            if len(unique_sources) == 1:
                sources_header = f"\n📁 <i>Источник: {escape_html(unique_sources[0])}</i>\n"
            else:
                source_counts = {}
                for src in sources:
                    source_counts[src] = source_counts.get(src, 0) + 1
                source_parts = []
                for src, count in source_counts.items():
                    if count > 1:
                        source_parts.append(f"{escape_html(src)} ({count})")
                    else:
                        source_parts.append(escape_html(src))
                sources_header = f"\n📁 <i>Источники: {', '.join(source_parts)}</i>\n"

        # Формируем блок данных по категориям
        data_block = ""

        # Сортируем категории по order
        sorted_categories = sorted(
            categorized.items(),
            key=lambda x: x[1].get('order', 99)
        )

        for category_key, category_data in sorted_categories:
            if not category_data['fields']:
                continue

            emoji = category_data['emoji']
            title = category_data['title']

            data_block += f"\n{emoji} <b>{title}:</b>\n"

            for field_name, field_value in category_data['fields']:
                # Обрезаем слишком длинные значения
                if len(field_value) > 200:
                    field_value = field_value[:197] + "..."

                safe_value = (field_value
                             .replace('&', '&amp;')
                             .replace('<', '&lt;')
                             .replace('>', '&gt;'))
                data_block += f"  • <b>{field_name}:</b> {safe_value}\n"

        data_block += sources_header

        # Проверяем размер сообщения
        if len(current_message) + len(data_block) > MAX_CHUNK_SIZE:
            if current_message.strip() != "📋 <b>Дополнительные данные:</b>":
                messages.append(current_message.rstrip())
                current_message = "📋 <b>Дополнительные данные (продолжение):</b>\n"

            # Если блок слишком большой - разбиваем
            if len(data_block) > MAX_CHUNK_SIZE - 100:
                # Добавляем по категориям
                for category_key, category_data in sorted_categories:
                    if not category_data['fields']:
                        continue

                    cat_block = f"\n{category_data['emoji']} <b>{category_data['title']}:</b>\n"
                    for field_name, field_value in category_data['fields']:
                        if len(field_value) > 200:
                            field_value = field_value[:197] + "..."
                        safe_value = (field_value
                                     .replace('&', '&amp;')
                                     .replace('<', '&lt;')
                                     .replace('>', '&gt;'))
                        field_line = f"  • <b>{field_name}:</b> {safe_value}\n"

                        if len(current_message) + len(cat_block) + len(field_line) > MAX_CHUNK_SIZE:
                            if cat_block:
                                current_message += cat_block
                                cat_block = ""
                            messages.append(current_message.rstrip())
                            current_message = "📋 <b>Продолжение:</b>\n"

                        if cat_block:
                            current_message += cat_block
                            cat_block = ""
                        current_message += field_line

                if sources_header:
                    current_message += sources_header
                continue

        current_message += data_block

    # Добавляем последнее сообщение
    if current_message.strip() not in ["📋 <b>Дополнительные данные:</b>",
                                        "📋 <b>Дополнительные данные (продолжение):</b>",
                                        "📋 <b>Продолжение:</b>"]:
        messages.append(current_message.rstrip())

    return messages

@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(helper_text)

@router.message(Command("find_by_phone"))
@router.message(F.text.in_(["Найти по телефону!", "📞 Найти по телефону"]))
@is_not_blocked
@is_approved
async def find_command_by_phone(message: Message, state: FSMContext, **kwargs):
    await message.answer(find_by_phone_text)
    await state.set_state(UserStates.waiting_for_phone)

@router.message(Command("find_by_name"))
@router.message(F.text.in_(["Найти по имени!", "👤 Найти по имени"]))
@is_not_blocked
@is_approved
async def find_by_name_command(message: Message, state: FSMContext, **kwargs):
    await message.answer(find_by_name_text)
    await state.set_state(UserStates.waiting_for_name)

@router.message(UserStates.waiting_for_name)
async def handle_name_message(message: Message, state: FSMContext):
    user_telegram_id = message.from_user.id if message.from_user else None

    if not message.text or user_telegram_id is None:
        await message.answer("❌ Не удалось определить ваш ID или текст запроса.")
        await state.clear()
        return

    # Сначала валидация входных данных (дешевая операция)
    full_name = message.text.strip()

    # Валидация имени на безопасность
    is_valid, error_msg = InputValidator.validate_name(full_name)
    if not is_valid:
        await message.answer(f"❌ {error_msg}")
        return

    name_parts = full_name.split()
    if len(name_parts) < 2:
        await message.answer(
            "❌ <b>Неверный формат</b>\n\n"
            "Введите хотя бы имя и фамилию.\n\n"
            "📌 <b>Пример:</b> <code>Андрей Павлов</code>"
        )
        return
    query = " ".join(name_parts[:3])

    # Теперь проверяем БД и баланс
    db_url = os.getenv("DB_URL")
    if not db_url:
        logger.error("DB_URL не установлена!")
        await message.answer("❌ Ошибка конфигурации сервера.")
        await state.clear()
        return

    db_manager: Optional[DatabaseManager] = None
    try:
        db_manager = DatabaseManager(db_url)
        await db_manager.connect()
        user_service = UserDataService(db_manager)

        user_data = await user_service.get_user_data(user_telegram_id)
        if not user_data:
            await message.answer("❌ Не удалось получить данные пользователя.")
            await state.clear()
            return

        if user_data['free_requests_count'] == 0 and user_data['balance'] < REQUEST_COST_NAME:
            await message.answer(insufficient_funds_text)
            await state.clear()
            return

        # Показываем typing индикатор
        if message.bot:
            await message.bot.send_chat_action(message.chat.id, "typing")

        async with PeopleSearchClient() as search_client:
            search_result = await search_client.dynamic_search(name=query)
            results = search_result.get("results", [])

        if not results:
            # Создаем кнопку "Попробовать еще"
            try_again_kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="🔄 Попробовать еще",
                    callback_data=UserCallbackData(action="try_again_name").pack()
                )]
            ])

            await message.answer(
                "❌ <b>Ничего не найдено</b>\n\n"
                "По вашему запросу информация не найдена.\n\n"
                "💡 <b>Советы:</b>\n"
                "  • Проверьте правильность написания\n"
                "  • Попробуйте изменить порядок слов\n"
                "  • Используйте поиск по телефону",
                reply_markup=try_again_kb
            )
            await state.clear()
            return

        # Списание стоимости запроса
        if user_data['free_requests_count'] == 0:
            await user_service.update_user_balance(user_telegram_id, float(-REQUEST_COST_NAME))

        await message.answer(
            f"✅ <b>Информация найдена!</b>\n\n"
            f"📊 Найдено совпадений: <b>{len(results)}</b>\n"
            f"💰 Стоимость запроса: <b>{REQUEST_COST_NAME:.2f} RUB</b>"
        )

        # Отправляем результаты
        total_records = len(results)
        for i, entity in enumerate(results, 1):
            # dynamic_search возвращает entity напрямую (без _source wrapper)
            person_id = entity.get('entity_id', '—')
            total_sources = entity.get('total_sources', 1)

            # Используем универсальную функцию форматирования
            response = format_brief_person_info(entity, i, total_sources, total_records)

            # Единственная кнопка "Показать подробности"
            keyboard_buttons = [
                [InlineKeyboardButton(
                    text="📋 Показать подробности",
                    callback_data=UserCallbackData(action="details", person_id=person_id).pack()
                )]
            ]

            user_additional_data_kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)

            # Отправляем основное сообщение
            await message.answer(response, reply_markup=user_additional_data_kb)

    except Exception as e:
        logger.error(f"Error in handle_name_message for user {user_telegram_id}: {e}")
        await message.answer("❌ Произошла ошибка. Пожалуйста, попробуйте еще раз.")
    finally:
        await state.clear()

@router.message(UserStates.waiting_for_phone)
async def handle_phone_message(message: Message, state: FSMContext):
    user_telegram_id = message.from_user.id if message.from_user else None
    if not message.text or not user_telegram_id:
        await message.answer("❌ Не удалось определить ваш ID или текст запроса.")
        await state.clear()
        return

    db_url = os.getenv("DB_URL")

    if not db_url:
        logger.error("DB_URL не установлена!")
        await message.answer("❌ Ошибка конфигурации сервера. Невозможно подключиться к базе данных.")
        await state.clear()
        return

    # Сначала валидация входных данных (дешевая операция)
    phone = message.text.strip()

    # Базовая валидация на безопасность
    is_valid, error_msg = InputValidator.validate_phone_input(phone)
    if not is_valid:
        await message.answer(f"❌ {error_msg}")
        return

    # Форматная валидация телефона
    if not PhoneValidator.is_valid_phone(phone):
        await message.answer(
            "❌ <b>Неверный формат номера</b>\n\n"
            "Пожалуйста, проверьте номер телефона.\n\n"
            "📌 <b>Примеры:</b>\n"
            "  • <code>+79161234567</code>\n"
            "  • <code>89161234567</code>\n"
            "  • <code>9161234567</code>"
        )
        return

    db_manager: Optional[DatabaseManager] = None
    try:
        db_manager = DatabaseManager(db_url)
        await db_manager.connect()
        user_service = UserDataService(db_manager)

        # Проверяем баланс ПЕРЕД поиском
        user_data = await user_service.get_user_data(user_telegram_id)
        if not user_data:
            await message.answer("❌ Не удалось получить данные пользователя.")
            await state.clear()
            return

        if user_data['free_requests_count'] == 0 and user_data['balance'] < REQUEST_COST_PHONE:
            await message.answer(insufficient_funds_text)
            await state.clear()
            return

        if message.bot:
            await message.bot.send_chat_action(message.chat.id, "typing")

        async with PeopleSearchClient() as search_client:
            search_result = await search_client.dynamic_search(phone=phone)
            results = search_result.get("results", [])

        if not results:
            # Создаем кнопку "Попробовать еще"
            try_again_kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="🔄 Попробовать еще",
                    callback_data=UserCallbackData(action="try_again_phone").pack()
                )]
            ])

            await message.answer(
                "❌ <b>Ничего не найдено</b>\n\n"
                "По данному номеру телефона информация не найдена.\n\n"
                "💡 <b>Советы:</b>\n"
                "  • Проверьте правильность номера\n"
                "  • Попробуйте другой формат\n"
                "  • Используйте поиск по имени",
                reply_markup=try_again_kb
            )
            await state.clear()
            return

        # Списание стоимости запроса после успешного поиска
        if user_data['free_requests_count'] == 0:
            await user_service.update_user_balance(user_telegram_id, float(-REQUEST_COST_PHONE))

        await message.answer(
            f"✅ <b>Информация найдена!</b>\n\n"
            f"📊 Найдено совпадений: <b>{len(results)}</b>\n"
            f"💰 Стоимость запроса: <b>{REQUEST_COST_PHONE:.2f} RUB</b>"
        )

        total_records = len(results)
        for i, entity in enumerate(results, 1):
            # dynamic_search возвращает entity напрямую (без _source wrapper)
            person_id = entity.get('entity_id', '—')
            total_sources = entity.get('total_sources', 1)

            # Используем универсальную функцию форматирования
            response = format_brief_person_info(entity, i, total_sources, total_records)

            # Единственная кнопка "Показать подробности"
            keyboard_buttons = [
                [InlineKeyboardButton(
                    text="📋 Показать подробности",
                    callback_data=UserCallbackData(action="details", person_id=person_id).pack()
                )]
            ]

            user_additional_data_kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)

            # Отправляем основное сообщение
            await message.answer(response, reply_markup=user_additional_data_kb)

    except Exception as e:
        logger.error(f"Error handling phone message for user {user_telegram_id}: {e}")
        await message.answer("❌ Произошла ошибка при поиске. Попробуйте позже.")
    finally:
        await state.clear()


@router.message(UserStates.waiting_for_email)
async def handle_email_message(message: Message, state: FSMContext):
    """Обработка поиска по email"""
    user_telegram_id = message.from_user.id if message.from_user else None
    if not message.text or not user_telegram_id:
        await message.answer("❌ Не удалось определить ваш ID или текст запроса.")
        await state.clear()
        return

    # Сначала валидация входных данных (дешевая операция)
    email = message.text.strip()

    is_valid, error_msg = InputValidator.validate_text_message(email)
    if not is_valid:
        await message.answer(f"❌ {error_msg}")
        return

    # Улучшенная валидация email с regex
    if not EMAIL_PATTERN.match(email):
        await message.answer(
            "❌ <b>Неверный формат email</b>\n\n"
            "Пожалуйста, проверьте адрес электронной почты.\n\n"
            "📌 <b>Примеры:</b>\n"
            "  • <code>ivan@mail.ru</code>\n"
            "  • <code>user@example.com</code>"
        )
        return

    # Теперь проверяем БД и баланс
    db_url = os.getenv("DB_URL")
    if not db_url:
        logger.error("DB_URL не установлена!")
        await message.answer("❌ Ошибка конфигурации сервера.")
        await state.clear()
        return

    db_manager: Optional[DatabaseManager] = None
    try:
        db_manager = DatabaseManager(db_url)
        await db_manager.connect()
        user_service = UserDataService(db_manager)

        # Проверяем баланс
        user_data = await user_service.get_user_data(user_telegram_id)
        if not user_data:
            await message.answer("❌ Не удалось получить данные пользователя.")
            await state.clear()
            return

        if user_data['free_requests_count'] == 0 and user_data['balance'] < REQUEST_COST_EMAIL:
            await message.answer(insufficient_funds_text)
            await state.clear()
            return

        if message.bot:
            await message.bot.send_chat_action(message.chat.id, "typing")

        async with PeopleSearchClient() as search_client:
            search_result = await search_client.dynamic_search(email=email)
            results = search_result.get("results", [])

        if not results:
            # Создаем кнопку "Попробовать еще"
            try_again_kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="🔄 Попробовать еще",
                    callback_data=UserCallbackData(action="try_again_email").pack()
                )]
            ])

            await message.answer(
                "❌ <b>Ничего не найдено</b>\n\n"
                "По данному email адресу информация не найдена.\n\n"
                "💡 <b>Советы:</b>\n"
                "  • Проверьте правильность email\n"
                "  • Попробуйте другой email\n"
                "  • Используйте поиск по телефону или имени",
                reply_markup=try_again_kb
            )
            await state.clear()
            return

        # Списание стоимости запроса
        if user_data['free_requests_count'] == 0:
            await user_service.update_user_balance(user_telegram_id, float(-REQUEST_COST_EMAIL))

        await message.answer(
            f"✅ <b>Информация найдена!</b>\n\n"
            f"📊 Найдено совпадений: <b>{len(results)}</b>\n"
            f"💰 Стоимость запроса: <b>{REQUEST_COST_EMAIL:.2f} RUB</b>"
        )

        # Отправляем результаты
        total_records = len(results)
        for i, entity in enumerate(results, 1):
            # dynamic_search возвращает entity напрямую (без _source wrapper)
            person_id = entity.get('entity_id', '—')
            total_sources = entity.get('total_sources', 1)

            # Используем универсальную функцию форматирования
            response = format_brief_person_info(entity, i, total_sources, total_records)

            # Единственная кнопка "Показать подробности"
            keyboard_buttons = [
                [InlineKeyboardButton(
                    text="📋 Показать подробности",
                    callback_data=UserCallbackData(action="details", person_id=person_id).pack()
                )]
            ]

            user_additional_data_kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)

            # Отправляем основное сообщение
            await message.answer(response, reply_markup=user_additional_data_kb)

    except Exception as e:
        logger.error(f"Error handling email message for user {user_telegram_id}: {e}")
        await message.answer("❌ Произошла ошибка при поиске. Попробуйте позже.")
    finally:
        await state.clear()


@router.message(UserStates.waiting_for_universal_search)
async def handle_universal_search(message: Message, state: FSMContext):
    """Универсальный поиск с автоопределением типа данных"""
    user_telegram_id = message.from_user.id if message.from_user else None
    if not message.text or not user_telegram_id:
        await message.answer("❌ Не удалось определить ваш ID или текст запроса.")
        await state.clear()
        return

    user_input = message.text.strip()

    # Автоматическое определение типа данных
    search_type = None  # 'email', 'phone', 'snils', 'ipn', или 'name'
    query = None
    request_cost = None

    # 1. Проверяем, является ли ввод email
    if '@' in user_input and EMAIL_PATTERN.match(user_input):
        search_type = 'email'
        query = user_input
        request_cost = REQUEST_COST_EMAIL

        # Базовая валидация email
        is_valid, error_msg = InputValidator.validate_text_message(user_input)
        if not is_valid:
            await message.answer(f"❌ {error_msg}")
            return

    # 2. Проверяем, является ли ввод телефоном
    elif PhoneValidator.is_valid_phone(user_input):
        search_type = 'phone'
        query = user_input
        request_cost = REQUEST_COST_PHONE

        # Базовая валидация телефона
        is_valid, error_msg = InputValidator.validate_phone_input(user_input)
        if not is_valid:
            await message.answer(f"❌ {error_msg}")
            return

    # 3. Проверяем СНИЛС (11 цифр, возможно с разделителями)
    elif re.match(r'^\s*\d{3}[\s\-]?\d{3}[\s\-]?\d{3}[\s\-]?\d{2}\s*$', user_input):
        is_valid, error_msg = InputValidator.validate_snils_input(user_input)
        if not is_valid:
            await message.answer(f"❌ {error_msg}")
            return
        search_type = 'snils'
        query = re.sub(r'\D', '', user_input)
        request_cost = REQUEST_COST_SNILS

    # 4. Проверяем ИНН (10 или 12 цифр)
    elif re.match(r'^\s*(\d{10}|\d{12})\s*$', user_input):
        is_valid, error_msg = InputValidator.validate_ipn_input(user_input)
        if not is_valid:
            await message.answer(f"❌ {error_msg}")
            return
        search_type = 'ipn'
        query = re.sub(r'\D', '', user_input)
        request_cost = REQUEST_COST_IPN

    # 5. Проверяем, является ли ввод адресом (содержит характерные маркеры)
    elif any(kw in user_input.lower() for kw in _ADDRESS_KEYWORDS):
        search_type = 'address'
        query = user_input
        request_cost = REQUEST_COST_ADDRESS

        if len(user_input.strip()) < 5:
            await message.answer("❌ Адрес слишком короткий для поиска.")
            return

    # 6. Иначе считаем, что это имя
    else:
        search_type = 'name'
        request_cost = REQUEST_COST_NAME

        # Валидация имени
        is_valid, error_msg = InputValidator.validate_name(user_input)
        if not is_valid:
            await message.answer(f"❌ {error_msg}")
            return

        name_parts = user_input.split()
        if len(name_parts) < 2:
            await message.answer(
                "❌ <b>Неверный формат</b>\n\n"
                "Для поиска по имени введите хотя бы имя и фамилию.\n\n"
                "📌 <b>Пример:</b> <code>Андрей Павлов</code>\n\n"
                "💡 <b>Или попробуйте:</b>\n"
                "  • Ввести телефон (например: +79161234567)\n"
                "  • Ввести email (например: user@mail.ru)"
            )
            return
        query = " ".join(name_parts[:3])

    # Теперь проверяем БД и баланс
    db_url = os.getenv("DB_URL")
    if not db_url:
        logger.error("DB_URL не установлена!")
        await message.answer("❌ Ошибка конфигурации сервера.")
        await state.clear()
        return

    db_manager: Optional[DatabaseManager] = None
    try:
        db_manager = DatabaseManager(db_url)
        await db_manager.connect()
        user_service = UserDataService(db_manager)

        user_data = await user_service.get_user_data(user_telegram_id)
        if not user_data:
            await message.answer("❌ Не удалось получить данные пользователя.")
            await state.clear()
            return

        if user_data['free_requests_count'] == 0 and user_data['balance'] < request_cost:
            await message.answer(insufficient_funds_text)
            await state.clear()
            return

        # Показываем typing индикатор
        if message.bot:
            await message.bot.send_chat_action(message.chat.id, "typing")

        # 🔥 НОВОЕ: Используем DYNAMIC SEARCH - всегда возвращает данные в формате entity
        async with PeopleSearchClient() as search_client:
            # Определяем параметры для dynamic_search
            phone_param = query if search_type == 'phone' else None
            email_param = query if search_type == 'email' else None
            name_param = query if search_type == 'name' else None
            snils_param = query if search_type == 'snils' else None
            ipn_param = query if search_type == 'ipn' else None
            address_param = query if search_type == 'address' else None

            # 🚀 dynamic_search автоматически:
            # 1. Ищет в entities (реальные сущности)
            # 2. Если не найдено → ищет в parsed_files
            # 3. Группирует по идентификаторам (phone, email, snils, ipn)
            # 4. Создает "динамические entities" на лету
            # 5. Возвращает ВСЕГДА в формате entity
            dynamic_result = await search_client.dynamic_search(
                phone=phone_param,
                email=email_param,
                name=name_param,
                snils=snils_param,
                ipn=ipn_param,
                address=address_param,
                max_results=100,  # Максимум записей из parsed_files для группировки
                page_size=20  # Размер страницы
            )

            # Извлекаем результаты (уже в формате entity)
            results = dynamic_result.get("results", [])
            source = dynamic_result.get("source", "unknown")

            logger.info(f"[DYNAMIC_SEARCH] Found {len(results)} entities (source: {source})")

            # Определяем тип поиска для отображения
            if search_type == 'email':
                search_type_display = "email"
            elif search_type == 'phone':
                search_type_display = "телефону"
            elif search_type == 'snils':
                search_type_display = "СНИЛС"
            elif search_type == 'ipn':
                search_type_display = "ИНН"
            elif search_type == 'address':
                search_type_display = "адресу"
            else:  # name
                search_type_display = "имени"

        if not results:
            # Создаем кнопку "Попробовать еще"
            try_again_kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="🔄 Попробовать еще",
                    callback_data=UserCallbackData(action="try_again_universal").pack()
                )]
            ])

            await message.answer(
                f"❌ <b>Ничего не найдено</b>\n\n"
                f"По вашему запросу (поиск по {search_type_display}) информация не найдена.\n\n"
                f"💡 <b>Советы:</b>\n"
                f"  • Проверьте правильность ввода\n"
                f"  • Попробуйте другой формат\n"
                f"  • Попробуйте другой тип поиска",
                reply_markup=try_again_kb
            )
            await state.clear()
            return

        # Списание стоимости запроса
        if user_data['free_requests_count'] == 0:
            await user_service.update_user_balance(user_telegram_id, float(-request_cost))

        search_emoji = "📧" if search_type == 'email' else "📞" if search_type == 'phone' else "🆔" if search_type in ('snils', 'ipn') else "👤"
        await message.answer(
            f"✅ <b>Информация найдена!</b>\n\n"
            f"{search_emoji} <b>Тип поиска:</b> По {search_type_display}\n"
            f"📊 <b>Найдено совпадений:</b> {len(results)}\n"
            f"💰 <b>Стоимость запроса:</b> {request_cost:.2f} RUB"
        )

        # Сортируем результаты: сначала те, у которых есть ФИО
        def has_name(result):
            if '_source' in result:
                source = result.get('_source', {})
            else:
                source = result
            return bool(source.get('first_name') or source.get('last_name'))

        results_sorted = sorted(results, key=has_name, reverse=True)

        # Отправляем результаты
        for i, human in enumerate(results_sorted, 1):
            try:
                # 🔥 ВАЖНО: dynamic_search возвращает entity dict напрямую, а НЕ OpenSearch hit!
                # Проверяем структуру данных
                if '_source' in human:
                    # Это OpenSearch hit (старый формат)
                    core = human.get('_source', {})
                    person_id = human.get('_id', '—')
                else:
                    # Это entity dict напрямую (новый формат от dynamic_search)
                    core = human
                    person_id = core.get('entity_id', '—')

                first_name = core.get('first_name', 'Не указано')
                last_name = core.get('last_name', '')
                middle_name = core.get('middle_name', '')

                # Support both entities (phones/emails arrays) and parsed_files (phone/email strings)
                phones_data = core.get('phones') or core.get('phone')
                emails_data = core.get('emails') or core.get('email')

                # Преобразуем в списки если это не массивы
                phones = phones_data if isinstance(phones_data, list) else ([phones_data] if phones_data else [])
                emails = emails_data if isinstance(emails_data, list) else ([emails_data] if emails_data else [])

                age = get_age_display(core)
                # Безопасное извлечение birthday
                birthday = core.get('birthday')
                if not birthday:
                    birthdays = core.get('birthdays')
                    if isinstance(birthdays, list) and birthdays:
                        birthday = birthdays[0]
                    elif birthdays and not isinstance(birthdays, list):
                        birthday = birthdays

                # Phase 2 Mini-ELT: Show source tracking info
                total_sources = core.get('total_sources', 1)
                source_files = core.get('source_files', [])

                # Формируем полное ФИО без пустых пробелов
                full_name_parts = [p for p in [last_name, first_name, middle_name] if p]
                full_name = ' '.join(full_name_parts) if full_name_parts else first_name

                # Build response with ALL data from entity
                response = (
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"🔍 <b>Результат #{i}</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n\n"
                    f"👤 <b>ФИО:</b> {full_name}\n"
                )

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

                # Добавляем дату рождения если есть
                if birthday and birthday != '—':
                    birthday_str = str(birthday)
                    # Убираем время из даты если есть
                    if ' ' in birthday_str:
                        birthday_str = birthday_str.split(' ')[0]
                    response += f"🎂 <b>Дата рождения:</b> {escape_html(birthday_str)}\n"

                # Добавляем возраст только если он определен И нет birthday
                elif age and age != '—':
                    response += f"🎂 <b>Возраст:</b> {age}\n"

                # Адрес
                address_data = core.get("address") or core.get("addresses")
                if address_data:
                    if isinstance(address_data, list) and address_data:
                        address_str = str(address_data[0])
                    else:
                        address_str = str(address_data)

                    # Ограничиваем длину адреса
                    if len(address_str) > 80:
                        address_str = address_str[:77] + "..."

                    response += f"📍 <b>Адрес:</b> {escape_html(address_str)}\n"

                # Город
                city_data = core.get("city") or core.get("cities")
                if city_data:
                    if isinstance(city_data, list) and city_data:
                        city_str = str(city_data[0])
                    else:
                        city_str = str(city_data)

                    response += f"🏙 <b>Город:</b> {escape_html(city_str)}\n"

                # СНИЛС
                snils_data = core.get("snils")
                if snils_data:
                    if isinstance(snils_data, list) and snils_data:
                        snils_str = str(snils_data[0])
                    else:
                        snils_str = str(snils_data)

                    response += f"🆔 <b>СНИЛС:</b> <code>{escape_html(snils_str)}</code>\n"

                # ИНН
                ipn_data = core.get("ipn")
                if ipn_data:
                    if isinstance(ipn_data, list) and ipn_data:
                        ipn_str = str(ipn_data[0])
                    else:
                        ipn_str = str(ipn_data)

                    # Убираем .0 из конца если есть
                    if ipn_str.endswith('.0'):
                        ipn_str = ipn_str[:-2]

                    response += f"🔢 <b>ИНН:</b> <code>{escape_html(ipn_str)}</code>\n"

                # 🔥 НОВОЕ: Дополнительные данные по источникам
                if source_files and len(source_files) > 0:
                    response += f"\n📂 <b>Дополнительные данные по источникам:</b>\n\n"

                    # Получаем file_description для всех источников
                    file_ids = [s.get("raw_file_id") for s in source_files if s.get("raw_file_id")]
                    file_metadata = {}

                    if file_ids:
                        try:
                            # Импортируем db_client из корня telegram_bot
                            from db_client import PostgresClient

                            db_url_pg = os.getenv("DB_URL")
                            if db_url_pg:
                                postgres_client = PostgresClient(db_url_pg)
                                await postgres_client.connect()
                                files_data = await postgres_client.get_files_by_ids(file_ids)
                                file_metadata = {str(f["id"]): f for f in files_data}
                                await postgres_client.close()
                        except Exception as e:
                            logger.error(f"Failed to fetch file metadata in search: {e}")

                    # Получаем additional_data из source_files (если есть)
                    # Группируем по файлам
                    for source_file in source_files[:3]:  # Максимум 3 источника
                        raw_file_id = source_file.get("raw_file_id", "")
                        additional_data = source_file.get("additional_data", {})

                        # Пропускаем если нет доп. данных
                        if not additional_data or len(additional_data) == 0:
                            continue

                        # Получаем display_name (file_description или file_name)
                        file_info = file_metadata.get(raw_file_id, {})
                        file_description = file_info.get("file_description")
                        file_name = source_file.get("file_name", "Неизвестно")
                        display_name = file_description if file_description else file_name

                        response += f"📁 <b>{escape_html(display_name)}</b>\n"

                        # Показываем additional_data (максимум 5 полей)
                        shown_count = 0
                        for key, value in additional_data.items():
                            if shown_count >= 5:
                                break
                            if value and str(value).strip() and str(value) != '—':
                                # Ограничиваем длину значения
                                value_str = str(value)
                                if len(value_str) > 50:
                                    value_str = value_str[:47] + "..."

                                response += f"   {escape_html(key)}: {escape_html(value_str)}\n"
                                shown_count += 1

                        if len(additional_data) > 5:
                            response += f"   <i>...и еще {len(additional_data) - 5} полей</i>\n"

                        response += "\n"

                    if len(source_files) > 3:
                        response += f"<i>...и еще {len(source_files) - 3} источник(ов)</i>\n\n"
                elif total_sources and total_sources > 1:
                    response += f"\n📂 <b>Источников:</b> {total_sources} файл(ов)\n"

                response += "\n💡 <i>Хотите узнать больше?</i>"

                # Add buttons: Details + Sources (Phase 2)
                # For dynamic entities, also pass phone/email for retrieval
                first_phone = phones[0] if phones else None
                first_email = emails[0] if emails else None

                keyboard_buttons = []

                # 🔥 СТРАТЕГИЯ: Передаем только phone/email БЕЗ person_id (чтобы уложиться в 64 байта)
                # В обработчике callback будем искать entity по телефону/email

                # Try to create callback_data, skip if too long
                try:
                    # Пробуем с phone И email
                    details_callback = UserCallbackData(
                        action="details",
                        person_id=None,  # НЕ передаем person_id (слишком длинный)
                        phone=first_phone,
                        email=first_email
                    ).pack()
                    keyboard_buttons.append([
                        InlineKeyboardButton(text="📋 Полное досье", callback_data=details_callback)
                    ])
                except ValueError as e:
                    # Callback data too long, try without email
                    logger.warning(f"Callback data too long with email, trying without: {e}")
                    try:
                        details_callback = UserCallbackData(
                            action="details",
                            person_id=None,
                            phone=first_phone,
                            email=None
                        ).pack()
                        keyboard_buttons.append([
                            InlineKeyboardButton(text="📋 Полное досье", callback_data=details_callback)
                        ])
                    except ValueError as e2:
                        # Try only with email (если телефон длинный)
                        logger.warning(f"Callback data too long with phone, trying only email: {e2}")
                        try:
                            details_callback = UserCallbackData(
                                action="details",
                                person_id=None,
                                phone=None,
                                email=first_email
                            ).pack()
                            keyboard_buttons.append([
                                InlineKeyboardButton(text="📋 Полное досье", callback_data=details_callback)
                            ])
                        except ValueError:
                            logger.error(f"Cannot create callback data - all identifiers too long")

                # Add Sources button
                sources_text = f"📂 Источники ({total_sources})" if total_sources and total_sources > 0 else "📂 Источники"
                try:
                    sources_callback = UserCallbackData(
                        action="sources",
                        person_id=None,
                        phone=first_phone,
                        email=first_email
                    ).pack()
                    keyboard_buttons.append([
                        InlineKeyboardButton(text=sources_text, callback_data=sources_callback)
                    ])
                except ValueError:
                    # Try without email
                    try:
                        sources_callback = UserCallbackData(
                            action="sources",
                            person_id=None,
                            phone=first_phone,
                            email=None
                        ).pack()
                        keyboard_buttons.append([
                            InlineKeyboardButton(text=sources_text, callback_data=sources_callback)
                        ])
                    except ValueError:
                        # Try only with email
                        try:
                            sources_callback = UserCallbackData(
                                action="sources",
                                person_id=None,
                                phone=None,
                                email=first_email
                            ).pack()
                            keyboard_buttons.append([
                                InlineKeyboardButton(text=sources_text, callback_data=sources_callback)
                            ])
                        except ValueError:
                            logger.error(f"Cannot create sources callback data - all identifiers too long")

                # ВАЖНО: Всегда отправляем кнопки, даже если список пустой (чтобы избежать ошибок)
                if keyboard_buttons:
                    user_additional_data_kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
                    await message.answer(response, reply_markup=user_additional_data_kb)
                else:
                    # Если кнопки не удалось создать - отправляем без них
                    logger.warning(f"No buttons created for result #{i}, sending without keyboard")
                    await message.answer(response)

            except Exception as e:
                logger.error(f"Error formatting result #{i}: {e}", exc_info=True)
                await message.answer(f"❌ Произошла ошибка при обработке результата #{i}")

        # НЕ очищаем состояние! Оставляем пользователя в режиме поиска
        footer_text = "💡 <i>Можете продолжить поиск - просто введите новые данные.</i>\n\nИли нажмите ❌ Отмена для выхода."
        await message.answer(footer_text)

    except Exception as e:
        logger.error(f"Error in universal search for user {user_telegram_id}: {e}")
        await message.answer("❌ Произошла ошибка при поиске. Пожалуйста, попробуйте еще раз.")


@router.callback_query(UserCallbackData.filter(F.action == "search_again"))
async def handle_search_again_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Обработчик для кнопки 'Найти еще' - повторяет предыдущий поиск"""
    user_telegram_id = callback.from_user.id if callback.from_user else None
    if not callback.message or not user_telegram_id:
        await callback.answer()
        return

    query = callback_data.query
    search_type = callback_data.search_type

    if not query or not search_type:
        await callback.message.answer("❌ Не удалось восстановить параметры поиска.")
        await callback.answer()
        return

    await callback.answer("🔄 Выполняю повторный поиск...")

    # Retrieve search cost
    if search_type == 'email':
        request_cost = REQUEST_COST_EMAIL
        search_type_display = "email"
    elif search_type == 'phone':
        request_cost = REQUEST_COST_PHONE
        search_type_display = "телефону"
    elif search_type == 'snils':
        request_cost = REQUEST_COST_SNILS
        search_type_display = "СНИЛС"
    elif search_type == 'ipn':
        request_cost = REQUEST_COST_IPN
        search_type_display = "ИНН"
    else:  # name
        request_cost = REQUEST_COST_NAME
        search_type_display = "имени"

    db_url = os.getenv("DB_URL")
    if not db_url:
        logger.error("DB_URL не установлена!")
        await callback.message.answer("❌ Ошибка конфигурации сервера.")
        return

    db_manager: Optional[DatabaseManager] = None
    try:
        db_manager = DatabaseManager(db_url)
        await db_manager.connect()
        user_service = UserDataService(db_manager)

        user_data = await user_service.get_user_data(user_telegram_id)
        if not user_data:
            await callback.message.answer("❌ Не удалось получить данные пользователя.")
            return

        if user_data['free_requests_count'] == 0 and user_data['balance'] < request_cost:
            await callback.message.answer(insufficient_funds_text)
            return

        # Show typing indicator
        if callback.message.bot:
            await callback.message.bot.send_chat_action(callback.message.chat.id, "typing")

        # Execute search based on type using dynamic_search
        async with PeopleSearchClient() as search_client:
            if search_type == 'email':
                search_result = await search_client.dynamic_search(email=query)
            elif search_type == 'phone':
                search_result = await search_client.dynamic_search(phone=query)
            elif search_type == 'snils':
                search_result = await search_client.dynamic_search(snils=query)
            elif search_type == 'ipn':
                search_result = await search_client.dynamic_search(ipn=query)
            else:  # name
                search_result = await search_client.dynamic_search(name=query)
            results = search_result.get("results", [])

        if not results:
            await callback.message.answer(
                f"❌ <b>Ничего не найдено</b>\n\n"
                f"По вашему запросу (поиск по {search_type_display}) информация не найдена.\n\n"
                f"💡 <b>Советы:</b>\n"
                f"  • Проверьте правильность ввода\n"
                f"  • Попробуйте другой формат\n"
                f"  • Попробуйте другой тип поиска"
            )
            return

        # Deduct request cost
        if user_data['free_requests_count'] == 0:
            await user_service.update_user_balance(user_telegram_id, float(-request_cost))

        search_emoji = "📧" if search_type == 'email' else "📞" if search_type == 'phone' else "🆔" if search_type in ('snils', 'ipn') else "👤"
        await callback.message.answer(
            f"✅ <b>Информация найдена!</b>\n\n"
            f"{search_emoji} <b>Тип поиска:</b> По {search_type_display}\n"
            f"📊 <b>Найдено совпадений:</b> {len(results)}\n"
            f"💰 <b>Стоимость запроса:</b> {request_cost:.2f} RUB"
        )

        # Send results
        total_records = len(results)
        for i, entity in enumerate(results, 1):
            # dynamic_search возвращает entity напрямую (без _source wrapper)
            person_id = entity.get('entity_id', '—')
            total_sources = entity.get('total_sources', 1)

            # Используем универсальную функцию форматирования
            response = format_brief_person_info(entity, i, total_sources, total_records)

            # Единственная кнопка "Показать подробности"
            keyboard_buttons = []

            # ВАЖНО: Проверяем что person_id валидный (не "—")
            if person_id and person_id != '—':
                try:
                    details_data = UserCallbackData(action="details", person_id=person_id)
                    logger.debug(f"Creating details button with person_id={person_id}")
                    keyboard_buttons.append([
                        InlineKeyboardButton(
                            text="📋 Показать подробности",
                            callback_data=details_data.pack()
                        )
                    ])
                except ValueError as e:
                    logger.warning(f"Cannot create details button for callback result #{i}: {e}")
            else:
                logger.warning(f"person_id is invalid or empty for callback result #{i}: {person_id}")

            # Отправляем основное сообщение
            if keyboard_buttons:
                user_additional_data_kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
                await callback.message.answer(response, reply_markup=user_additional_data_kb)
            else:
                logger.warning(f"No buttons created for callback result #{i}, sending without keyboard")
                await callback.message.answer(response)

        # Add "Find More" and "Cancel" buttons after all results
        search_again_buttons = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Найти еще",
                    callback_data=UserCallbackData(
                        action="search_again",
                        query=query,
                        search_type=search_type
                    ).pack()
                ),
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data=UserCallbackData(action="cancel_search").pack()
                )
            ]
        ])

        await callback.message.answer(
            "💡 <i>Хотите продолжить поиск?</i>",
            reply_markup=search_again_buttons
        )

    except Exception as e:
        logger.error(f"Error in search_again callback for user {user_telegram_id}: {e}")
        await callback.message.answer("❌ Произошла ошибка при поиске. Пожалуйста, попробуйте еще раз.")
    finally:
        if db_manager:
            await db_manager.disconnect()


@router.callback_query(UserCallbackData.filter(F.action == "cancel_search"))
async def handle_cancel_search_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Обработчик для кнопки 'Отмена' - завершает процесс поиска"""
    if callback.message:
        await callback.message.answer(
            "✅ Поиск завершен.\n\n"
            "Используйте /menu для новых запросов."
        )
    await callback.answer("Поиск отменен")
    await state.clear()


@router.callback_query(UserCallbackData.filter(F.action == "try_again_name"))
async def handle_try_again_name_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Обработчик для кнопки 'Попробовать еще' после неудачного поиска по имени"""
    if callback.message:
        await callback.message.answer(find_by_name_text)
        await state.set_state(UserStates.waiting_for_name)
    await callback.answer("Введите имя для поиска")


@router.callback_query(UserCallbackData.filter(F.action == "try_again_phone"))
async def handle_try_again_phone_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Обработчик для кнопки 'Попробовать еще' после неудачного поиска по телефону"""
    if callback.message:
        await callback.message.answer(find_by_phone_text)
        await state.set_state(UserStates.waiting_for_phone)
    await callback.answer("Введите номер телефона")


@router.callback_query(UserCallbackData.filter(F.action == "try_again_email"))
async def handle_try_again_email_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Обработчик для кнопки 'Попробовать еще' после неудачного поиска по email"""
    if callback.message:
        await callback.message.answer(
            "📧 <b>Поиск по email</b>\n\n"
            "Введите email адрес для поиска информации.\n\n"
            "📌 <b>Примеры:</b>\n"
            "  • <code>ivan@mail.ru</code>\n"
            "  • <code>user@example.com</code>"
        )
        await state.set_state(UserStates.waiting_for_email)
    await callback.answer("Введите email")


@router.callback_query(UserCallbackData.filter(F.action == "try_again_address"))
async def handle_try_again_address_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Обработчик для кнопки 'Попробовать еще' после неудачного поиска по адресу"""
    if callback.message:
        await callback.message.answer(find_by_address_text)
        await state.set_state(UserStates.waiting_for_universal_search)
    await callback.answer("Введите адрес для поиска")


@router.callback_query(UserCallbackData.filter(F.action == "try_again_universal"))
async def handle_try_again_universal_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Обработчик для кнопки 'Попробовать еще' после неудачного универсального поиска"""
    if callback.message:
        await callback.message.answer(
            "🔍 <b>Универсальный поиск</b>\n\n"
            "Введите данные для поиска. Я автоматически определю тип:\n\n"
            "📌 <b>Примеры:</b>\n"
            "  • <code>Иван Петров</code> (поиск по имени)\n"
            "  • <code>+79161234567</code> (поиск по телефону)\n"
            "  • <code>ivan@mail.ru</code> (поиск по email)"
        )
        await state.set_state(UserStates.waiting_for_universal_search)
    await callback.answer("Введите данные для поиска")


@router.callback_query(UserCallbackData.filter(F.action == "show_raw_data"))
async def handle_show_raw_data_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Показывает все записи из parsed_files (сырые данные из файлов)"""
    user_telegram_id = callback.from_user.id if callback.from_user else None
    query = callback_data.query
    search_type = callback_data.search_type

    if not callback.message or not user_telegram_id or not query or not search_type:
        await callback.answer("❌ Не удалось восстановить параметры поиска")
        return

    await callback.answer("🔍 Загружаю данные из файлов...")

    try:
        # Показываем typing индикатор
        if callback.message.bot:
            await callback.message.bot.send_chat_action(callback.message.chat.id, "typing")

        # Выполняем поиск напрямую в parsed_files через unified_search
        async with PeopleSearchClient() as search_client:
            phone_param = query if search_type == 'phone' else None
            email_param = query if search_type == 'email' else None
            name_param = query if search_type == 'name' else None

            unified_result = await search_client.unified_search(
                phone=phone_param,
                email=email_param,
                name=name_param,
                include_raw=True,
                fallback_threshold=0  # Всегда получаем parsed_files
            )

            parsed_files_data = unified_result.get("parsed_files", {})
            if not parsed_files_data or parsed_files_data.get("total", 0) == 0:
                await callback.message.answer(
                    "ℹ️ <b>Нет данных в исходных файлах</b>\n\n"
                    "В исходных файлах не найдено дополнительных записей."
                )
                return

            raw_results = parsed_files_data.get("results", [])
            total_raw = parsed_files_data.get("total", 0)

        search_type_display = "email" if search_type == 'email' else "телефону" if search_type == 'phone' else "имени"

        await callback.message.answer(
            f"📁 <b>Все записи из файлов</b>\n\n"
            f"🔍 <b>Поиск по:</b> {search_type_display}\n"
            f"📊 <b>Найдено записей:</b> {total_raw}\n"
            f"⚠️ <i>Могут содержать дубли</i>"
        )

        # Получаем имена файлов для всех raw_file_id одним запросом
        all_file_ids = [r.get('_source', {}).get('raw_file_id') for r in raw_results if r.get('_source', {}).get('raw_file_id')]
        file_names_map = {}
        if all_file_ids:
            try:
                from db_client import PostgresClient
                db_url_pg = os.getenv("DB_URL")
                if db_url_pg:
                    postgres_client = PostgresClient(db_url_pg)
                    await postgres_client.connect()
                    files_data = await postgres_client.get_files_by_ids(all_file_ids)
                    file_names_map = {
                        str(f["id"]): f.get("file_description") or f.get("file_name", "")
                        for f in files_data
                    }
                    await postgres_client.close()
            except Exception as e:
                logger.error(f"Failed to fetch file names for raw_data: {e}")

        # Отправляем результаты из parsed_files
        for i, human in enumerate(raw_results, 1):
            core = human.get('_source', {})
            person_id = human.get('_id', '—')

            # parsed_files имеет одиночные поля, не массивы
            first_name = core.get('first_name', '')
            last_name = core.get('last_name', '')
            middle_name = core.get('middle_name', '')
            phone = core.get('phone', 'не указан')
            email = core.get('email', 'не указан')
            birthday = core.get('birthday', '')
            address = core.get('address', '')
            city = core.get('city', '')
            snils = core.get('snils', '')
            ipn = core.get('ipn', '')
            age = get_age_display(core)
            gender = core.get('gender', '')
            raw_file_id = core.get('raw_file_id', '—')

            # Формируем полное ФИО
            full_name_parts = [p for p in [last_name, first_name, middle_name] if p]
            full_name = ' '.join(full_name_parts) if full_name_parts else 'Не указано'

            response = (
                f"━━━━━━━━━━━━━━━━━━━\n"
                f"📄 <b>Запись из файла #{i}</b>\n"
                f"━━━━━━━━━━━━━━━━━━━\n\n"
                f"👤 <b>ФИО:</b> {escape_html(full_name)}\n"
                f"📞 <b>Телефон:</b> <code>{escape_html(str(phone))}</code>\n"
                f"📧 <b>Email:</b> <code>{escape_html(str(email))}</code>\n"
            )

            if age and age != '—':
                response += f"🎂 <b>Возраст:</b> {age}\n"

            if birthday:
                birthday_str = str(birthday)
                if ' ' in birthday_str:
                    birthday_str = birthday_str.split(' ')[0]
                response += f"🎂 <b>Дата рождения:</b> {escape_html(birthday_str)}\n"

            if gender:
                gender_icon = "👨" if gender == "male" else "👩" if gender == "female" else "👤"
                response += f"{gender_icon} <b>Пол:</b> {gender}\n"

            if snils and snils not in ['', 'None', 'nan']:
                response += f"🆔 <b>СНИЛС:</b> <code>{escape_html(str(snils))}</code>\n"

            if ipn and ipn not in ['', 'None', 'nan']:
                ipn_str = str(ipn)
                if ipn_str.endswith('.0'):
                    ipn_str = ipn_str[:-2]
                response += f"🔢 <b>ИНН:</b> <code>{escape_html(ipn_str)}</code>\n"

            if address:
                response += f"📍 <b>Адрес:</b> {escape_html(str(address))}\n"

            if city:
                response += f"🏙 <b>Город:</b> {escape_html(str(city))}\n"

            # Показываем имя файла вместо ID
            if raw_file_id != '—':
                file_display_name = file_names_map.get(raw_file_id, "")
                if file_display_name:
                    response += f"\n📂 <b>Источник:</b> {escape_html(file_display_name)}\n"

            # Дополнительные поля из additional_data
            additional_data = core.get('additional_data', {})
            if additional_data and isinstance(additional_data, dict):
                extra_count = len(additional_data)
                if extra_count > 0:
                    response += f"\n🔹 <b>Дополнительно:</b> {extra_count} полей\n"

            response += "\n💡 <i>Запись из исходного файла (parsed_files)</i>"

            # Добавляем кнопку "Подробнее" для просмотра additional_data
            details_kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="📋 Все данные",
                    callback_data=UserCallbackData(action="details", person_id=person_id).pack()
                )]
            ])

            await callback.message.answer(response, reply_markup=details_kb)

    except Exception as e:
        logger.error(f"Error in show_raw_data for user {user_telegram_id}: {e}", exc_info=True)
        await callback.message.answer("❌ Произошла ошибка при получении данных из файлов.")


@router.callback_query(UserCallbackData.filter(F.action == "details"))
async def handle_user_details_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Показывает дополнительную информацию о человеке без генерации AI досье"""
    user_telegram_id = callback.from_user.id if callback.from_user else None
    person_id = callback_data.person_id
    phone = callback_data.phone
    email = callback_data.email

    if not callback.message or not user_telegram_id:
        await callback.answer()
        return

    # Валидация: должен быть хотя бы один идентификатор (person_id ИЛИ phone ИЛИ email)
    if not person_id and not phone and not email:
        logger.warning(f"No identifiers provided from user {user_telegram_id}")
        await callback.message.answer("❌ Не указан идентификатор для поиска")
        await callback.answer()
        return

    # Валидация person_id (если он указан)
    if person_id and len(person_id) < 10:
        logger.warning(f"Invalid person_id format from user {user_telegram_id}: {person_id}")
        await callback.message.answer("❌ Неверный формат идентификатора")
        await callback.answer()
        return

    db_url = os.getenv("DB_URL")
    if not db_url:
        logger.error("DB_URL не установлена!")
        await callback.message.answer("❌ Ошибка конфигурации сервера.")
        await callback.answer()
        return

    db_manager: Optional[DatabaseManager] = None
    try:
        db_manager = DatabaseManager(db_url)
        await db_manager.connect()
        user_service = UserDataService(db_manager)

        user_data = await user_service.get_user_data(user_telegram_id)
        if not user_data:
            await callback.message.answer(insufficient_funds_text)
            await callback.answer()
            return

        if user_data["free_requests_count"] == 0 and user_data["balance"] < REQUEST_COST_DETAILS:
            await callback.message.answer(insufficient_funds_text)
            await callback.answer()
            return

        async with PeopleSearchClient() as search_service:
            # Use dynamic_search for all cases
            # dynamic_search handles both real entities and dynamic entities
            if callback_data.phone:
                logger.info(f"[DETAILS] Dynamic search by phone: {callback_data.phone}")
                dynamic_result = await search_service.dynamic_search(phone=callback_data.phone)
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []
            elif callback_data.email:
                logger.info(f"[DETAILS] Dynamic search by email: {callback_data.email}")
                dynamic_result = await search_service.dynamic_search(email=callback_data.email)
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []
            elif person_id:
                logger.info(f"[DETAILS] Dynamic search by person_id: {person_id}")
                dynamic_result = await search_service.dynamic_search(person_id=person_id)
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []
            else:
                logger.warning(f"[DETAILS] No valid search criteria: person_id={person_id}, phone={callback_data.phone}, email={callback_data.email}")
                user_record = []

        if not user_record or not isinstance(user_record, list) or not user_record[0]:
            await callback.message.answer(
                "❌ <b>Информация не найдена</b>\n\n"
                "К сожалению, не удалось получить дополнительную информацию."
            )
            await callback.answer()
            return

        source = user_record[0].get("_source", {})
        extra = source.get("additional_data", {})

        if not source and not extra:
            await callback.message.answer(
                "ℹ️ <b>Нет дополнительных данных</b>\n\n"
                "По данному человеку дополнительная информация отсутствует."
            )
            await callback.answer()
            return

        # ==========================================
        # СООБЩЕНИЕ 1: Основная информация (ключевые поля)
        # ==========================================
        main_response_parts = ["━━━━━━━━━━━━━━━━━━━\n📋 <b>Полное досье</b>\n━━━━━━━━━━━━━━━━━━━\n"]

        # ФИО
        if source.get("first_name") or source.get("last_name") or source.get("middle_name"):
            full_name_parts = [p for p in [source.get('last_name', ''), source.get('first_name', ''), source.get('middle_name', '')] if p]
            full_name = ' '.join(full_name_parts)
            if full_name:
                main_response_parts.append(f"👤 <b>ФИО:</b> {full_name}")

        # Телефоны (Support both entities and parsed_files)
        phones_data = source.get("phones") or source.get("phone")
        phones = phones_data if isinstance(phones_data, list) else ([phones_data] if phones_data else [])

        if phones:
            # Ограничиваем до 3 телефонов в основном сообщении
            if len(phones) == 1:
                main_response_parts.append(f"📞 <b>Телефон:</b> <code>{phones[0]}</code>")
            else:
                main_response_parts.append(f"📞 <b>Телефоны:</b>")
                for phone in phones[:3]:  # Максимум 3
                    main_response_parts.append(f"   • <code>{phone}</code>")
                if len(phones) > 3:
                    main_response_parts.append(f"   <i>...и еще {len(phones) - 3}</i>")

        # Emails (Support both entities and parsed_files)
        emails_data = source.get("emails") or source.get("email")
        emails = emails_data if isinstance(emails_data, list) else ([emails_data] if emails_data else [])

        if emails:
            # Ограничиваем до 3 emails в основном сообщении
            if len(emails) == 1:
                main_response_parts.append(f"📧 <b>Email:</b> <code>{emails[0]}</code>")
            else:
                main_response_parts.append(f"📧 <b>Emails:</b>")
                for email in emails[:3]:  # Максимум 3
                    main_response_parts.append(f"   • <code>{email}</code>")
                if len(emails) > 3:
                    main_response_parts.append(f"   <i>...и еще {len(emails) - 3}</i>")

        # Дата рождения (показываем ПЕРЕД возрастом)
        birthday_data = source.get("birthday") or source.get("birthdays")
        if birthday_data:
            if isinstance(birthday_data, list) and birthday_data:
                birthday_str = str(birthday_data[0])
            else:
                birthday_str = str(birthday_data)

            # Убираем время из даты (если есть)
            if ' ' in birthday_str:
                birthday_str = birthday_str.split(' ')[0]

            main_response_parts.append(f"🎂 <b>Дата рождения:</b> {escape_html(birthday_str)}")

        # Возраст (показываем только если НЕТ даты рождения)
        elif not birthday_data:
            age_display = get_age_display(source)
            if age_display and age_display != '—':
                main_response_parts.append(f"🎂 <b>Возраст:</b> {age_display}")

        # СНИЛС
        if source.get("snils"):
            main_response_parts.append(f"🆔 <b>СНИЛС:</b> <code>{escape_html(str(source.get('snils')))}</code>")

        # ИНН
        if source.get("ipn"):
            ipn_str = str(source.get("ipn"))
            if ipn_str.endswith('.0'):
                ipn_str = ipn_str[:-2]
            main_response_parts.append(f"🔢 <b>ИНН:</b> <code>{escape_html(ipn_str)}</code>")

        # Паспорт (серия и номер)
        serial_data = source.get("serial") or source.get("passport_serial")
        number_data = source.get("number") or source.get("passport_number")

        if serial_data or number_data:
            serial_str = ""
            number_str = ""

            if serial_data:
                if isinstance(serial_data, list) and serial_data:
                    serial_str = str(serial_data[0])
                else:
                    serial_str = str(serial_data)

            if number_data:
                if isinstance(number_data, list) and number_data:
                    number_str = str(number_data[0])
                else:
                    number_str = str(number_data)

            # Форматируем паспорт красиво: серия и номер через пробел
            if serial_str and number_str:
                passport_display = f"{serial_str} {number_str}"
            elif serial_str:
                passport_display = f"Серия: {serial_str}"
            elif number_str:
                passport_display = f"Номер: {number_str}"
            else:
                passport_display = None

            if passport_display:
                main_response_parts.append(f"📘 <b>Паспорт:</b> <code>{escape_html(passport_display)}</code>")

        # Адрес (support both parsed_files and entities)
        address_data = source.get("address") or source.get("addresses")
        if address_data:
            if isinstance(address_data, list) and address_data:
                address_str = str(address_data[0])
            else:
                address_str = str(address_data)

            # Ограничиваем длину адреса
            if len(address_str) > 150:
                address_str = address_str[:147] + "..."

            main_response_parts.append(f"📍 <b>Адрес:</b> {escape_html(address_str)}")

        # Город (support both parsed_files and entities)
        city_data = source.get("city") or source.get("cities")
        if city_data:
            if isinstance(city_data, list) and city_data:
                city_str = str(city_data[0])
            else:
                city_str = str(city_data)

            main_response_parts.append(f"🏙 <b>Город:</b> {escape_html(city_str)}")

        # Источники - показываем количество
        source_files = source.get("source_files", [])
        total_sources = source.get("total_sources", len(source_files))
        if total_sources > 0:
            main_response_parts.append(f"\n📂 <b>Источников:</b> {total_sources} файл(ов)")

        main_response_text = "\n".join(main_response_parts)

        # Списываем стоимость только за просмотр дополнительной информации
        if user_data["free_requests_count"] == 0:
            await user_service.update_user_balance(user_telegram_id, float(-REQUEST_COST_DETAILS))

        # Добавляем кнопки для AI досье и Источников
        # Get phone/email for dynamic entities
        phones_data = source.get("phones") or source.get("phone")
        emails_data = source.get("emails") or source.get("email")
        first_phone = phones_data[0] if isinstance(phones_data, list) and phones_data else (phones_data if phones_data else None)
        first_email = emails_data[0] if isinstance(emails_data, list) and emails_data else (emails_data if emails_data else None)

        # Try to create AI dosье button with phone/email, fallback if too long
        keyboard_buttons = []
        try:
            dossier_callback = UserCallbackData(
                action="generate_dossier",
                person_id=person_id,
                phone=first_phone,
                email=first_email
            ).pack()
            logger.info(f"[DOSSIER_BUTTON] Created callback with all fields: person_id={person_id}, phone={first_phone}, email={first_email}")
            keyboard_buttons.append([
                InlineKeyboardButton(
                    text="🤖 Сгенерировать AI досье",
                    callback_data=dossier_callback
                )
            ])
        except ValueError as e:
            # Callback too long, try without email
            logger.warning(f"[DOSSIER_BUTTON] ValueError with all fields: {e}, trying without email")
            try:
                dossier_callback = UserCallbackData(
                    action="generate_dossier",
                    person_id=person_id,
                    phone=first_phone,
                    email=None
                ).pack()
                logger.info(f"[DOSSIER_BUTTON] Created callback without email: person_id={person_id}, phone={first_phone}")
                keyboard_buttons.append([
                    InlineKeyboardButton(
                        text="🤖 Сгенерировать AI досье",
                        callback_data=dossier_callback
                    )
                ])
            except ValueError as e2:
                logger.error(f"[DOSSIER_BUTTON] Cannot create dossier callback even without email for person_id={person_id}, phone={first_phone}, error={e2}")
                # Fallback: try with only person_id
                try:
                    dossier_callback = UserCallbackData(
                        action="generate_dossier",
                        person_id=person_id
                    ).pack()
                    logger.info(f"[DOSSIER_BUTTON] Created callback with only person_id: {person_id}")
                    keyboard_buttons.append([
                        InlineKeyboardButton(
                            text="🤖 Сгенерировать AI досье",
                            callback_data=dossier_callback
                        )
                    ])
                except ValueError as e3:
                    logger.error(f"[DOSSIER_BUTTON] Failed to create dossier button even with only person_id: {e3}")

        # Добавляем кнопку источников если их больше 0
        if total_sources > 0:

            try:
                sources_callback = UserCallbackData(
                    action="sources",
                    person_id=person_id,
                    phone=first_phone,
                    email=first_email
                ).pack()
                keyboard_buttons.append([
                    InlineKeyboardButton(
                        text=f"📂 Все источники ({total_sources})",
                        callback_data=sources_callback
                    )
                ])
            except ValueError:
                # Callback too long, try without email
                try:
                    sources_callback = UserCallbackData(
                        action="sources",
                        person_id=person_id,
                        phone=first_phone,
                        email=None
                    ).pack()
                    keyboard_buttons.append([
                        InlineKeyboardButton(
                            text=f"📂 Все источники ({total_sources})",
                            callback_data=sources_callback
                        )
                    ])
                except ValueError:
                    logger.error(f"Cannot create sources callback for person_id={person_id}")

        dossier_kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)

        # ==========================================
        # Получаем дополнительные данные и объединяем с основным досье
        # ==========================================
        additional_messages = await format_additional_data(source)

        # Объединяем дополнительные данные в одну строку
        additional_text = "\n\n".join(additional_messages) if additional_messages else ""

        # Пытаемся объединить основное досье и дополнительную информацию
        full_message = main_response_text
        if additional_text:
            full_message += f"\n\n{additional_text}"

        # Добавляем стоимость
        full_message += f"\n\n💰 <b>Стоимость:</b> {REQUEST_COST_DETAILS:.2f} RUB"

        # Проверяем длину сообщения (лимит Telegram - 4096 символов)
        TELEGRAM_MAX_LENGTH = 4096

        # DEBUG: Логируем размеры для отладки
        logger.info(f"[PAGINATION_DEBUG] person_id={person_id}, main_text_len={len(main_response_text)}, additional_text_len={len(additional_text)}, full_message_len={len(full_message)}, limit={TELEGRAM_MAX_LENGTH}")

        if len(full_message) <= TELEGRAM_MAX_LENGTH:
            # Всё помещается в одно сообщение - отправляем всё сразу
            await callback.message.answer(
                full_message,
                reply_markup=dossier_kb
            )
        else:
            # Сообщение слишком большое - отправляем основное досье, а для дополнительной информации добавляем кнопку
            # Добавляем кнопку "Показать дополнительно"
            try:
                show_additional_callback = UserCallbackData(
                    action="show_additional",
                    person_id=person_id,
                    phone=first_phone,
                    email=first_email,
                    page=1  # Начинаем с первой страницы
                ).pack()

                # Добавляем кнопку в существующую клавиатуру
                keyboard_buttons.append([
                    InlineKeyboardButton(
                        text="📋 Показать дополнительную информацию",
                        callback_data=show_additional_callback
                    )
                ])
                dossier_kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
            except ValueError:
                # Если callback слишком длинный, пробуем без email
                try:
                    show_additional_callback = UserCallbackData(
                        action="show_additional",
                        person_id=person_id,
                        phone=first_phone,
                        email=None,
                        page=1  # Начинаем с первой страницы
                    ).pack()

                    keyboard_buttons.append([
                        InlineKeyboardButton(
                            text="📋 Показать дополнительную информацию",
                            callback_data=show_additional_callback
                        )
                    ])
                    dossier_kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
                except ValueError:
                    logger.error(f"Cannot create show_additional callback for person_id={person_id}")

            # Отправляем основное досье с кнопками
            await callback.message.answer(
                main_response_text + f"\n\n💰 <b>Стоимость:</b> {REQUEST_COST_DETAILS:.2f} RUB",
                reply_markup=dossier_kb
            )

        await callback.answer("✅ Информация получена")

    except Exception as e:
        logger.exception(f"Ошибка при обработке person_id={person_id} для пользователя {user_telegram_id}: {e}")
        await callback.message.answer("❌ Произошла ошибка при получении данных.")
    finally:
        await state.clear()


@router.callback_query(UserCallbackData.filter(F.action == "show_additional"))
async def handle_show_additional_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Показывает дополнительную информацию о человеке с пагинацией"""
    user_telegram_id = callback.from_user.id if callback.from_user else None
    person_id = callback_data.person_id
    phone = callback_data.phone
    email = callback_data.email
    current_page = callback_data.page or 1  # По умолчанию страница 1

    if not callback.message or not user_telegram_id:
        await callback.answer()
        return

    # Валидация: должен быть хотя бы один идентификатор
    if not person_id and not phone and not email:
        logger.warning(f"No identifiers provided from user {user_telegram_id}")
        await callback.message.answer("❌ Не указан идентификатор для поиска")
        await callback.answer()
        return

    try:
        # Получаем данные через dynamic_search
        async with PeopleSearchClient() as search_service:
            if phone:
                logger.info(f"[SHOW_ADDITIONAL] Dynamic search by phone: {phone}, page={current_page}")
                dynamic_result = await search_service.dynamic_search(phone=phone)
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []
            elif email:
                logger.info(f"[SHOW_ADDITIONAL] Dynamic search by email: {email}, page={current_page}")
                dynamic_result = await search_service.dynamic_search(email=email)
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []
            elif person_id:
                logger.info(f"[SHOW_ADDITIONAL] Dynamic search by person_id: {person_id}, page={current_page}")
                dynamic_result = await search_service.dynamic_search(person_id=person_id)
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []
            else:
                logger.warning(f"[SHOW_ADDITIONAL] No valid search criteria: person_id={person_id}, phone={phone}, email={email}")
                user_record = []

        if not user_record or not isinstance(user_record, list) or not user_record[0]:
            await callback.message.answer(
                "❌ <b>Информация не найдена</b>\n\n"
                "К сожалению, не удалось получить дополнительную информацию."
            )
            await callback.answer()
            return

        source = user_record[0].get("_source", {})

        # Получаем дополнительные данные
        additional_messages = await format_additional_data(source)

        if not additional_messages:
            await callback.message.answer(
                "ℹ️ <b>Нет дополнительных данных</b>\n\n"
                "По данному человеку дополнительная информация отсутствует."
            )
            await callback.answer()
            return

        # Объединяем все дополнительные сообщения в одно
        combined_additional = "\n\n".join(additional_messages)

        # Проверяем длину
        TELEGRAM_MAX_LENGTH = 4096
        PAGE_SIZE = 3500  # Размер одной страницы (с запасом для кнопок)

        if len(combined_additional) <= TELEGRAM_MAX_LENGTH:
            # Всё помещается в одно сообщение - показываем без пагинации
            await callback.message.edit_text(combined_additional, parse_mode="HTML")
            await callback.answer("✅ Дополнительная информация")
        else:
            # Разбиваем на страницы
            pages = []
            current_part = ""

            for msg in additional_messages:
                if len(current_part) + len(msg) + 2 <= PAGE_SIZE:  # +2 для "\n\n"
                    if current_part:
                        current_part += "\n\n"
                    current_part += msg
                else:
                    if current_part:
                        pages.append(current_part)
                    current_part = msg

            if current_part:
                pages.append(current_part)

            total_pages = len(pages)

            # Проверяем валидность номера страницы
            if current_page < 1:
                current_page = 1
            elif current_page > total_pages:
                current_page = total_pages

            # Формируем текст текущей страницы
            page_text = f"📋 <b>Дополнительные данные</b> (стр. {current_page}/{total_pages})\n\n"
            page_text += pages[current_page - 1]

            # Создаём кнопки навигации
            keyboard_buttons = []

            # Ряд 1: Навигация по страницам
            nav_buttons = []
            if current_page > 1:
                # Кнопка "Назад"
                try:
                    prev_callback = UserCallbackData(
                        action="show_additional",
                        person_id=person_id,
                        phone=phone,
                        email=email,
                        page=current_page - 1
                    ).pack()
                    nav_buttons.append(
                        InlineKeyboardButton(text="◀️ Назад", callback_data=prev_callback)
                    )
                except ValueError:
                    # Callback слишком длинный, пробуем без email
                    try:
                        prev_callback = UserCallbackData(
                            action="show_additional",
                            person_id=person_id,
                            phone=phone,
                            email=None,
                            page=current_page - 1
                        ).pack()
                        nav_buttons.append(
                            InlineKeyboardButton(text="◀️ Назад", callback_data=prev_callback)
                        )
                    except ValueError:
                        logger.error(f"Cannot create prev button for page {current_page}")

            # Кнопка с номером страницы (неактивная)
            nav_buttons.append(
                InlineKeyboardButton(text=f"· {current_page}/{total_pages} ·", callback_data="noop")
            )

            if current_page < total_pages:
                # Кнопка "Вперёд"
                try:
                    next_callback = UserCallbackData(
                        action="show_additional",
                        person_id=person_id,
                        phone=phone,
                        email=email,
                        page=current_page + 1
                    ).pack()
                    nav_buttons.append(
                        InlineKeyboardButton(text="Вперёд ▶️", callback_data=next_callback)
                    )
                except ValueError:
                    # Callback слишком длинный, пробуем без email
                    try:
                        next_callback = UserCallbackData(
                            action="show_additional",
                            person_id=person_id,
                            phone=phone,
                            email=None,
                            page=current_page + 1
                        ).pack()
                        nav_buttons.append(
                            InlineKeyboardButton(text="Вперёд ▶️", callback_data=next_callback)
                        )
                    except ValueError:
                        logger.error(f"Cannot create next button for page {current_page}")

            keyboard_buttons.append(nav_buttons)

            # Ряд 2: Кнопка "Показать всё списком"
            try:
                show_all_callback = UserCallbackData(
                    action="show_all_additional",
                    person_id=person_id,
                    phone=phone,
                    email=email
                ).pack()
                keyboard_buttons.append([
                    InlineKeyboardButton(text="📋 Показать всё списком", callback_data=show_all_callback)
                ])
            except ValueError:
                # Callback слишком длинный, пробуем без email
                try:
                    show_all_callback = UserCallbackData(
                        action="show_all_additional",
                        person_id=person_id,
                        phone=phone,
                        email=None
                    ).pack()
                    keyboard_buttons.append([
                        InlineKeyboardButton(text="📋 Показать всё списком", callback_data=show_all_callback)
                    ])
                except ValueError:
                    logger.error(f"Cannot create show_all button")

            kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)

            # Обновляем сообщение (а не создаём новое)
            await callback.message.edit_text(
                page_text,
                parse_mode="HTML",
                reply_markup=kb
            )

            await callback.answer(f"📄 Страница {current_page} из {total_pages}")

    except Exception as e:
        logger.exception(f"Ошибка при получении дополнительной информации для person_id={person_id}, user={user_telegram_id}: {e}")
        await callback.message.answer("❌ Произошла ошибка при получении дополнительных данных.")
        await callback.answer()
    finally:
        await state.clear()


@router.callback_query(F.data == "noop")
async def handle_noop_callback(callback: CallbackQuery):
    """Обработчик для неактивных кнопок (например, счетчик страниц)"""
    await callback.answer()


@router.callback_query(UserCallbackData.filter(F.action == "show_all_additional"))
async def handle_show_all_additional_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Показывает ВСЕ дополнительные данные списком (несколькими сообщениями)"""
    user_telegram_id = callback.from_user.id if callback.from_user else None
    person_id = callback_data.person_id
    phone = callback_data.phone
    email = callback_data.email

    if not callback.message or not user_telegram_id:
        await callback.answer()
        return

    # Валидация: должен быть хотя бы один идентификатор
    if not person_id and not phone and not email:
        logger.warning(f"No identifiers provided from user {user_telegram_id}")
        await callback.message.answer("❌ Не указан идентификатор для поиска")
        await callback.answer()
        return

    try:
        await callback.answer("⏳ Загружаю все данные...", show_alert=False)

        # Получаем данные через dynamic_search
        async with PeopleSearchClient() as search_service:
            if phone:
                logger.info(f"[SHOW_ALL_ADDITIONAL] Dynamic search by phone: {phone}")
                dynamic_result = await search_service.dynamic_search(phone=phone)
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []
            elif email:
                logger.info(f"[SHOW_ALL_ADDITIONAL] Dynamic search by email: {email}")
                dynamic_result = await search_service.dynamic_search(email=email)
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []
            elif person_id:
                logger.info(f"[SHOW_ALL_ADDITIONAL] Dynamic search by person_id: {person_id}")
                dynamic_result = await search_service.dynamic_search(person_id=person_id)
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []
            else:
                logger.warning(f"[SHOW_ALL_ADDITIONAL] No valid search criteria: person_id={person_id}, phone={phone}, email={email}")
                user_record = []

        if not user_record or not isinstance(user_record, list) or not user_record[0]:
            await callback.message.answer(
                "❌ <b>Информация не найдена</b>\n\n"
                "К сожалению, не удалось получить дополнительную информацию."
            )
            return

        source = user_record[0].get("_source", {})

        # Получаем дополнительные данные
        additional_messages = await format_additional_data(source)

        if not additional_messages:
            await callback.message.answer(
                "ℹ️ <b>Нет дополнительных данных</b>\n\n"
                "По данному человеку дополнительная информация отсутствует."
            )
            return

        # Объединяем все дополнительные сообщения
        combined_additional = "\n\n".join(additional_messages)

        # Проверяем длину
        TELEGRAM_MAX_LENGTH = 4096

        if len(combined_additional) <= TELEGRAM_MAX_LENGTH:
            # Всё помещается в одно сообщение
            await callback.message.answer(combined_additional, parse_mode="HTML")
        else:
            # Разбиваем на части по 4000 символов
            chunk_size = 4000
            parts = []
            current_part = ""

            for msg in additional_messages:
                if len(current_part) + len(msg) + 2 <= chunk_size:  # +2 для "\n\n"
                    if current_part:
                        current_part += "\n\n"
                    current_part += msg
                else:
                    if current_part:
                        parts.append(current_part)
                    current_part = msg

            if current_part:
                parts.append(current_part)

            # Отправляем все части
            total_parts = len(parts)
            for i, part in enumerate(parts, 1):
                if i == 1:
                    # Первая часть с заголовком
                    header = f"📋 <b>Все дополнительные данные</b> ({total_parts} частей)\n\n"
                    await callback.message.answer(header + part, parse_mode="HTML")
                else:
                    # Последующие части с номером
                    header = f"📋 <b>Часть {i}/{total_parts}:</b>\n\n"
                    await callback.message.answer(header + part, parse_mode="HTML")

    except Exception as e:
        logger.exception(f"Ошибка при получении всех дополнительных данных для person_id={person_id}, user={user_telegram_id}: {e}")
        await callback.message.answer("❌ Произошла ошибка при получении дополнительных данных.")
    finally:
        await state.clear()


@router.callback_query(UserCallbackData.filter(F.action == "generate_dossier"))
async def handle_generate_dossier_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """Генерирует AI досье для указанного person_id"""
    user_telegram_id = callback.from_user.id if callback.from_user else None
    person_id = callback_data.person_id

    logger.info(f"[GENERATE_DOSSIER] Handler called! user_id={user_telegram_id}, person_id={person_id}, phone={callback_data.phone}, email={callback_data.email}")

    if not callback.message or not user_telegram_id:
        logger.warning(f"[GENERATE_DOSSIER] Missing required data: message={bool(callback.message)}, user_id={user_telegram_id}")
        await callback.answer()
        return

    # Валидация: должен быть хотя бы один идентификатор (person_id ИЛИ phone ИЛИ email)
    if not person_id and not callback_data.phone and not callback_data.email:
        logger.warning(f"[GENERATE_DOSSIER] No identifiers provided from user {user_telegram_id}")
        await callback.message.answer("❌ Не указан идентификатор для генерации досье")
        await callback.answer()
        return

    # Валидация person_id (если он указан)
    if person_id and len(person_id) < 10:
        logger.warning(f"[GENERATE_DOSSIER] Invalid person_id format from user {user_telegram_id}: {person_id}")
        await callback.message.answer("❌ Неверный формат идентификатора")
        await callback.answer()
        return

    db_url = os.getenv("DB_URL")
    if not db_url:
        logger.error("DB_URL не установлена!")
        await callback.message.answer("❌ Ошибка конфигурации сервера.")
        await callback.answer()
        return

    db_manager: Optional[DatabaseManager] = None
    try:
        db_manager = DatabaseManager(db_url)
        await db_manager.connect()
        user_service = UserDataService(db_manager)

        # Проверяем баланс для генерации досье
        user_data = await user_service.get_user_data(user_telegram_id)
        if not user_data:
            await callback.message.answer(insufficient_funds_text)
            await callback.answer()
            return

        # Стоимость генерации досье (используем ту же стоимость, что и для details)
        if user_data["free_requests_count"] == 0 and user_data["balance"] < REQUEST_COST_DETAILS:
            await callback.message.answer(insufficient_funds_text)
            await callback.answer()
            return

        # Получаем данные для генерации досье через cascade_search (полные слитые данные)
        async with PeopleSearchClient() as search_service:
            cascade_raw = None
            if callback_data.phone:
                logger.info(f"[GENERATE_DOSSIER] Cascade search by phone: {callback_data.phone}")
                cascade_raw = await search_service.cascade_search(phone=callback_data.phone, cascade_mode="quick")
            elif callback_data.email:
                logger.info(f"[GENERATE_DOSSIER] Cascade search by email: {callback_data.email}")
                cascade_raw = await search_service.cascade_search(email=callback_data.email, cascade_mode="quick")
            elif person_id:
                logger.info(f"[GENERATE_DOSSIER] Cascade search by person_id: {person_id}")
                cascade_raw = await search_service.cascade_search(person_id=person_id, cascade_mode="quick")
            else:
                logger.warning(f"[GENERATE_DOSSIER] No valid search criteria: person_id={person_id}, phone={callback_data.phone}, email={callback_data.email}")

            if cascade_raw and cascade_raw.get("success") and cascade_raw.get("result", {}).get("entity"):
                entity = cascade_raw["result"]["entity"]
                logger.info(
                    f"[GENERATE_DOSSIER] Cascade entity: emails={len(entity.get('emails', []))}, "
                    f"phones={len(entity.get('phones', []))}, sources={entity.get('total_sources', 0)}"
                )
                user_record = [{"_source": entity}]
            else:
                # Fallback: dynamic search если cascade не сработал
                logger.warning(f"[GENERATE_DOSSIER] Cascade failed/empty, falling back to dynamic search")
                if callback_data.phone:
                    dynamic_result = await search_service.dynamic_search(phone=callback_data.phone)
                elif callback_data.email:
                    dynamic_result = await search_service.dynamic_search(email=callback_data.email)
                elif person_id:
                    dynamic_result = await search_service.dynamic_search(person_id=person_id)
                else:
                    dynamic_result = {"results": []}
                results = dynamic_result.get("results", [])
                user_record = [{"_source": results[0]}] if results else []

        if not user_record or not isinstance(user_record, list) or not user_record[0]:
            await callback.message.answer(
                "❌ <b>Информация не найдена</b>\n\n"
                "К сожалению, не удалось получить данные для генерации досье."
            )
            await callback.answer()
            return

        source = user_record[0].get("_source", {})

        # ✅ Собираем additional_data из ДВУХ источников:
        # 1. На уровне entity (старый формат)
        extra_entity = source.get("additional_data", {})

        # 2. Из source_files[] (новый формат - после обновления entity_extractor.py)
        extra_from_sources = {}
        source_files = source.get("source_files", [])
        for sf in source_files:
            sf_additional = sf.get("additional_data", {})
            if sf_additional and isinstance(sf_additional, dict):
                extra_from_sources.update(sf_additional)

        # Объединяем ВСЕ данные (source + entity additional + source_files additional)
        person_data = {**source, **extra_entity, **extra_from_sources}

        # Нормализация названий полей
        FIELD_MAP = {
            "Майл": "Email",
            "Почта": "Email",
            "Профессия": "Профессия",
            "Название организации": "Компания",
            "Организация": "Компания",
            "Сайт": "Сайт",
            "Адрес": "Адрес",
        }
        normalized = {str(FIELD_MAP.get(k, k)): v for k, v in person_data.items() if k is not None}

        await callback.answer("⌛ Генерация AI досье...", show_alert=False)

        # Показываем typing индикатор
        if callback.message and callback.message.bot:
            await callback.message.bot.send_chat_action(callback.message.chat.id, "typing")

        # Генерируем досье
        dossier_client = DossierClient()
        try:
            dossier_text = await asyncio.wait_for(
                dossier_client.generate_dossier(normalized, timeout_seconds=180),
                timeout=190
            )
        except asyncio.TimeoutError:
            dossier_text = "❌ Превышен таймаут генерации досье."
            logger.error(f"Timeout generating dossier for person_id={person_id}")

        safe_text = escape_markdown_v2(dossier_text)

        await callback.message.answer(text=safe_text, parse_mode="MarkdownV2")

        # Списываем стоимость генерации досье
        if user_data["free_requests_count"] == 0:
            await user_service.update_user_balance(user_telegram_id, float(-REQUEST_COST_DETAILS))

        await callback.answer("✅ AI досье сгенерировано")

    except Exception as e:
        logger.exception(f"Ошибка при генерации досье для person_id={person_id}, user={user_telegram_id}: {e}")
        await callback.message.answer("❌ Произошла ошибка при генерации досье. Попробуйте позже.")
        await callback.answer()
    finally:
        await state.clear()


@router.callback_query(UserCallbackData.filter(F.action == "sources"))
async def handle_sources_callback(
    callback: CallbackQuery, callback_data: UserCallbackData, state: FSMContext
):
    """
    Показывает список источников для entity (Phase 2 Mini-ELT)

    Возвращает информацию о файлах где была найдена эта сущность:
    - Имя файла
    - Дата загрузки
    - Количество записей
    """
    user_telegram_id = callback.from_user.id if callback.from_user else None
    entity_id = callback_data.person_id
    phone = callback_data.phone
    email = callback_data.email

    if not callback.message or not user_telegram_id:
        await callback.answer()
        return

    # Валидация: должен быть хотя бы один идентификатор
    if not entity_id and not phone and not email:
        logger.warning(f"No identifiers provided from user {user_telegram_id}")
        await callback.message.answer("❌ Не указан идентификатор для поиска")
        await callback.answer()
        return

    # Валидация entity_id (если он указан)
    if entity_id and len(entity_id) < 10:
        logger.warning(f"Invalid entity_id format from user {user_telegram_id}: {entity_id}")
        await callback.message.answer("❌ Неверный формат идентификатора")
        await callback.answer()
        return

    try:
        # Показываем typing индикатор
        if callback.message and callback.message.bot:
            await callback.message.bot.send_chat_action(callback.message.chat.id, "typing")

        # Получаем entity через dynamic_search
        async with PeopleSearchClient() as search_service:
            if phone:
                logger.info(f"[SOURCES] Dynamic search by phone: {phone}")
                dynamic_result = await search_service.dynamic_search(phone=phone)
                results = dynamic_result.get("results", [])
                records = [{"_source": results[0]}] if results else []
            elif email:
                logger.info(f"[SOURCES] Dynamic search by email: {email}")
                dynamic_result = await search_service.dynamic_search(email=email)
                results = dynamic_result.get("results", [])
                records = [{"_source": results[0]}] if results else []
            elif entity_id:
                logger.info(f"[SOURCES] Dynamic search by entity_id: {entity_id}")
                dynamic_result = await search_service.dynamic_search(person_id=entity_id)
                results = dynamic_result.get("results", [])
                records = [{"_source": results[0]}] if results else []
            else:
                logger.warning(f"[SOURCES] No valid search criteria: entity_id={entity_id}, phone={phone}, email={email}")
                records = []

        if not records or len(records) == 0:
            await callback.message.answer(
                "❌ <b>Запись не найдена</b>\n\n"
                "Информация об этой записи отсутствует в базе данных."
            )
            await callback.answer()
            return

        # Извлекаем source_files из entity
        entity_data = records[0].get("_source", {})
        source_files = entity_data.get("source_files", [])
        total_sources = entity_data.get("total_sources", len(source_files))

        # Если это parsed_file (нет source_files), пытаемся получить имя файла
        if not source_files:
            raw_file_id = entity_data.get("raw_file_id")
            if raw_file_id:
                # Пытаемся получить имя файла из БД
                file_name = None
                try:
                    from db_client import PostgresClient
                    db_url = os.getenv("DB_URL")
                    if db_url:
                        postgres_client = PostgresClient(db_url)
                        await postgres_client.connect()
                        files_data = await postgres_client.get_files_by_ids([raw_file_id])
                        if files_data:
                            file_info = files_data[0]
                            file_name = file_info.get("file_description") or file_info.get("file_name")
                        await postgres_client.close()
                except Exception as e:
                    logger.error(f"Failed to fetch file name for raw_file_id: {e}")

                if file_name:
                    display_text = f"📁 <b>{escape_html(file_name)}</b>"
                else:
                    display_text = "📄 Запись из файла"

                await callback.message.answer(
                    f"📂 <b>Источник данных</b>\n\n"
                    f"{display_text}\n\n"
                    "💡 <i>Это запись из исходного файла (parsed_files).\n"
                    "Детальная информация об источниках доступна только для дедуплицированных записей (entities).</i>"
                )
                await callback.answer()
                return

            # Совсем ничего не нашли
            await callback.message.answer(
                "❌ <b>Источники не найдены</b>\n\n"
                "Информация об источниках для этой записи отсутствует."
            )
            await callback.answer()
            return

        sources_list = source_files

        # Формируем ответ
        response_parts = [
            "━━━━━━━━━━━━━━━━━━━",
            "📂 <b>Источники данных</b>",
            "━━━━━━━━━━━━━━━━━━━\n",
            f"📊 <b>Всего источников:</b> {total_sources}\n"
        ]

        # 🔥 НОВОЕ: Получаем file_description для всех источников
        file_ids = [s.get("raw_file_id") for s in sources_list if s.get("raw_file_id")]
        file_metadata = {}

        if file_ids:
            try:
                # Импортируем db_client для получения описаний файлов
                import sys
                parser_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../parser'))
                if parser_path not in sys.path:
                    sys.path.insert(0, parser_path)
                from db_client import PostgresClient

                db_url = os.getenv("DB_URL")
                if db_url:
                    postgres_client = PostgresClient(db_url)
                    await postgres_client.connect()

                    # Batch запрос для получения описаний файлов
                    files_data = await postgres_client.get_files_by_ids(file_ids)

                    # Создаем словарь: file_id -> file_info
                    file_metadata = {str(f["id"]): f for f in files_data}

                    await postgres_client.close()
            except Exception as e:
                logger.error(f"Failed to fetch file metadata: {e}")

        # Показываем до 3 источников
        for i, source in enumerate(sources_list[:3], 1):
            file_name = source.get("file_name", "Неизвестно")
            raw_file_id = source.get("raw_file_id", "")
            upload_date = source.get("upload_date", "—")
            row_number = source.get("row_number")

            # 📁 Получаем description из метаданных (приоритет: description > file_name)
            file_info = file_metadata.get(raw_file_id, {})
            file_description = file_info.get("file_description")
            display_name = file_description if file_description else file_name

            # Format date
            if upload_date and upload_date != "—":
                try:
                    from datetime import datetime as dt
                    date_obj = dt.fromisoformat(upload_date.replace('Z', '+00:00'))
                    date_str = date_obj.strftime("%d.%m.%Y")
                except (ValueError, TypeError, AttributeError):
                    date_str = upload_date
            else:
                date_str = "—"

            # 📁 Форматируем вывод: "Описание (file_name)" или просто "file_name"
            if file_description:
                response_parts.append(f"📁 <b>{escape_html(file_description)}</b> <i>({escape_html(file_name)})</i>\n")
            else:
                response_parts.append(f"📁 <b>{escape_html(file_name)}</b>\n")

            response_parts.append(f"   📅 {date_str}")

            if row_number is not None:
                response_parts.append(f" • Строка: {row_number}")

            response_parts.append("\n\n")  # Double empty line for spacing

        if len(sources_list) > 3:
            response_parts.append(f"\n<i>...и еще {len(sources_list) - 3} источник(ов)</i>")

        response_parts.append(
            "\n💡 <i>Эта информация показывает из каких файлов "
            "были получены данные об этом человеке (Phase 2 Mini-ELT)</i>"
        )

        response_text = "\n".join(response_parts)

        await callback.message.answer(response_text)
        await callback.answer("✅ Источники получены")

    except Exception as e:
        logger.exception(f"Ошибка при получении источников для entity_id={entity_id}, user={user_telegram_id}: {e}")
        await callback.message.answer("❌ Произошла ошибка при получении источников. Попробуйте позже.")
        await callback.answer()
    finally:
        await state.clear()