import os
import logging
from typing import List
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
import httpx

from buttons.kb import main_kb, admin_main_kb
from db.database_manager import DatabaseManager
from services.data_service import UserDataService
from services.web_api_client import WebAPIClient
from texts.texts import welcome_text, helper_text
from states.user_states import UserStates
from callbacks.user_callbacks import UserCallbackData
from admins.admin_list import ADMINS
from handlers.is_not_blocked import is_not_blocked
from config import config


logger = logging.getLogger(__name__)
router = Router()


@router.message(Command("start"))
@is_not_blocked
async def cmd_start(message: Message, state: FSMContext, command: CommandObject = None, **kwargs):
    """Старт бота - показывает главное меню

    Умный определитель данных срабатывает автоматически при любом вводе.

    Также обрабатывает deep links для Web auth:
    - /start auth_{token} - подтверждение входа через Telegram
    """

    user_id: int | None = message.from_user.id if message and message.from_user else None

    # Check for deep link parameters
    referred_by_id: int | None = None

    if command and command.args:
        args = command.args

        # Handle auth deep link: /start auth_{token}
        if args.startswith("auth_"):
            token = args[5:]  # Remove "auth_" prefix
            await handle_auth_deep_link(message, token)
            return

        # Handle Telegram link deep link: /start link_{token}
        if args.startswith("link_"):
            token = args[5:]  # Remove "link_" prefix
            await handle_link_deep_link(message, token)
            return

        # Handle referral deep link: /start ref_{telegram_id}
        if args.startswith("ref_"):
            try:
                referred_by_id = int(args[4:])  # Remove "ref_" prefix
                # Нельзя пригласить самого себя
                if referred_by_id == user_id:
                    referred_by_id = None
                    logger.info(f"User {user_id} tried to use their own referral link")
            except ValueError:
                logger.warning(f"Invalid referral code: {args}")
                referred_by_id = None

    db_url = os.getenv("DB_URL")
    if not db_url:
        await message.answer("❌ Ошибка конфигурации сервера. Невозможно подключиться к базе данных.")
        return

    db_manager = DatabaseManager(db_url)

    await db_manager.connect()
    user_service = UserDataService(db_manager=db_manager)

    try:
        if message.from_user:
            user_telegram_id = message.from_user.id
            username = message.from_user.username
            first_name = message.from_user.first_name
            last_name = message.from_user.last_name

            # Определяем роль
            if user_id is not None and user_id in ADMINS:
                status = "admin"
                user_data, _ = await user_service.get_or_create_user(
                    user_telegram_id, username, first_name, last_name, status, referred_by=None
                )

                if user_data:
                    await message.answer(
                        f"👋 <b>С возвращением, Администратор!</b>\n\n"
                        f"👨‍💼 Ваша роль: <b>Администратор</b>"
                    )
            else:
                status = "user"
                user_data, is_new_user = await user_service.get_or_create_user(
                    user_telegram_id, username, first_name, last_name, status, referred_by=referred_by_id
                )

                if is_new_user:
                    # Send registration request to Web API for new users
                    try:
                        web_api_client = WebAPIClient()
                        reg_result = await web_api_client.create_registration_request(
                            telegram_id=user_telegram_id,
                            telegram_username=username
                        )

                        if reg_result.get("success"):
                            logger.info(
                                f"Auto-registration request created for new user: "
                                f"telegram_id={user_telegram_id}, request_id={reg_result.get('request_id')}"
                            )
                        else:
                            logger.warning(
                                f"Failed to create auto-registration request for telegram_id={user_telegram_id}"
                            )
                    except Exception as reg_error:
                        logger.error(
                            f"Error creating auto-registration request for telegram_id={user_telegram_id}: {reg_error}"
                        )

                    # Обработка реферальных бонусов
                    referral_bonus_text = ""
                    if referred_by_id:
                        try:
                            # Проверяем, существует ли пригласивший пользователь
                            inviter_data = await user_service.get_user_data(referred_by_id)
                            if inviter_data:
                                # Начисляем бонус пригласившему
                                await user_service.add_referral_bonus(
                                    referred_by_id,
                                    config.REFERRAL_BONUS_INVITER
                                )
                                # Начисляем дополнительный бонус приглашенному
                                await user_service.add_referral_bonus(
                                    user_telegram_id,
                                    config.REFERRAL_BONUS_INVITEE
                                )
                                referral_bonus_text = (
                                    f"\n🎊 <b>Реферальный бонус!</b>\n"
                                    f"Вы получили дополнительно <b>+{config.REFERRAL_BONUS_INVITEE}</b> запросов "
                                    f"по приглашению друга!\n"
                                )
                                logger.info(
                                    f"Referral bonus applied: inviter={referred_by_id} (+{config.REFERRAL_BONUS_INVITER}), "
                                    f"invitee={user_telegram_id} (+{config.REFERRAL_BONUS_INVITEE})"
                                )
                        except Exception as ref_error:
                            logger.error(f"Error processing referral bonus: {ref_error}")

                    # Получаем обновленные данные пользователя после бонусов
                    updated_user_data = await user_service.get_user_data(user_telegram_id)
                    free_requests = updated_user_data['free_requests_count'] if updated_user_data else user_data['free_requests_count']

                    await message.answer(
                        f"🎉 <b>Добро пожаловать!</b>\n\n"
                        f"🎁 Вам начислено <b>{free_requests}</b> бесплатных запросов!{referral_bonus_text}\n\n"
                        f"📝 Ваша заявка на регистрацию в Web-версии отправлена администратору.\n"
                        f"📬 Вы получите уведомление после одобрения."
                    )

        # Показываем главное меню (умный определитель сработает автоматически при вводе данных)
        await message.answer(
            "🏠 <b>Главное меню</b>\n\n"
            "Выберите действие из меню ниже или просто введите данные для поиска:\n"
            "📞 Телефон, 📧 Email или 👤 ФИО\n\n"
            "💡 Система автоматически определит тип данных",
            reply_markup=main_kb
        )

    except Exception as e:
        logger.error(f"Error in start command for user {user_id}: {e}")
        await message.answer("❌ Произошла ошибка при обработке команды.")
    finally:
        await db_manager.disconnect()


