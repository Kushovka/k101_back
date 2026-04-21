"""
Handler for user appeals (support tickets) in Telegram bot.
Users can submit appeals without having a web account.
"""
import logging
import httpx
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from config import config
from handlers.is_not_blocked import is_not_blocked

logger = logging.getLogger(__name__)
router = Router()

CATEGORY_LABELS = {
    "general": "Общий вопрос",
    "billing": "Вопрос по оплате",
    "technical": "Техническая проблема",
    "data_error": "Ошибка в данных",
    "other": "Другое",
}


class AppealStates(StatesGroup):
    choosing_category = State()
    entering_subject = State()
    entering_message = State()


def _category_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text="Общий вопрос", callback_data="appeal_cat:general")],
        [InlineKeyboardButton(text="Вопрос по оплате", callback_data="appeal_cat:billing")],
        [InlineKeyboardButton(text="Техническая проблема", callback_data="appeal_cat:technical")],
        [InlineKeyboardButton(text="Ошибка в данных", callback_data="appeal_cat:data_error")],
        [InlineKeyboardButton(text="Другое", callback_data="appeal_cat:other")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="appeal_cancel")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="appeal_cancel")]]
    )


async def _send_appeal_to_api(
    telegram_id: int,
    telegram_username: str | None,
    category: str,
    subject: str,
    message: str,
) -> int | None:
    """Send appeal to web API internal endpoint. Returns appeal_id or None on error."""
    url = f"{config.WEB_API_URL}/internal/telegram/appeals"
    payload = {
        "telegram_id": telegram_id,
        "telegram_username": telegram_username,
        "category": category,
        "subject": subject,
        "message": message,
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json=payload,
                headers={"X-Internal-API-Key": config.INTERNAL_API_KEY},
            )
            response.raise_for_status()
            return response.json().get("appeal_id")
    except Exception as e:
        logger.error(f"Failed to create appeal via API: {e}", exc_info=True)
        return None


# ── Trigger: button text or /appeal command ──────────────────────────────────

@router.message(F.text == "📝 Написать обращение")
@router.message(F.text == "/appeal")
@is_not_blocked
async def start_appeal(message: Message, state: FSMContext, **kwargs):
    await state.clear()
    await state.set_state(AppealStates.choosing_category)
    await message.answer(
        "📝 <b>Написать обращение в поддержку</b>\n\n"
        "Выберите тему обращения:",
        parse_mode="HTML",
        reply_markup=_category_keyboard(),
    )


# ── Category selection ────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("appeal_cat:"))
async def appeal_category_chosen(call: CallbackQuery, state: FSMContext):
    category = call.data.split(":", 1)[1]
    label = CATEGORY_LABELS.get(category, category)

    await state.update_data(category=category)
    await state.set_state(AppealStates.entering_subject)

    await call.message.edit_text(
        f"📝 <b>Тема:</b> {label}\n\n"
        "Введите краткую тему обращения (до 200 символов):",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    await call.answer()


# ── Subject ───────────────────────────────────────────────────────────────────

@router.message(AppealStates.entering_subject)
@is_not_blocked
async def appeal_subject_entered(message: Message, state: FSMContext, **kwargs):
    subject = message.text.strip() if message.text else ""
    if len(subject) < 5:
        await message.answer(
            "Тема слишком короткая (минимум 5 символов). Попробуйте ещё раз:",
            reply_markup=_cancel_keyboard(),
        )
        return
    if len(subject) > 200:
        await message.answer(
            "Тема слишком длинная (максимум 200 символов). Попробуйте ещё раз:",
            reply_markup=_cancel_keyboard(),
        )
        return

    await state.update_data(subject=subject)
    await state.set_state(AppealStates.entering_message)

    await message.answer(
        "Теперь подробно опишите ваш вопрос или проблему (до 3000 символов):",
        reply_markup=_cancel_keyboard(),
    )


# ── Message ───────────────────────────────────────────────────────────────────

@router.message(AppealStates.entering_message)
@is_not_blocked
async def appeal_message_entered(message: Message, state: FSMContext, **kwargs):
    text = message.text.strip() if message.text else ""
    if len(text) < 10:
        await message.answer(
            "Сообщение слишком короткое (минимум 10 символов). Попробуйте ещё раз:",
            reply_markup=_cancel_keyboard(),
        )
        return
    if len(text) > 3000:
        await message.answer(
            "Сообщение слишком длинное (максимум 3000 символов). Сократите текст и попробуйте ещё раз:",
            reply_markup=_cancel_keyboard(),
        )
        return

    data = await state.get_data()
    category = data.get("category", "general")
    subject = data.get("subject", "")

    telegram_id = message.from_user.id
    telegram_username = message.from_user.username

    appeal_id = await _send_appeal_to_api(
        telegram_id=telegram_id,
        telegram_username=telegram_username,
        category=category,
        subject=subject,
        message=text,
    )

    await state.clear()

    if appeal_id:
        await message.answer(
            f"✅ <b>Обращение #{appeal_id} отправлено!</b>\n\n"
            f"<b>Тема:</b> {subject}\n"
            f"<b>Категория:</b> {CATEGORY_LABELS.get(category, category)}\n\n"
            "Мы рассмотрим ваше обращение в ближайшее время.",
            parse_mode="HTML",
        )
    else:
        await message.answer(
            "❌ Не удалось отправить обращение. Попробуйте позже или обратитесь к администратору.",
        )


# ── Cancel ────────────────────────────────────────────────────────────────────

@router.callback_query(F.data == "appeal_cancel")
async def appeal_cancel(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text("❌ Обращение отменено.")
    await call.answer()
