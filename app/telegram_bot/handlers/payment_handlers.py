"""
Payment handlers for Plisio integration
Handles deposit menu, invoice creation, payment status checks
"""
import os
import logging
from decimal import Decimal
from datetime import datetime
from typing import Optional

import httpx
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from db.database_manager import DatabaseManager
from services.data_service import UserDataService
from services.web_api_client import WebAPIClient
from states.user_states import UserStates
from callbacks.user_callbacks import PaymentCallbackData
from handlers.is_not_blocked import is_not_blocked
from handlers.is_approved import is_approved

logger = logging.getLogger(__name__)
router = Router()

# Payment constants
MIN_DEPOSIT_RUB = 100.0
MIN_DEPOSIT_USD = 1.0
MAX_DEPOSIT_RUB = 100000.0
MAX_DEPOSIT_USD = 1000.0


def get_payment_menu_keyboard() -> InlineKeyboardMarkup:
    """Создать клавиатуру меню пополнения с предустановленными суммами"""
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="100 ₽",
                    callback_data=PaymentCallbackData(action="amount", amount=100, currency="RUB").pack()
                ),
                InlineKeyboardButton(
                    text="500 ₽",
                    callback_data=PaymentCallbackData(action="amount", amount=500, currency="RUB").pack()
                ),
            ],
            [
                InlineKeyboardButton(
                    text="1000 ₽",
                    callback_data=PaymentCallbackData(action="amount", amount=1000, currency="RUB").pack()
                ),
                InlineKeyboardButton(
                    text="5000 ₽",
                    callback_data=PaymentCallbackData(action="amount", amount=5000, currency="RUB").pack()
                ),
            ],
            [
                InlineKeyboardButton(
                    text="💵 Другая сумма",
                    callback_data=PaymentCallbackData(action="custom").pack()
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📊 История платежей",
                    callback_data=PaymentCallbackData(action="history").pack()
                ),
            ],
        ]
    )
    return keyboard


def get_payment_status_emoji(status: str) -> str:
    """Получить emoji для статуса платежа"""
    status_emoji = {
        "pending": "⏳",
        "processing": "🔄",
        "completed": "✅",
        "failed": "❌",
        "cancelled": "🚫",
        "expired": "⏰"
    }
    return status_emoji.get(status, "❓")


def get_payment_status_text(status: str) -> str:
    """Получить текст статуса платежа на русском"""
    status_texts = {
        "pending": "Ожидает оплаты",
        "processing": "Обрабатывается",
        "completed": "Завершен",
        "failed": "Ошибка",
        "cancelled": "Отменен",
        "expired": "Истек"
    }
    return status_texts.get(status, "Неизвестно")




@router.message(F.text == "💰 Пополнить баланс")
@is_not_blocked
@is_approved
async def payment_menu(message: Message, state: FSMContext, **kwargs):
    """Показать меню пополнения баланса"""
    await state.clear()  # Очистить любое предыдущее состояние

    await message.answer(
        "💰 <b>Пополнение баланса</b>\n\n"
        "🔐 Оплата через <b>Plisio</b>\n"
        "💳 Доступны: BTC, ETH, USDT и еще 40+ криптовалют\n\n"
        "💵 Выберите сумму или введите свою:\n"
        f"📌 Минимум: <b>{MIN_DEPOSIT_RUB:.0f} ₽</b>\n"
        f"📌 Максимум: <b>{MAX_DEPOSIT_RUB:.0f} ₽</b>\n\n"
        "⚡️ Баланс зачисляется автоматически после оплаты",
        reply_markup=get_payment_menu_keyboard()
    )


@router.callback_query(PaymentCallbackData.filter(F.action == "amount"))
async def process_payment_amount(
    callback: CallbackQuery,
    callback_data: PaymentCallbackData,
    state: FSMContext
):
    """Обработать выбор предустановленной суммы"""
    if not callback.message:
        await callback.answer("Ошибка: сообщение не найдено")
        return

    amount = callback_data.amount
    currency = callback_data.currency or "RUB"

    if not amount:
        await callback.answer("Ошибка: сумма не указана")
        return

    # Валидация суммы
    min_amount = MIN_DEPOSIT_RUB if currency == "RUB" else MIN_DEPOSIT_USD
    max_amount = MAX_DEPOSIT_RUB if currency == "RUB" else MAX_DEPOSIT_USD

    if amount < min_amount or amount > max_amount:
        await callback.answer(
            f"Сумма должна быть от {min_amount:.0f} до {max_amount:.0f} {currency}",
            show_alert=True
        )
        return

    await callback.answer()
    await create_payment_invoice(callback.message, callback.from_user.id, float(amount), currency)