async def handle_auth_deep_link(message: Message, token: str):
    """
    Handle Web auth deep link: /start auth_{token}

    Flow:
    1. User scans QR or clicks link from Web frontend
    2. Bot receives /start auth_{token}
    3. Call Web API /telegram/auth/confirm
    4. Web API creates/finds user, generates JWT
    5. Bot shows success message
    6. Frontend polling detects auth and logs user in
    """
    if not message.from_user:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    telegram_id = message.from_user.id
    telegram_username = message.from_user.username

    try:
        web_api_client = WebAPIClient()

        result = await web_api_client.confirm_auth(
            token=token,
            telegram_id=telegram_id,
            telegram_username=telegram_username
        )

        if result.get("success"):
            created_new = result.get("created_new_user", False)
            username = result.get("username", "User")

            if created_new:
                await message.answer(
                    "✅ <b>Авторизация успешна!</b>\n\n"
                    f"🎉 Создан новый Web аккаунт: <code>{username}</code>\n\n"
                    "Теперь вы можете вернуться в браузер и продолжить работу.\n\n"
                    "💡 Ваши Telegram и Web аккаунты связаны!"
                )
            else:
                await message.answer(
                    "✅ <b>Авторизация успешна!</b>\n\n"
                    f"👤 Web аккаунт: <code>{username}</code>\n\n"
                    "Теперь вы можете вернуться в браузер и продолжить работу."
                )

            logger.info(
                f"Auth confirmed for telegram_id={telegram_id}, "
                f"web_user_id={result.get('web_user_id')}, new={created_new}"
            )
        else:
            await message.answer(
                "❌ <b>Ошибка авторизации</b>\n\n"
                "Не удалось подтвердить вход. Попробуйте снова."
            )

    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error confirming auth for telegram_id={telegram_id}: {e}")

        if e.response.status_code == 400:
            error_detail = e.response.json().get("detail", "")
            if "already" in error_detail.lower():
                await message.answer(
                    "⚠️ <b>Токен уже использован</b>\n\n"
                    "Этот токен авторизации уже был использован. "
                    "Пожалуйста, запросите новый токен в Web интерфейсе."
                )
            elif "expired" in error_detail.lower():
                await message.answer(
                    "⚠️ <b>Токен истек</b>\n\n"
                    "Время действия токена истекло. "
                    "Пожалуйста, запросите новый токен в Web интерфейсе."
                )
            else:
                await message.answer(f"❌ Ошибка: {error_detail}")
        else:
            await message.answer(
                "❌ <b>Ошибка подключения к серверу</b>\n\n"
                "Попробуйте еще раз позже."
            )

    except Exception as e:
        logger.exception(f"Error handling auth deep link for telegram_id={telegram_id}: {e}")
        await message.answer(
            "❌ <b>Произошла ошибка</b>\n\n"
            "Не удалось завершить авторизацию. Попробуйте еще раз."
        )


