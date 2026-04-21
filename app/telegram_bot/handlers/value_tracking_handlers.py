"""
Handlers для отслеживания значений (Value Tracking)
Позволяет искать где встречается телефон/email/имя в документах
"""
import logging
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from buttons.kb import main_kb
from buttons.cancel_kb import cancel_kb
from handlers.is_not_blocked import is_not_blocked
from handlers.is_approved import is_approved
from states.user_states import UserStates
from services.search_client import PeopleSearchClient

logger = logging.getLogger(__name__)
router = Router()


@router.message(F.text == "🔎 Где встречается?")
@is_not_blocked
@is_approved
async def value_tracking_menu(message: Message, state: FSMContext, **kwargs):
    """Показать меню отслеживания значений"""
    await message.answer(
        "🔎 <b>Отслеживание значений</b>\n\n"
        "Узнайте в каких документах встречается конкретное значение:\n\n"
        "📞 <b>Телефон</b> - например: +79991234567\n"
        "📧 <b>Email</b> - например: user@mail.ru\n"
        "👤 <b>ФИО</b> - например: Иванов Иван\n"
        "🚗 <b>Гос.номер</b> - например: А123БВ777\n"
        "🏢 <b>ИНН</b> - например: 7707083893\n\n"
        "💡 <i>Система покажет в скольких документах встречается это значение</i>\n"
        "🔒 <i>Названия файлов НЕ раскрываются для безопасности</i>",
        reply_markup=cancel_kb
    )
    await state.set_state(UserStates.waiting_for_value_tracking)


@router.message(UserStates.waiting_for_value_tracking)
@is_not_blocked
@is_approved
async def process_value_tracking(message: Message, state: FSMContext, **kwargs):
    """Обработка запроса на отслеживание значения"""
    value = message.text.strip()

    if not value or len(value) < 3:
        await message.answer(
            "❌ Слишком короткое значение. Введите минимум 3 символа.",
            reply_markup=cancel_kb
        )
        return

    # Показываем что обрабатываем
    processing_msg = await message.answer("🔍 Ищу в документах...")

    async with PeopleSearchClient() as client:
        # Ищем значение
        result = await client.search_value(value)

        # Удаляем сообщение об обработке
        await processing_msg.delete()

        if result.get("error"):
            await message.answer(
                f"❌ <b>Ошибка поиска</b>\n\n"
                f"Не удалось выполнить поиск: {result['error']}",
                reply_markup=main_kb
            )
            await state.clear()
            return

        if not result.get("found"):
            await message.answer(
                f"❌ <b>Не найдено</b>\n\n"
                f"Значение <code>{value}</code> не найдено ни в одном документе.\n\n"
                f"Попробуйте:\n"
                f"• Проверить правильность написания\n"
                f"• Ввести значение в другом формате\n"
                f"• Загрузить документы с этими данными",
                reply_markup=main_kb
            )
            await state.clear()
            return

        # Формируем ответ
        total_docs = result.get("total_documents", 0)
        total_occs = result.get("total_occurrences", 0)
        entity_types = result.get("entity_types", [])
        documents = result.get("documents", [])

        # Переводим типы сущностей на русский
        entity_types_ru = {
            "person": "👤 Люди",
            "vehicle": "🚗 Машины",
            "organization": "🏢 Организации",
            "location": "📍 Места"
        }
        entity_types_str = ", ".join([entity_types_ru.get(et, et) for et in entity_types])

        response_text = (
            f"✅ <b>Найдено!</b>\n\n"
            f"Значение: <code>{value}</code>\n"
            f"Тип: <b>{result.get('value_type', 'авто')}</b>\n\n"
            f"📊 <b>Статистика:</b>\n"
            f"📄 Документов: <b>{total_docs}</b>\n"
            f"🔢 Всего вхождений: <b>{total_occs}</b>\n"
        )

        if entity_types_str:
            response_text += f"📋 Типы: {entity_types_str}\n"

        response_text += f"\n💡 Нажмите на документ чтобы посмотреть детали:"

        # Создаём inline кнопки для каждого документа
        keyboard = []
        for i, doc in enumerate(documents[:10], 1):  # Максимум 10 документов
            doc_id = doc['document_id']
            occ_count = doc['occurrences_count']
            doc_entity_types = doc.get('entity_types', [])
            entity_icons = "".join([
                "👤" if "person" in doc_entity_types else "",
                "🚗" if "vehicle" in doc_entity_types else "",
                "🏢" if "organization" in doc_entity_types else ""
            ])

            button_text = f"📄 Документ {i} ({occ_count}x) {entity_icons}"
            keyboard.append([
                InlineKeyboardButton(
                    text=button_text,
                    callback_data=f"view_doc:{doc_id}"
                )
            ])

        # Кнопка "Назад"
        keyboard.append([
            InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main")
        ])

        await message.answer(
            response_text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard)
        )

    await state.clear()