@router.callback_query(PaymentCallbackData.filter(F.action == "custom"))
async def process_custom_amount(callback: CallbackQuery, state: FSMContext):
    """Запросить ввод произвольной суммы"""
    if not callback.message:
        return

    await callback.message.answer(
        "💵 <b>Введите сумму пополнения</b>\n\n"
        f"📌 Минимум: <b>{MIN_DEPOSIT_RUB:.0f} ₽</b>\n"
        f"📌 Максимум: <b>{MAX_DEPOSIT_RUB:.0f} ₽</b>\n\n"
        "Примеры: <code>100</code>, <code>500</code>, <code>1000</code>\n\n"
        "Или нажмите /cancel для отмены"
    )
    await state.set_state(UserStates.waiting_for_custom_payment_amount)
    await callback.answer()


@router.message(UserStates.waiting_for_custom_payment_amount)
async def process_custom_amount_input(message: Message, state: FSMContext):
    """Обработать ввод произвольной суммы"""
    if not message.text:
        await message.answer("❌ Пожалуйста, введите число.")
        return

    try:
        amount = float(message.text.replace(',', '.').replace(' ', ''))

        if amount < MIN_DEPOSIT_RUB:
            await message.answer(
                f"❌ Минимальная сумма: <b>{MIN_DEPOSIT_RUB:.0f} ₽</b>\n"
                "Попробуйте еще раз:"
            )
            return

        if amount > MAX_DEPOSIT_RUB:
            await message.answer(
                f"❌ Максимальная сумма: <b>{MAX_DEPOSIT_RUB:.0f} ₽</b>\n"
                "Попробуйте еще раз:"
            )
            return

        await state.clear()
        await create_payment_invoice(message, message.from_user.id, amount, "RUB")

    except ValueError:
        await message.answer(
            "❌ Неверный формат суммы\n\n"
            "Введите число (например: 100, 500, 1000)"
        )


async def create_payment_invoice(
    message: Message,
    telegram_id: int,
    amount: float,
    currency: str = "RUB"
):
    """
    Создать платежный счет через Web API Internal endpoint

    Использует internal API для создания платежа напрямую по telegram_id
    без необходимости в JWT токене
    """
    try:
        web_api = WebAPIClient()

        # Создаем инвойс через internal API
        response = await web_api.create_payment_invoice_internal(
            telegram_id=telegram_id,
            amount=amount,
            currency=currency
        )

        if not response.get("success"):
            error_msg = response.get("message", "Неизвестная ошибка")
            await message.answer(f"❌ Ошибка создания платежа:\n{error_msg}")
            return

        payment_id = response["payment_id"]
        invoice_id = response["invoice_id"]
        payment_url = response["payment_url"]
        expires_at = response.get("expires_at")

        # Парсим дату истечения
        try:
            expires_dt = datetime.fromisoformat(expires_at.replace('Z', '+00:00'))
            expires_text = expires_dt.strftime("%H:%M")
        except (ValueError, TypeError, AttributeError):
            expires_text = "60 минут"

        # Создаем клавиатуру с кнопками
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="💳 Оплатить",
                        url=payment_url
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="🔄 Проверить статус",
                        callback_data=PaymentCallbackData(
                            action="check_status",
                            payment_id=payment_id
                        ).pack()
                    )
                ],
            ]
        )

        await message.answer(
            f"✅ <b>Счет создан</b>\n\n"
            f"💰 Сумма: <b>{amount:.2f} {currency}</b>\n"
            f"🆔 Номер платежа: <code>{invoice_id}</code>\n"
            f"⏰ Действителен до: <b>{expires_text}</b>\n\n"
            f"🔐 Оплата через Plisio\n"
            f"💳 Доступны: BTC, ETH, USDT и др.\n\n"
            f"👇 Нажмите кнопку для оплаты:",
            reply_markup=keyboard
        )

        logger.info(
            f"Payment invoice created for telegram_id={telegram_id}, "
            f"payment_id={payment_id}, amount={amount} {currency}"
        )

    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error creating payment for telegram_id={telegram_id}: {e}")
        error_detail = "Ошибка сервера"

        try:
            error_json = e.response.json()
            error_detail = error_json.get("detail", error_detail)
        except (ValueError, AttributeError):
            pass

        await message.answer(
            f"❌ <b>Ошибка создания платежа</b>\n\n"
            f"{error_detail}\n\n"
            "Попробуйте позже или обратитесь в поддержку"
        )

    except Exception as e:
        logger.exception(f"Error creating payment for telegram_id={telegram_id}: {e}")
        await message.answer(
            "❌ <b>Произошла ошибка</b>\n\n"
            "Не удалось создать платеж. Попробуйте позже."
        )


