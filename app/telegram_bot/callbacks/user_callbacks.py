from typing import Optional
from aiogram.filters.callback_data import CallbackData

class UserCallbackData(CallbackData, prefix="user"):
    action: str
    person_id: Optional[str] = None
    query: Optional[str] = None
    search_type: Optional[str] = None
    phone: Optional[str] = None  # For dynamic entities
    email: Optional[str] = None  # For dynamic entities
    page: Optional[int] = None  # For pagination

class PaymentCallbackData(CallbackData, prefix="payment"):
    action: str  # "amount", "currency", "check_status", "history"
    amount: Optional[int] = None  # Amount in RUB
    currency: Optional[str] = None  # RUB or USD
    payment_id: Optional[int] = None  # For check_status


class QuickSearchCallbackData(CallbackData, prefix="qsearch"):
    """Callback для быстрого поиска из умного детектора"""
    search_type: str  # "phone", "email", "name"
    value: str  # Значение для поиска (телефон/email/имя)