@router.callback_query(F.data.startswith("view_doc:"))
async def view_document_details(callback: CallbackQuery):
    """Показать детали документа"""
    document_id = callback.data.split(":", 1)[1]

    # Показываем что загружаем
    await callback.answer("Загружаю детали документа...")

    async with PeopleSearchClient() as client:
        doc = await client.get_document_details(document_id)

        if doc.get("error"):
            await callback.message.edit_text(
                f"❌ <b>Ошибка</b>\n\n{doc['error']}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main")
                ]])
            )
            return

        # Форматируем размер файла
        file_size = doc.get("file_size", 0)
        if file_size > 1024 * 1024:
            size_str = f"{file_size / (1024 * 1024):.1f} MB"
        elif file_size > 1024:
            size_str = f"{file_size / 1024:.1f} KB"
        else:
            size_str = f"{file_size} B"

        response_text = (
            f"📄 <b>Детали документа</b>\n\n"
            f"🆔 ID: <code>{doc.get('document_id', 'N/A')}</code>\n"
            f"📝 Файл: <code>{doc.get('file_name', 'N/A')}</code>\n"
            f"📦 Размер: {size_str}\n"
            f"📊 Строк: {doc.get('total_rows', 0)}\n"
            f"✅ Валидных: {doc.get('valid_rows', 0)}\n"
            f"📅 Загружен: {doc.get('upload_date', 'N/A')[:10] if doc.get('upload_date') else 'N/A'}\n\n"
        )

        # Извлечённые значения по типам
        extracted_values = doc.get("extracted_values", {})
        if extracted_values:
            response_text += f"🔍 <b>Найденные значения:</b>\n\n"

            value_type_icons = {
                "phone": "📞",
                "email": "📧",
                "name": "👤",
                "full_name": "👤",
                "inn": "🏢",
                "license_plate": "🚗"
            }

            for value_type, values in extracted_values.items():
                icon = value_type_icons.get(value_type, "•")
                response_text += f"{icon} <b>{value_type.upper()}</b> ({len(values)}):\n"

                for val_info in values[:5]:  # Показываем первые 5
                    val = val_info['value']
                    occ = val_info['occurrences']
                    rows = val_info['row_range']
                    response_text += f"  <code>{val}</code> ({occ}x, строка {rows})\n"

                if len(values) > 5:
                    response_text += f"  ... и ещё {len(values) - 5}\n"

                response_text += "\n"
        else:
            response_text += "ℹ️ Нет извлечённых значений\n"

        # Кнопка назад
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="⬅️ Назад к поиску", callback_data="back_to_search")
        ]])

        await callback.message.edit_text(response_text, reply_markup=keyboard)


@router.callback_query(F.data == "back_to_search")
async def back_to_search(callback: CallbackQuery):
    """Вернуться к результатам поиска"""
    await callback.message.edit_text(
        "✅ Вернитесь к главному меню и начните новый поиск",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🏠 Главное меню", callback_data="back_to_main")
        ]])
    )
    await callback.answer()


@router.callback_query(F.data == "back_to_main")
async def back_to_main(callback: CallbackQuery, state: FSMContext):
    """Вернуться в главное меню"""
    await state.clear()
    await callback.message.edit_text(
        "🏠 Вы вернулись в главное меню",
    )
    await callback.message.answer(
        "Выберите действие:",
        reply_markup=main_kb
    )
    await callback.answer()


@router.message(F.text == "🔥 Подозрительные значения")
@is_not_blocked
async def suspicious_values_menu(message: Message, **kwargs):
    """Показать подозрительные значения (дубликаты)"""
    processing_msg = await message.answer("🔍 Ищу подозрительные значения...")

    async with PeopleSearchClient() as client:
        result = await client.get_suspicious_values(min_files=2)

        await processing_msg.delete()

        if result.get("error"):
            await message.answer(
                f"❌ <b>Ошибка</b>\n\n{result['error']}",
                reply_markup=main_kb
            )
            return

        total = result.get("total_suspicious_values", 0)
        values = result.get("values", [])

        if total == 0:
            await message.answer(
                "✅ <b>Подозрительных значений не найдено</b>\n\n"
                "Все значения встречаются только в одном документе.",
                reply_markup=main_kb
            )
            return

        response_text = (
            f"🔥 <b>Подозрительные значения</b>\n\n"
            f"Найдено значений, встречающихся в нескольких документах: <b>{total}</b>\n\n"
            f"💡 Это может указывать на связанные записи или дубликаты\n\n"
        )

        # Показываем топ-10
        for i, val_info in enumerate(values[:10], 1):
            value_type = val_info['value_type']
            value = val_info['value']
            files_count = val_info['files_count']
            total_occs = val_info['total_occurrences']

            icons = {
                "phone": "📞",
                "email": "📧",
                "name": "👤",
                "inn": "🏢",
                "license_plate": "🚗"
            }
            icon = icons.get(value_type, "•")

            response_text += (
                f"{i}. {icon} <code>{value}</code>\n"
                f"   📄 Документов: {files_count} | Вхождений: {total_occs}\n\n"
            )

        if total > 10:
            response_text += f"... и ещё {total - 10} значений\n"

        await message.answer(response_text, reply_markup=main_kb)