async def handle_link_deep_link(message: Message, token: str):
    """
    Handle Telegram account link deep link: /start link_{token}

    Flow:
    1. User generates link via POST /users/link-telegram in Web frontend
    2. Frontend shows deep link t.me/bot?start=link_{token}
    3. User clicks link, bot receives /start link_{token}
    4. Bot calls Web API /telegram/verify-link-token
    5. Web API binds telegram_id to the existing web user
    6. Bot shows success message (2FA is now enabled)
    """
    if not message.from_user:
        await message.answer("Не удалось определить пользователя.")
        return

    telegram_id = message.from_user.id
    telegram_username = message.from_user.username

    try:
        web_api_client = WebAPIClient()

        result = await web_api_client.verify_link_token(
            token=token,
            telegram_id=telegram_id,
            telegram_username=telegram_username
        )

        if result.get("success"):
            username = result.get("username", "")
            await message.answer(
                "<b>Telegram-аккаунт успешно привязан!</b>\n\n"
                f"Аккаунт: <code>{username}</code>\n\n"
                "Теперь при входе в веб-версию потребуется подтверждение через Telegram (2FA).\n\n"
                "Вы можете вернуться в браузер."
            )
            logger.info(
                f"Telegram linked: telegram_id={telegram_id}, "
                f"web_user_id={result.get('web_user_id')}, username={username}"
            )
        else:
            message_text = result.get("message", "Не удалось привязать аккаунт.")
            await message.answer(
                f"<b>Ошибка привязки</b>\n\n{message_text}"
            )

    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error verifying link token for telegram_id={telegram_id}: {e}")
        if e.response.status_code == 400:
            error_detail = e.response.json().get("detail", "")
            await message.answer(f"<b>Ошибка</b>\n\n{error_detail}")
        else:
            await message.answer(
                "<b>Ошибка подключения к серверу</b>\n\n"
                "Попробуйте ещё раз позже."
            )

    except Exception as e:
        logger.exception(f"Error handling link deep link for telegram_id={telegram_id}: {e}")
        await message.answer(
            "<b>Произошла ошибка</b>\n\n"
            "Не удалось завершить привязку. Попробуйте ещё раз."
        )


@router.message(F.text.in_(["Вернуться", "🏠 Главная", "Главная"]))
@is_not_blocked
async def cmd_go_home(message: Message, state: FSMContext, **kwargs):
    """Вернуться в главное меню (очистить состояние)"""
    await state.clear()

    await message.answer(
        "🏠 <b>Главное меню</b>\n\n"
        "Выберите действие из меню ниже или начните новый поиск",
        reply_markup=main_kb
    )

