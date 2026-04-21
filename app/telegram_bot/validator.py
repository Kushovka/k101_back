import logging
from typing import Optional
import re

logger = logging.getLogger(__name__)
import re
from typing import Optional

class PhoneValidator:
    """Класс для валидации номеров телефонов"""
    
    @staticmethod
    def normalize_phone(phone: str) -> Optional[str]:
        """
        Нормализация номера телефона - поддержка международных форматов.

        Поддерживаемые форматы:
        - Российские: +79001234567, 79001234567, 89001234567, 9001234567
        - Международные: +14318307639, +380501234567, любой +XXX...
        """
        try:
            cleaned = re.sub(r'[^\d+]', '', phone.strip())

            logger.debug(f"Original: {phone}, Cleaned: {cleaned}")

            # Российские номера - нормализуем к +7
            if cleaned.startswith('+7') and len(cleaned) == 12:
                return cleaned
            elif cleaned.startswith('7') and len(cleaned) == 11:
                return '+' + cleaned
            elif cleaned.startswith('8') and len(cleaned) == 11:
                return '+7' + cleaned[1:]
            elif len(cleaned) == 10 and cleaned.startswith('9'):
                return '+7' + cleaned

            # Международные номера - уже с +
            elif cleaned.startswith('+') and len(cleaned) >= 11:
                # Любой международный номер с +
                logger.debug(f"International phone: {cleaned}")
                return cleaned

            # Международные номера без + (но точно не российские)
            elif len(cleaned) >= 10 and not cleaned.startswith(('7', '8', '9')):
                # Добавляем + если его нет
                result = '+' + cleaned if not cleaned.startswith('+') else cleaned
                logger.debug(f"International phone (added +): {result}")
                return result

            else:
                logger.debug(f"Invalid format: {cleaned}")
                return None

        except Exception as e:
            logger.error(f"Error normalizing phone {phone}: {e}")
            return None
    
    @staticmethod
    def is_valid_phone(phone: str) -> bool:
        """
        Проверка валидности номера телефона.

        Принимает российские и международные номера.
        """
        normalized = PhoneValidator.normalize_phone(phone)
        # Должен начинаться с + и иметь минимум 11 символов (+ и 10 цифр)
        return normalized is not None and normalized.startswith('+') and len(normalized) >= 11