@router.callback_query(PaymentCallbackData.filter(F.action == "check_status"))
async def check_payment_status(
    callback: CallbackQuery,
    callback_data: PaymentCallbackData
):
    """Проверить статус платежа"""
    if not callback.message:
        return

    payment_id = callback_data.payment_id

    if not payment_id:
        await callback.answer("Ошибка: ID платежа не указан")
        return

    try:
        # TODO: Реализовать получение статуса через Web API
        await callback.answer(
            "🔐 Функция доступна после авторизации через /link",
            show_alert=True
        )

        # После реализации системы токенов:
        """
        access_token = await get_user_access_token(callback.from_user.id)

        if not access_token:
            await callback.answer("Требуется авторизация через /link", show_alert=True)
            return

        web_api = WebAPIClient()
        payment = await web_api.get_payment_status(access_token, payment_id)

        status = payment.get("status", "unknown")
        amount_fiat = payment.get("amount_fiat", "0.00")
        currency = payment.get("currency", "RUB")
        created_at = payment.get("created_at", "")

        status_emoji = get_payment_status_emoji(status)
        status_text = get_payment_status_text(status)

        message_text = (
            f"{status_emoji} <b>Статус платежа</b>\n\n"
            f"🆔 ID: <code>{payment_id}</code>\n"
            f"💰 Сумма: <b>{amount_fiat} {currency}</b>\n"
            f"📊 Статус: <b>{status_text}</b>\n"
        )

        if status == "completed":
            message_text += "\n✅ Платеж успешно завершен!\nБаланс уже зачислен."
        elif status == "pending":
            message_text += "\n⏳ Ожидает оплаты..."
        elif status == "expired":
            message_text += "\n⏰ Время действия истекло. Создайте новый платеж."

        await callback.message.edit_text(message_text)
        await callback.answer()
        """

    except Exception as e:
        logger.exception(f"Error checking payment status: {e}")
        await callback.answer("Ошибка при проверке статуса", show_alert=True)


@router.callback_query(PaymentCallbackData.filter(F.action == "history"))
async def show_payment_history(callback: CallbackQuery):
    """Показать историю платежей"""
    if not callback.message:
        return

    try:
        # TODO: Реализовать получение истории через Web API
        await callback.answer(
            "🔐 Функция доступна после авторизации через /link",
            show_alert=True
        )

        # После реализации системы токенов:
        """
        access_token = await get_user_access_token(callback.from_user.id)

        if not access_token:
            await callback.answer("Требуется авторизация через /link", show_alert=True)
            return

        web_api = WebAPIClient()
        history = await web_api.get_payment_history(access_token, limit=10)

        payments = history.get("payments", [])

        if not payments:
            await callback.message.answer(
                "📊 <b>История платежей</b>\n\n"
                "У вас пока нет платежей"
            )
            await callback.answer()
            return

        history_text = "📊 <b>История платежей</b>\n\n"

        for payment in payments[:10]:
            payment_id = payment.get("payment_id")
            status = payment.get("status")
            amount = payment.get("amount_fiat")
            currency = payment.get("currency")
            created = payment.get("created_at", "")

            status_emoji = get_payment_status_emoji(status)
            status_text = get_payment_status_text(status)

            try:
                created_dt = datetime.fromisoformat(created.replace('Z', '+00:00'))
                date_text = created_dt.strftime("%d.%m.%Y %H:%M")
            except (ValueError, TypeError, AttributeError):
                date_text = created[:16] if created else "—"

            history_text += (
                f"{status_emoji} <b>{amount} {currency}</b> — {status_text}\n"
                f"   🆔 #{payment_id} • 📅 {date_text}\n\n"
            )

        await callback.message.answer(history_text)
        await callback.answer()
        """

    except Exception as e:
        logger.exception(f"Error showing payment history: {e}")
        await callback.answer("Ошибка при загрузке истории", show_alert=True)
