"""
Валидация входных данных от пользователей для защиты от атак.
"""
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class InputValidator:
    """Валидатор для пользовательских входных данных"""

    # Константы для ограничений
    MAX_NAME_LENGTH = 200
    MAX_PHONE_LENGTH = 30
    MAX_MESSAGE_LENGTH = 1000
    MIN_NAME_WORDS = 2
    MAX_NAME_WORDS = 10

    @staticmethod
    def validate_name(name: str) -> tuple[bool, Optional[str]]:
        """
        Валидирует имя для поиска.

        Returns:
            (is_valid, error_message)
        """
        if not name or not name.strip():
            return False, "Имя не может быть пустым"

        name = name.strip()

        if len(name) > InputValidator.MAX_NAME_LENGTH:
            return False, f"Имя слишком длинное (максимум {InputValidator.MAX_NAME_LENGTH} символов)"

        words = name.split()

        if len(words) < InputValidator.MIN_NAME_WORDS:
            return False, "Введите минимум имя и фамилию"

        if len(words) > InputValidator.MAX_NAME_WORDS:
            return False, f"Слишком много слов (максимум {InputValidator.MAX_NAME_WORDS})"

        # Проверка на подозрительные символы (SQL injection попытки)
        suspicious_patterns = ["'", '"', ";", "--", "/*", "*/", "DROP", "DELETE", "INSERT", "UPDATE", "SELECT"]
        for pattern in suspicious_patterns:
            if pattern.lower() in name.lower():
                logger.warning(f"Suspicious pattern detected in name: {pattern}")
                return False, "Недопустимые символы в имени"

        return True, None

    @staticmethod
    def validate_phone_input(phone: str) -> tuple[bool, Optional[str]]:
        """
        Валидирует телефон перед отправкой на обработку.

        Returns:
            (is_valid, error_message)
        """
        if not phone or not phone.strip():
            return False, "Номер телефона не может быть пустым"

        phone = phone.strip()

        if len(phone) > InputValidator.MAX_PHONE_LENGTH:
            return False, f"Номер слишком длинный (максимум {InputValidator.MAX_PHONE_LENGTH} символов)"

        # Разрешены только цифры, +, -, (, ), пробелы
        allowed_chars = set("0123456789+-() ")
        if not all(c in allowed_chars for c in phone):
            return False, "Номер содержит недопустимые символы"

        # Минимум должно быть 7 цифр
        digits_only = ''.join(c for c in phone if c.isdigit())
        if len(digits_only) < 7:
            return False, "Слишком короткий номер (минимум 7 цифр)"

        return True, None

    @staticmethod
    def validate_snils_input(snils: str) -> tuple[bool, Optional[str]]:
        """
        Валидирует СНИЛС.

        Returns:
            (is_valid, error_message)
        """
        if not snils or not snils.strip():
            return False, "СНИЛС не может быть пустым"

        digits = ''.join(c for c in snils if c.isdigit())
        if len(digits) != 11:
            return False, "СНИЛС должен содержать 11 цифр"

        return True, None

    @staticmethod
    def validate_ipn_input(ipn: str) -> tuple[bool, Optional[str]]:
        """
        Валидирует ИНН.

        Returns:
            (is_valid, error_message)
        """
        if not ipn or not ipn.strip():
            return False, "ИНН не может быть пустым"

        digits = ''.join(c for c in ipn if c.isdigit())
        if len(digits) not in (10, 12):
            return False, "ИНН должен содержать 10 или 12 цифр"

        return True, None

    @staticmethod
    def validate_text_message(text: str) -> tuple[bool, Optional[str]]:
        """
        Валидирует произвольное текстовое сообщение.

        Returns:
            (is_valid, error_message)
        """
        if not text:
            return True, None  # Пустое сообщение допустимо

        if len(text) > InputValidator.MAX_MESSAGE_LENGTH:
            return False, f"Сообщение слишком длинное (максимум {InputValidator.MAX_MESSAGE_LENGTH} символов)"

        return True, None

    @staticmethod
    def sanitize_text(text: str) -> str:
        """
        Очищает текст от потенциально опасных символов.

        Returns:
            Очищенный текст
        """
        if not text:
            return ""

        # Удаляем потенциально опасные символы
        dangerous_chars = ["\x00", "\r"]  # NULL byte, carriage return
        for char in dangerous_chars:
            text = text.replace(char, "")

        return text.strip()
