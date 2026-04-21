from typing import Optional
from aiogram.filters.callback_data import CallbackData

class AdminCallbackData(CallbackData, prefix="admin"):
    action: str
    section: str

class AdminBlockCallback(CallbackData, prefix="admin_block"):
    username: str
    action: str  # 'confirm' или 'cancel'