@router.message(Command("profile"))
@router.message(F.text.in_(["Личный кабинет", "👤 Личный кабинет"]))
@is_not_blocked
async def cmd_profile(message: Message, **kwargs):
    db_url = os.getenv("DB_URL")
    if not db_url:
        await message.answer("❌ Ошибка конфигурации сервера. Невозможно подключиться к базе данных.")
        return

    db_manager = DatabaseManager(db_url)

    try:
        user_data = None
        await db_manager.connect()
        user_service = UserDataService(db_manager=db_manager)

        if message and message.from_user:
            user_data = await user_service.get_user_data(message.from_user.id)

        if not user_data:
            await message.answer("❌ Ваши данные не найдены. Пожалуйста, попробуйте перезапустить бота командой /start.")
            return

        profile_text = (
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Личный кабинет</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"🆔 <b>ID:</b> <code>{user_data['user_telegram_id']}</code>\n"
            f"👤 <b>Имя:</b> {user_data.get('first_name', 'Не указано')} {user_data.get('last_name', '')}\n"
            f"📱 <b>Логин:</b> @{user_data.get('username', 'Не указан')}\n"
            f"👔 <b>Роль:</b> {user_data['role'].capitalize()}\n\n"
            f"💰 <b>Баланс:</b> <b>{user_data['balance']:.2f} RUB</b>\n"
            f"🎁 <b>Бесплатных запросов:</b> <b>{user_data['free_requests_count']}</b>\n"
            f"📅 <b>Дата регистрации:</b> {user_data['registration_date'].strftime('%Y-%m-%d %H:%M')}\n\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💡 <i>Выберите действие:</i>"
        )

        profile_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💳 Пополнить баланс", callback_data=UserCallbackData(action="deposit").pack())],
                [InlineKeyboardButton(text="📊 История запросов", callback_data="user:history_requests")],
                [InlineKeyboardButton(text="👥 Пригласить друга", callback_data="user:invite_friend")],
            ]
        )
        await message.answer(profile_text, reply_markup=profile_kb)

    except Exception as e:
        logger.error(f"Error in cmd_profile: {e}")
        await message.answer("❌ Произошла ошибка при загрузке вашего профиля. Пожалуйста, попробуйте еще раз.")

@router.callback_query(UserCallbackData.filter(F.action == "deposit"))
async def handle_deposit_callback(callback: CallbackQuery, state: FSMContext):

    if callback and callback.message:
        await callback.message.answer(
            "💳 <b>Пополнение баланса</b>\n\n"
            "Введите сумму для пополнения:\n\n"
            "📌 <b>Примеры:</b> <code>100</code>, <code>500.50</code>"
        )
        await state.set_state(UserStates.waiting_for_deposit_amount)
        await callback.answer()
    else:
        logger.info("message from user not found")


@router.callback_query(F.data == "user:history_requests")
async def handle_history_requests_callback(callback: CallbackQuery):
    """Показывает историю запросов пользователя."""
    if not callback.from_user or not callback.message:
        await callback.answer("❌ Ошибка получения данных", show_alert=True)
        return

    db_url = os.getenv("DB_URL")
    if not db_url:
        await callback.answer("❌ Ошибка конфигурации сервера", show_alert=True)
        return

    db_manager = DatabaseManager(db_url)

    try:
        await db_manager.connect()
        user_service = UserDataService(db_manager=db_manager)

        telegram_id = callback.from_user.id

        # Получаем историю запросов и общее количество
        requests = await user_service.get_user_requests(telegram_id, limit=15)
        total_count = await user_service.count_user_requests(telegram_id)

        if not requests:
            await callback.message.answer(
                "📊 <b>История запросов</b>\n\n"
                "У вас пока нет запросов.\n\n"
                "💡 Начните поиск, и ваши запросы появятся здесь!"
            )
            await callback.answer()
            return

        # Формируем сообщение с историей
        status_icons = {
            "free_success": "🎁",
            "paid_success": "💰",
            "failed_insufficient_funds": "❌",
            "failed_payment": "⚠️",
            "failed_db_error": "🔴",
            "failed_no_user": "🔴"
        }

        request_type_names = {
            "search_by_phone": "📞 Поиск по телефону",
            "search_by_email": "📧 Поиск по email",
            "search_by_name": "👤 Поиск по ФИО",
            "universal_search": "🔍 Универсальный поиск",
            "value_tracking": "🔎 Где встречается",
        }

        history_text = (
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"📊 <b>История запросов</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"📈 Всего запросов: <b>{total_count}</b>\n"
            f"📋 Показаны последние {len(requests)}\n\n"
        )

        for req in requests:
            icon = status_icons.get(req.get("status", ""), "❓")
            req_type = request_type_names.get(req.get("request_type", ""), req.get("request_type", "Неизвестный"))
            cost = req.get("request_cost", 0)
            date = req.get("request_date")

            if date:
                date_str = date.strftime("%d.%m.%Y %H:%M")
            else:
                date_str = "—"

            cost_str = f"{float(cost):.2f} RUB" if cost and float(cost) > 0 else "бесплатно"

            history_text += f"{icon} {req_type}\n"
            history_text += f"   💵 {cost_str} | 📅 {date_str}\n\n"

        history_text += "━━━━━━━━━━━━━━━━━━━"

        await callback.message.answer(history_text)
        await callback.answer()

    except Exception as e:
        logger.error(f"Error in handle_history_requests_callback: {e}")
        await callback.answer("❌ Ошибка загрузки истории", show_alert=True)
    finally:
        await db_manager.disconnect()


