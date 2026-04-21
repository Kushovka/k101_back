from aiogram.fsm.state import State, StatesGroup

class UserStates(StatesGroup):
    waiting_for_phone = State()
    waiting_for_name = State()
    waiting_for_email = State()
    waiting_for_universal_search = State()  # Универсальный поиск с автоопределением типа
    waiting_for_value_tracking = State()  # Отслеживание где встречается значение
    waiting_for_deposit_amount = State()  # Старое состояние для mock пополнения
    waiting_for_custom_payment_amount = State()  # Новое: ввод произвольной суммы для CryptoCloud

    # Telegram V2 Integration - Password Setup
    waiting_for_password_setup = State()  # Установка пароля после одобрения регистрации
