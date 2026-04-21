from aiogram.types import KeyboardButton, ReplyKeyboardMarkup, InlineKeyboardMarkup, InlineKeyboardButton
from callbacks.admin_callbacks import AdminCallbackData

from buttons.admin.admin_sections import admins_sections
from callbacks.admin_callbacks import AdminCallbackData

# Новое главное меню (чище и проще)
main_buttons = [
    [
        KeyboardButton(text="🔍 Поиск"),
    ],
    [
        KeyboardButton(text="👤 Личный кабинет"),
        KeyboardButton(text="💰 Пополнить баланс"),
    ],
    [
        KeyboardButton(text="📝 Написать обращение"),
        KeyboardButton(text="ℹ️ Помощь"),
    ],
]

main_kb = ReplyKeyboardMarkup(
    keyboard=main_buttons,
    resize_keyboard=True,
    one_time_keyboard=False,  # Не скрывать после использования
    input_field_placeholder="Выберите действие"
)

# Меню поиска (открывается по кнопке "🔍 Поиск")
# Теперь используется универсальный поиск с автоопределением типа данных
search_menu_buttons = [
    [
        KeyboardButton(text="🔍 Начать поиск"),
    ],
    [
        KeyboardButton(text="🔎 Где встречается?"),
        KeyboardButton(text="🔥 Подозрительные значения"),
    ],
    [
        KeyboardButton(text="⬅️ Назад к главному меню"),
    ],
]

search_menu_kb = ReplyKeyboardMarkup(
    keyboard=search_menu_buttons,
    resize_keyboard=True,
    one_time_keyboard=False,
    input_field_placeholder="Введите телефон, email или ФИО"
)

# Главное меню для админов
admin_main_buttons = [
    [
        KeyboardButton(text="🔍 Поиск"),
    ],
    [
        KeyboardButton(text="👤 Личный кабинет"),
        KeyboardButton(text="💰 Пополнить баланс"),
    ],
    [
        KeyboardButton(text="📝 Написать обращение"),
        KeyboardButton(text="ℹ️ Помощь"),
    ],
    [
        KeyboardButton(text="👨‍💼 Админ-панель"),
    ],
]

admin_main_kb = ReplyKeyboardMarkup(
    keyboard=admin_main_buttons,
    resize_keyboard=True,
    one_time_keyboard=False,
    input_field_placeholder="Выберите действие"
)

# Меню поиска для админов (то же самое)
admin_search_menu_kb = search_menu_kb

admin_panel_buttons = [
    [
        KeyboardButton(text="👤 Пользователи"),
        KeyboardButton(text="💰 Финансы"),
        KeyboardButton(text="📊 Статистика")
    ],
    [
        KeyboardButton(text="🛠 Техническое"),
        KeyboardButton(text="⬅️ Назад")

    ],
]

admin_panel_kb = ReplyKeyboardMarkup(
    keyboard=admin_panel_buttons,
    resize_keyboard=True,
    one_time_keyboard=True, 
    input_field_placeholder="Выберите действие"
)



def make_admin_inline_kb(section: str) -> InlineKeyboardMarkup:
    buttons = []
    for text, action in admins_sections.get(section, []):
        buttons.append([
            InlineKeyboardButton(
                text=text,
                callback_data=AdminCallbackData(section=section, action=action).pack()
            )
        ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


from callbacks.admin_callbacks import AdminBlockCallback
def block_user_kb(username: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить",
                    callback_data=AdminBlockCallback(username=username, action="confirm").pack()
                ),
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data=AdminBlockCallback(username=username, action="cancel").pack()
                )
            ]
        ]
    )