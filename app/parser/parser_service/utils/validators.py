import re
import os
import pandas as pd
from typing import Optional, Dict
from functools import lru_cache
from datetime import datetime
import logging
import phonenumbers

logger = logging.getLogger(__name__)

# Настраиваемый список регионов для валидации телефонов
_PHONE_VALIDATION_REGIONS = [
    r.strip() for r in
    os.getenv("PHONE_VALIDATION_REGIONS", "RU,KZ,BY,UA").split(",")
    if r.strip()
]

# ОПТИМИЗАЦИЯ: Глобальный LRU кеш для валидации телефонов
# Кешируем до 50000 уникальных номеров (экономит ~28% времени парсинга)
@lru_cache(maxsize=50000)
def _cached_validate_phone(phone_str: str) -> Optional[str]:
    """
    Кешированная валидация телефона.
    Вынесена в глобальную функцию для работы с lru_cache.
    """
    if not phone_str or phone_str.strip() == '':
        return None

    # Отсекаем форматированный СНИЛС (XXX-XXX-XXX XX) — не телефон
    if re.match(r'^\d{3}-\d{3}-\d{3}\s\d{2}$', phone_str.strip()):
        return None

    # Убираем все символы кроме цифр и +
    cleaned = re.sub(r'[^\d+]', '', phone_str)
    has_plus = cleaned.startswith('+')
    digits = cleaned.replace('+', '')

    if not digits:
        return None

    # БЫСТРЫЙ ПУТЬ: Российские номера (80%+ случаев)
    if len(digits) == 11 and digits.startswith('8'):
        # Отсекаем сырой СНИЛС (11 цифр, начинается с 8, контрольная сумма совпадает)
        if DataValidator._snils_checksum_valid(digits):
            return None
        return '+7' + digits[1:]
    elif len(digits) == 11 and digits.startswith('7'):
        # Отсекаем сырой СНИЛС (11 цифр, начинается с 7, контрольная сумма совпадает)
        if DataValidator._snils_checksum_valid(digits):
            return None
        return '+' + digits
    elif len(digits) == 10 and digits.startswith('9'):
        return '+7' + digits

    # Для международных номеров используем phonenumbers
    if 7 <= len(digits) <= 13:
        try:
            if has_plus:
                parsed = phonenumbers.parse('+' + digits, None)
                if phonenumbers.is_valid_number(parsed):
                    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)

            # Пробуем настроенные регионы
            for region in _PHONE_VALIDATION_REGIONS:
                try:
                    parsed = phonenumbers.parse('+' + digits, region)
                    if phonenumbers.is_valid_number(parsed):
                        return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
                except Exception:
                    continue
        except Exception:
            pass

        logger.debug(f"Phone number failed all region checks: {phone_str}")

    return None


