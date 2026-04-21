"""
Клавиатура с кнопкой отмены для FSM состояний.
"""
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton


# Клавиатура только с кнопкой отмены
cancel_button = [
    [KeyboardButton(text="❌ Отмена")]
]

cancel_kb = ReplyKeyboardMarkup(
    keyboard=cancel_button,
    resize_keyboard=True,
    one_time_keyboard=False,
    input_field_placeholder="Или нажмите Отмена"
)