@router.callback_query(F.data == "user:invite_friend")
async def handle_invite_friend_callback(callback: CallbackQuery):
    """Показывает реферальную ссылку и статистику приглашений."""
    if not callback.from_user or not callback.message:
        await callback.answer("❌ Ошибка получения данных", show_alert=True)
        return

    db_url = os.getenv("DB_URL")
    if not db_url:
        await callback.answer("❌ Ошибка конфигурации сервера", show_alert=True)
        return

    db_manager = DatabaseManager(db_url)

    try:
        await db_manager.connect()
        user_service = UserDataService(db_manager=db_manager)

        telegram_id = callback.from_user.id

        # Получаем статистику рефералов
        referral_count = await user_service.count_referrals(telegram_id)

        # Формируем реферальную ссылку
        bot_username = config.BOT_USERNAME
        referral_link = f"https://t.me/{bot_username}?start=ref_{telegram_id}"

        invite_text = (
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"👥 <b>Пригласить друга</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"🎁 <b>Бонусы за приглашение:</b>\n"
            f"• Вы получите: <b>+{config.REFERRAL_BONUS_INVITER}</b> бесплатных запроса\n"
            f"• Ваш друг получит: <b>+{config.REFERRAL_BONUS_INVITEE}</b> бесплатных запроса\n\n"
            f"📊 <b>Ваша статистика:</b>\n"
            f"• Приглашено друзей: <b>{referral_count}</b>\n\n"
            f"🔗 <b>Ваша реферальная ссылка:</b>\n"
            f"<code>{referral_link}</code>\n\n"
            f"💡 <i>Поделитесь ссылкой с друзьями и получайте бонусы!</i>\n"
            f"━━━━━━━━━━━━━━━━━━━"
        )

        # Кнопка для быстрой отправки ссылки
        share_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(
                    text="📤 Поделиться ссылкой",
                    url=f"https://t.me/share/url?url={referral_link}&text=Присоединяйся! Получи бонусные запросы при регистрации 🎁"
                )],
            ]
        )

        await callback.message.answer(invite_text, reply_markup=share_kb)
        await callback.answer()

    except Exception as e:
        logger.error(f"Error in handle_invite_friend_callback: {e}")
        await callback.answer("❌ Ошибка загрузки данных", show_alert=True)
    finally:
        await db_manager.disconnect()