class DataValidator:
    def __init__(self):
        self.email_regex = re.compile(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')
        # Более гибкий regex для поиска email в любой строке
        self.email_pattern = re.compile(r'\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b')
        self.name_regex = re.compile(r'^[a-zA-Zа-яА-ЯёЁ\s\-]+$')
        # ОПТИМИЗАЦИЯ: Локальный кеш для email валидации
        self._email_cache: Dict[str, Optional[str]] = {}
    
    def validate_email(self, email: str) -> Optional[str]:
        """
        Валидация email с мягкой проверкой.
        Строгая проверка: полный формат с TLD
        Мягкая проверка: хотя бы есть @ и домен (без пробелов)

        ОПТИМИЗИРОВАНО: Использует локальный кеш для ускорения повторных вызовов.
        """
        if pd.isna(email):
            return None

        email_str = str(email).strip().lower()

        # ОПТИМИЗАЦИЯ: Проверяем кеш
        if email_str in self._email_cache:
            return self._email_cache[email_str]

        result = None

        # Проверка на пробелы, запятые, двойные @
        if ' ' not in email_str and ',' not in email_str and '@@' not in email_str:
            # Строгая валидация (предпочтительная)
            if self.email_regex.match(email_str):
                result = email_str
            # Мягкая валидация: хотя бы есть @ и домен
            elif '@' in email_str:
                parts = email_str.split('@')
                # Проверяем: ровно 2 части, обе непустые, домен не начинается с точки
                if len(parts) == 2 and parts[0] and parts[1] and not parts[1].startswith('.'):
                    result = email_str

        # ОПТИМИЗАЦИЯ: Сохраняем в кеш (ограничиваем размер кеша)
        if len(self._email_cache) < 50000:
            self._email_cache[email_str] = result

        return result

    def extract_email_from_text(self, text: str) -> Optional[str]:
        """Извлекает email из любого текста (например, из additional_data полей)"""
        if pd.isna(text):
            return None

        text_str = str(text).strip()
        match = self.email_pattern.search(text_str)
        if match:
            return match.group(0).lower()
        return None

    def extract_email_from_dict(self, data_dict: dict) -> Optional[str]:
        """
        Ищет email в словаре дополнительных данных.
        Проверяет значения ТОЛЬКО под email-подобными ключами — не сканирует все значения
        подряд, чтобы не вытаскивать email из адресов, комментариев и других полей.
        """
        if not data_dict:
            return None

        # Ключи, под которыми хранится email
        email_keys = {
            'майл', 'email', 'e-mail', 'e_mail', 'mail', 'почта', 'е-майл',
            'эл.почта', 'эл почта', 'электронная почта', 'электронный адрес',
            'email address', 'emailaddress'
        }

        for key, value in data_dict.items():
            if pd.isna(value):
                continue

            key_lower = str(key).lower().strip()
            value_str = str(value).strip()

            # Сканируем ТОЛЬКО значения под email-ключами
            if key_lower in email_keys or any(k in key_lower for k in ('mail', 'email', 'почт')):
                email = self.validate_email(value_str)
                if email:
                    return email
                # Если не прошло строгую валидацию — пробуем извлечь по паттерну
                email = self.extract_email_from_text(value_str)
                if email:
                    return email

        return None
    
    def validate_phone(self, phone: str) -> Optional[str]:
        """
        Валидация и нормализация телефона.
        Поддерживает российские и международные номера.

        ОПТИМИЗИРОВАНО: Использует глобальный LRU кеш для ускорения повторных вызовов.
        Кеш экономит ~28% времени парсинга на больших файлах.
        """
        if pd.isna(phone):
            return None

        phone_str = str(phone).strip()
        if not phone_str:
            return None

        # ОПТИМИЗАЦИЯ: Используем кешированную функцию
        return _cached_validate_phone(phone_str)
    
    def validate_age(self, age) -> Optional[int]:
        """Валидация возраста"""
        if pd.isna(age):
            return None
        
        try:
            age_int = int(float(age))
            if 1 <= age_int <= 120:
                return age_int
        except (ValueError, TypeError):
            pass
        
        return None
    
    def validate_gender(self, gender: str) -> Optional[str]:
        """Улучшенная валидация пола с учетом разных форматов"""
        if pd.isna(gender):
            return None

        gender_str = str(gender).lower().strip()

        # Русские варианты
        if gender_str in ['м', 'муж', 'мужской', 'male', 'm']:
            return 'male'
        elif gender_str in ['ж', 'жен', 'женский', 'female', 'f']:
            return 'female'

        # Попытка извлечь из текста
        if 'муж' in gender_str:
            return 'male'
        elif 'жен' in gender_str:
            return 'female'

        return None

    @staticmethod
    def _snils_checksum_valid(digits: str) -> bool:
        """
        Проверяет контрольное число СНИЛС (11 цифр).
        Первые 9 цифр — номер, последние 2 — контрольное число.
        """
        if len(digits) != 11 or not digits.isdigit():
            return False

        # Номера <= 001-001-998 подлежат проверке
        number_part = int(digits[:9])
        if number_part <= 1001998:
            return True  # для малых номеров контрольная сумма не проверяется

        checksum = 0
        for i in range(9):
            checksum += int(digits[i]) * (9 - i)

        control = int(digits[9:11])

        if checksum < 100:
            return control == checksum
        elif checksum == 100 or checksum == 101:
            return control == 0
        else:
            remainder = checksum % 101
            if remainder == 100:
                remainder = 0
            return control == remainder

    def validate_snils(self, snils, require_checksum: bool = False) -> Optional[str]:
        """
        Валидация СНИЛС.
        Если require_checksum=True, для голых 11-значных чисел проверяет контрольное число,
        чтобы отличить СНИЛС от телефонных номеров.
        """
        if pd.isna(snils):
            return None

        snils_str = str(snils).strip()
        # Убираем все символы кроме цифр
        digits = re.sub(r'\D', '', snils_str)

        # СНИЛС должен содержать 11 цифр
        if len(digits) == 11:
            if require_checksum and not self._snils_checksum_valid(digits):
                return None
            # Форматируем как XXX-XXX-XXX YY
            return f"{digits[:3]}-{digits[3:6]}-{digits[6:9]} {digits[9:]}"

        return None

    def validate_ipn(self, ipn) -> Optional[str]:
        """Валидация ИНН (ИПН)"""
        if pd.isna(ipn):
            return None

        ipn_str = str(ipn).strip()
        # Убираем все символы кроме цифр
        digits = re.sub(r'\D', '', ipn_str)

        # ИНН может быть 10 или 12 цифр
        if len(digits) in [10, 12]:
            return digits

        # Возвращаем как есть, если формат не подходит
        return ipn_str if ipn_str else None

    def validate_passport(self, value) -> Optional[str]:
        """
        Валидация паспорта РФ (серия + номер).
        Поддерживает форматы:
          - '4510 123456' → '4510 123456'
          - '4510123456'  → '4510 123456' (10 цифр без пробела)
        """
        if pd.isna(value):
            return None

        raw = str(value).strip()
        if not raw:
            return None

        # Убираем лишние символы кроме цифр
        digits_only = re.sub(r'\D', '', raw)

        if len(digits_only) == 10:
            return f"{digits_only[:4]} {digits_only[4:]}"

        # Уже в правильном формате с пробелом
        match = re.match(r'^(\d{4})\s+(\d{6})$', raw)
        if match:
            return f"{match.group(1)} {match.group(2)}"

        return None

    def validate_driver_license(self, value) -> Optional[str]:
        """
        Валидация водительского удостоверения.
        Поддерживает форматы:
          - Новый (с 2011): 2 цифры + 2 буквы (кириллица) + 6 цифр, напр. '77 ВВ 123456'
          - Старый: 4 цифры + 6 цифр, напр. '77 99 123456'
        Нормализует к виду без пробелов и спецсимволов.
        """
        if pd.isna(value):
            return None

        raw = str(value).strip()
        if not raw:
            return None

        # Убираем пробелы и дефисы для нормализации
        cleaned = re.sub(r'[\s\-]', '', raw)

        # Новый формат: 2 цифры + 2 кириллических буквы + 6 цифр (10 символов)
        if re.match(r'^\d{2}[А-ЯЁа-яё]{2}\d{6}$', cleaned):
            return cleaned.upper()

        # Старый формат: 4 цифры + 6 цифр = 10 цифр
        if re.match(r'^\d{10}$', cleaned):
            return cleaned

        # Допускаем латинские буквы (транслитерация)
        if re.match(r'^\d{2}[A-Za-z]{2}\d{6}$', cleaned):
            return cleaned.upper()

        return None

    @staticmethod
    def _try_parse_date(date_str: str, fmt: str) -> Optional[datetime]:
        """Пытается распарсить дату по формату с проверкой диапазона года."""
        try:
            dt = datetime.strptime(date_str, fmt)
            current_year = datetime.now().year
            if 1900 <= dt.year <= current_year:
                return dt
        except ValueError:
            pass
        return None

    def validate_license_plate(self, value: str) -> Optional[str]:
        """Валидация гос. номера автомобиля — форматы СНГ (RU/UA/KZ/BY/AM/AZ/MD/UZ/KG)"""
        if pd.isna(value):
            return None
        cleaned = re.sub(r'[\s\-]', '', str(value)).upper()
        _cis = re.compile(
            r'^(?:'
            r'[А-ЯA-Z]\d{3}[А-ЯA-Z]{2}\d{2,3}'  # RU/KG: А000АА77
            r'|[А-ЯA-Z]{2}\d{4}[А-ЯA-Z]{2}'       # UA: АА0000АА
            r'|\d{3}[A-Z]{2,3}\d{2}'               # KZ: 777ABC02
            r'|\d{4}[А-ЯA-Z]{2}\d'                 # BY: 1234АА7
            r'|\d{2}[А-ЯA-Z]{2}\d{3}'             # AM: 00АА000
            r'|[А-ЯA-Z]{2}\d{3}[А-ЯA-Z]{2}'       # MD: АА000АА
            r'|\d{2}[A-Z]{2}\d{3}'                 # AZ: 10AA000
            r'|\d{2}[A-Z]\d{3}[A-Z]{2}'            # UZ: 01A123AA
            r')$'
        )
        return cleaned if _cis.match(cleaned) else None

    def validate_vin(self, value: str) -> Optional[str]:
        """Валидация VIN-кода автомобиля (17 символов A-Z0-9, без I, O, Q)"""
        if pd.isna(value):
            return None
        cleaned = re.sub(r'\s', '', str(value)).upper()
        if re.match(r'^[A-HJ-NPR-Z0-9]{17}$', cleaned):
            return cleaned
        return None

    def validate_ogrn(self, value: str) -> Optional[str]:
        """Валидация ОГРН (13 цифр для юрлиц, 15 для ИП)"""
        if pd.isna(value):
            return None
        digits = re.sub(r'\D', '', str(value))
        return digits if len(digits) in (13, 15) else None

    def validate_kpp(self, value: str) -> Optional[str]:
        """Валидация КПП (9 цифр)"""
        if pd.isna(value):
            return None
        digits = re.sub(r'\D', '', str(value))
        return digits if len(digits) == 9 else None

    def validate_inn_company(self, value: str) -> Optional[str]:
        """Валидация ИНН юрлица (10 цифр; 12 цифр — физлицо, уже есть в validate_ipn)"""
        if pd.isna(value):
            return None
        digits = re.sub(r'\D', '', str(value))
        return digits if len(digits) == 10 else None

    def validate_birthday(self, birthday) -> Optional[str]:
        """
        Валидация даты рождения.
        Парсит через datetime.strptime, проверяет диапазон года (1900 — текущий),
        нормализует вывод к YYYY-MM-DD.
        Поддерживает datetime с временем и миллисекундами (1961-07-04 00:00:00.000).
        Для слэш-дат: пробует DD/MM/YYYY, затем MM/DD/YYYY.
        """
        if pd.isna(birthday):
            return None

        birthday_str = str(birthday).strip()
        if not birthday_str:
            return None

        # Если это уже datetime формат pandas
        if isinstance(birthday, pd.Timestamp):
            return birthday.strftime('%Y-%m-%d')

        # Предварительная очистка: отсекаем время из datetime строк
        # Обрабатывает: "1961-07-04 00:00:00.000", "1961-07-04 00:00:00", "1961-07-04T00:00:00"
        cleaned = re.sub(r'[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?$', '', birthday_str)
        # Обрабатывает: "04.07.1961 00:00:00", "04/07/1961 00:00:00"
        cleaned = re.sub(r'\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?$', '', cleaned)

        # Попытки парсинга в порядке приоритета
        # YYYY-MM-DD
        dt = self._try_parse_date(cleaned, '%Y-%m-%d')
        if dt:
            return dt.strftime('%Y-%m-%d')

        # DD.MM.YYYY
        dt = self._try_parse_date(cleaned, '%d.%m.%Y')
        if dt:
            return dt.strftime('%Y-%m-%d')

        # DD-MM-YYYY
        dt = self._try_parse_date(cleaned, '%d-%m-%Y')
        if dt:
            return dt.strftime('%Y-%m-%d')

        # Слэш-даты: DD/MM/YYYY first, then MM/DD/YYYY fallback
        dt = self._try_parse_date(cleaned, '%d/%m/%Y')
        if dt:
            return dt.strftime('%Y-%m-%d')

        dt = self._try_parse_date(cleaned, '%m/%d/%Y')
        if dt:
            return dt.strftime('%Y-%m-%d')

        return None