@router.message(UserStates.waiting_for_deposit_amount)
async def process_deposit_amount(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("❌ Пожалуйста, введите число.")
        return

    try:
        amount = float(message.text.replace(',', '.'))
        if amount <= 0:
            await message.answer("❌ Сумма пополнения должна быть положительной.")
            return
        
        db_url = os.getenv("DB_URL")
        if not db_url:
            await message.answer("❌ Ошибка конфигурации сервера. Невозможно подключиться к базе данных.")
            return

        db_manager = DatabaseManager(db_url)
        try:
            await db_manager.connect()
            user_service = UserDataService(db_manager=db_manager)

            user_id = None

            if message and message.from_user: 
                user_id = message.from_user.id

            if user_id == None:
                await message.answer("❌ Не удалось определить пользователя для обновления баланса. Пожалуйста, попробуйте еще раз.")
                return
            
            if not await user_service.update_user_balance(user_id, amount):
                await message.answer("❌ Произошла ошибка при обновлении баланса. Пожалуйста, попробуйте еще раз.")
                return

            user_data = await user_service.get_user_data(user_id)
            if user_data:
                await message.answer(
                    f"✅ <b>Баланс пополнен!</b>\n\n"
                    f"💰 Начислено: <b>{amount:.2f} RUB</b>\n"
                    f"💳 Новый баланс: <b>{user_data['balance']:.2f} RUB</b>"
                )
            else:
                await message.answer(
                    f"✅ <b>Баланс пополнен!</b>\n\n"
                    f"💰 Начислено: <b>{amount:.2f} RUB</b>"
                )

        except Exception as e:
            if message and message.from_user: 
                logger.error(f"Error processing deposit for user {message.from_user.id}: {e}")

            await message.answer("❌ Произошла ошибка при пополнении баланса. Пожалуйста, попробуйте еще раз.")

    except ValueError:
        await message.answer("❌ Неверный формат суммы. Пожалуйста, введите число (например, 100.00).")
    finally:
        await state.clear()

@router.message(Command("link"))
@is_not_blocked
async def cmd_link(message: Message, **kwargs):
    """
    Создание токена для связывания Telegram с Web аккаунтом

    Flow:
    1. User executes /link command
    2. Bot calls Web API /telegram/create-link-token
    3. Web API creates token and returns link
    4. Bot sends link to user
    5. User opens link in browser and completes linking
    """
    if not message.from_user:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    telegram_id = message.from_user.id
    telegram_username = message.from_user.username

    try:
        # Check if already linked
        web_api_client = WebAPIClient()

        try:
            status = await web_api_client.check_link_status(telegram_id)

            if status.get("linked"):
                linked_at = status.get("linked_at", "")
                await message.answer(
                    "ℹ️ <b>Ваш аккаунт уже связан</b>\n\n"
                    f"📅 Дата связывания: {linked_at[:10] if linked_at else 'неизвестно'}\n\n"
                    "💡 Если вы хотите отвязать аккаунт, обратитесь в поддержку."
                )
                return
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 404:
                raise

        # Create link token (registration request)
        result = await web_api_client.create_link_token(
            telegram_id=telegram_id,
            telegram_username=telegram_username
        )

        status_value = result.get("status")

        if status_value == "pending":
            await message.answer(
                "📝 <b>Запрос на регистрацию отправлен</b>\n\n"
                "Ваш запрос отправлен администрации на рассмотрение.\n\n"
                "⏳ После одобрения вы получите ссылку для завершения регистрации.\n\n"
                "💡 Обычно модерация занимает до 24 часов."
            )
            logger.info(f"Registration request created for telegram_id={telegram_id}")

        elif status_value == "approved":
            username = result.get("username", "")
            if username:
                # User already created account
                await message.answer(
                    "ℹ️ <b>Ваш аккаунт уже зарегистрирован</b>\n\n"
                    f"👤 Username: <code>{username}</code>\n\n"
                    "✅ Используйте /login для входа в систему или Web портал."
                )
            else:
                # Approved but not completed registration yet
                await message.answer(
                    "ℹ️ <b>Ваша заявка одобрена</b>\n\n"
                    "Проверьте предыдущие сообщения - вам была отправлена "
                    "ссылка для завершения регистрации.\n\n"
                    "Если ссылка истекла, обратитесь к администратору."
                )
            logger.info(f"Registration already approved for telegram_id={telegram_id}")

        elif status_value == "rejected":
            reason = result.get("message", "Обратитесь к администратору")
            await message.answer(
                "❌ <b>Ваш запрос был отклонен</b>\n\n"
                f"{reason}"
            )
            logger.info(f"Registration rejected for telegram_id={telegram_id}")

        else:
            await message.answer(
                "❌ <b>Неизвестный статус</b>\n\n"
                "Обратитесь к администратору."
            )
            logger.error(f"Unknown status for telegram_id={telegram_id}: {status_value}")

    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error creating link token for telegram_id={telegram_id}: {e}")

        if e.response.status_code == 400:
            error_detail = e.response.json().get("detail", "")
            await message.answer(f"❌ Ошибка: {error_detail}")
        else:
            await message.answer(
                "❌ <b>Ошибка подключения к серверу</b>\n\n"
                "Попробуйте еще раз позже."
            )

    except Exception as e:
        logger.exception(f"Error creating link token for telegram_id={telegram_id}: {e}")
        await message.answer(
            "❌ <b>Произошла ошибка</b>\n\n"
            "Не удалось создать ссылку для связывания. Попробуйте еще раз."
        )


@router.message(Command("info"))
@router.message(F.text == "ℹ️ Помощь")
async def cmd_info(message: Message):
    """Информация о боте и помощь"""
    await message.answer(helper_text)


# ============================================================================
# Telegram V2 Integration - Registration Flow
# ============================================================================

@router.message(Command("register"))
@is_not_blocked
async def cmd_register(message: Message, **kwargs):
    """
    Telegram V2: Request registration (admin moderation required)

    Flow:
    1. User executes /register command
    2. Bot creates registration_request in web_api DB
    3. Admin sees request in Admin Panel
    4. Admin approves/rejects
    5. Bot notifies user about decision
    """
    if not message.from_user:
        await message.answer("❌ Не удалось определить пользователя.")
        return

    telegram_id = message.from_user.id
    telegram_username = message.from_user.username

    try:
        web_api_client = WebAPIClient()

        # Check if already registered or pending
        try:
            # TODO: Добавить метод в WebAPIClient для проверки статуса регистрации
            # status = await web_api_client.check_registration_status(telegram_id)
            pass
        except Exception:
            pass

        # Create registration request
        result = await web_api_client.create_registration_request(
            telegram_id=telegram_id,
            telegram_username=telegram_username
        )

        if result.get("success"):
            request_id = result.get("request_id")
            status = result.get("status", "pending")

            if status == "approved":
                # Already approved (edge case)
                await message.answer(
                    "✅ <b>Вы уже зарегистрированы!</b>\n\n"
                    "Ваш запрос был одобрен ранее.\n\n"
                    "💡 Используйте команду /link для связывания с Web аккаунтом."
                )
            elif status == "pending":
                await message.answer(
                    "📝 <b>Запрос на регистрацию отправлен</b>\n\n"
                    f"🆔 ID запроса: <code>{request_id}</code>\n\n"
                    "⏳ Ваш запрос ожидает проверки администратором.\n\n"
                    "📬 Вы получите уведомление, когда администратор "
                    "одобрит или отклонит ваш запрос.\n\n"
                    "💡 Обычно проверка занимает несколько часов."
                )
            elif status == "rejected":
                # Previously rejected
                rejection_reason = result.get("rejection_reason")
                msg = (
                    "❌ <b>Ваш предыдущий запрос был отклонен</b>\n\n"
                )
                if rejection_reason:
                    msg += f"📝 Причина: {rejection_reason}\n\n"
                msg += "💡 Обратитесь к администратору для уточнения деталей."

                await message.answer(msg)

            logger.info(
                f"Registration request created: telegram_id={telegram_id}, "
                f"request_id={request_id}, status={status}"
            )
        else:
            await message.answer(
                "❌ <b>Ошибка создания запроса</b>\n\n"
                "Не удалось создать запрос на регистрацию. "
                "Попробуйте еще раз позже."
            )

    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error creating registration request for telegram_id={telegram_id}: {e}")

        if e.response.status_code == 400:
            error_detail = e.response.json().get("detail", "")
            if "already exists" in error_detail.lower():
                await message.answer(
                    "ℹ️ <b>Запрос уже существует</b>\n\n"
                    "Вы уже отправили запрос на регистрацию.\n"
                    "Ожидайте решения администратора.\n\n"
                    "💡 Используйте /profile для проверки статуса."
                )
            else:
                await message.answer(f"❌ Ошибка: {error_detail}")
        else:
            await message.answer(
                "❌ <b>Ошибка подключения к серверу</b>\n\n"
                "Попробуйте еще раз позже."
            )

    except Exception as e:
        logger.exception(f"Error creating registration request for telegram_id={telegram_id}: {e}")
        await message.answer(
            "❌ <b>Произошла ошибка</b>\n\n"
            "Не удалось создать запрос на регистрацию. Попробуйте еще раз."
        )


# ============================================================================
# Password Setup Handler (triggered after registration approval)
# ============================================================================

@router.message(UserStates.waiting_for_password_setup)
async def process_password_setup(message: Message, state: FSMContext):
    """
    Handle password setup after registration approval.

    This handler is triggered when user is in waiting_for_password_setup state
    (set by internal_api.py notification endpoint when admin approves registration).
    """
    if not message.text:
        await message.answer("❌ Пожалуйста, введите пароль в текстовом формате.")
        return

    if not message.from_user:
        await message.answer("❌ Не удалось определить пользователя.")
        await state.clear()
        return

    password = message.text.strip()
    telegram_id = message.from_user.id

    # Validate password
    if len(password) < 8:
        await message.answer(
            "❌ <b>Пароль слишком короткий</b>\n\n"
            "Пароль должен содержать минимум 8 символов.\n\n"
            "Попробуйте еще раз:"
        )
        return

    if len(password) > 100:
        await message.answer(
            "❌ <b>Пароль слишком длинный</b>\n\n"
            "Максимальная длина пароля: 100 символов.\n\n"
            "Попробуйте еще раз:"
        )
        return

    # Delete user's message with password for security
    try:
        await message.delete()
    except Exception as e:
        logger.warning(f"Could not delete password message for telegram_id={telegram_id}: {e}")

    try:
        web_api_client = WebAPIClient()

        # Call Web API to set password
        result = await web_api_client.setup_password(
            telegram_id=telegram_id,
            password=password
        )

        if result.get("success"):
            username = result.get("username", "неизвестно")

            await message.answer(
                "✅ <b>Пароль успешно установлен!</b>\n\n"
                f"👤 Ваш логин: <code>{username}</code>\n"
                f"🔐 Пароль: <i>(скрыт для безопасности)</i>\n\n"
                "🌐 <b>Теперь вы можете войти в Web-версию:</b>\n"
                "1. Откройте сайт в браузере\n"
                "2. Введите логин и пароль\n"
                "3. Подтвердите вход через код в Telegram (2FA)\n\n"
                "💡 Сохраните ваш логин и пароль в надежном месте!"
            )

            logger.info(
                f"Password setup successful for telegram_id={telegram_id}, username={username}"
            )

            # Clear state
            await state.clear()

        else:
            await message.answer(
                "❌ <b>Ошибка установки пароля</b>\n\n"
                "Не удалось установить пароль. Попробуйте еще раз позже.\n\n"
                "💡 Если проблема сохраняется, обратитесь к администратору."
            )

    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error setting password for telegram_id={telegram_id}: {e}")

        if e.response.status_code == 400:
            error_detail = e.response.json().get("detail", "")
            await message.answer(f"❌ Ошибка: {error_detail}")
        elif e.response.status_code == 404:
            await message.answer(
                "❌ <b>Пользователь не найден</b>\n\n"
                "Ваша регистрация не найдена в системе.\n\n"
                "💡 Возможно, ваш запрос еще не был одобрен администратором."
            )
        else:
            await message.answer(
                "❌ <b>Ошибка подключения к серверу</b>\n\n"
                "Попробуйте еще раз позже."
            )

        await state.clear()

    except Exception as e:
        logger.exception(f"Error setting password for telegram_id={telegram_id}: {e}")
        await message.answer(
            "❌ <b>Произошла ошибка</b>\n\n"
            "Не удалось установить пароль. Попробуйте еще раз позже."
        )

        await state.clear()
