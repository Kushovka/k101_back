"""
Умный детектор данных для поиска в сообщениях пользователя.
Определяет телефон, email, ФИО в произвольном тексте.
"""
import re
import logging
from dataclasses import dataclass
from typing import Optional, List

logger = logging.getLogger(__name__)


@dataclass
class DetectedData:
    """Результат детекции данных в сообщении"""
    phones: List[str]
    emails: List[str]
    names: List[str]
    addresses: List[str] = None
    snils: Optional[str] = None
    ipn: Optional[str] = None

    def __post_init__(self):
        if self.addresses is None:
            self.addresses = []

    @property
    def has_data(self) -> bool:
        """Есть ли хоть какие-то данные для поиска"""
        return bool(self.phones or self.emails or self.names or self.addresses or self.snils or self.ipn)

    @property
    def total_count(self) -> int:
        """Общее количество найденных элементов"""
        return len(self.phones) + len(self.emails) + len(self.names) + len(self.addresses) + (1 if self.snils else 0) + (1 if self.ipn else 0)


class SmartInputDetector:
    """Детектор данных для поиска в произвольном тексте"""

    # Email паттерн
    EMAIL_PATTERN = re.compile(
        r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}',
        re.IGNORECASE
    )

    # Телефонные паттерны (более гибкие для детекции в тексте)
    PHONE_PATTERNS = [
        # +7 (900) 123-45-67, +79001234567
        re.compile(r'\+7\s*[\(\s]*\d{3}[\)\s]*[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}'),
        # 8 (900) 123-45-67, 89001234567
        re.compile(r'8\s*[\(\s]*\d{3}[\)\s]*[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}'),
        # 7 900 123 45 67 (без плюса)
        re.compile(r'(?<![0-9])7\s*\d{3}\s*\d{3}\s*\d{2}\s*\d{2}(?![0-9])'),
        # Международные номера +XXX...
        re.compile(r'\+\d{1,3}\s*[\(\s]*\d{2,4}[\)\s]*[\s\-]?\d{2,4}[\s\-]?\d{2,4}[\s\-]?\d{0,4}'),
    ]

    # Паттерн для ФИО (кириллица, 2-4 слова с заглавной буквы)
    # Иванов Иван, Иванов Иван Иванович, Иванова-Петрова Мария
    NAME_PATTERN = re.compile(
        r'(?:^|(?<=\s))([А-ЯЁA-Z][а-яёa-z]+(?:-[А-ЯЁA-Z][а-яёa-z]+)?)\s+'
        r'([А-ЯЁA-Z][а-яёa-z]+)(?:\s+([А-ЯЁA-Z][а-яёa-z]+))?(?:\s+([А-ЯЁA-Z][а-яёa-z]+))?(?=\s|$|[,.])',
        re.UNICODE
    )

    # Слова, которые НЕ являются именами (для фильтрации false positives)
    NON_NAME_WORDS = {
        'привет', 'здравствуйте', 'добрый', 'день', 'вечер', 'утро',
        'спасибо', 'пожалуйста', 'помогите', 'подскажите', 'найти',
        'поиск', 'искать', 'хочу', 'нужно', 'можно', 'помощь',
        'информация', 'данные', 'человек', 'найден', 'результат',
        'ошибка', 'проблема', 'вопрос', 'ответ', 'баланс', 'оплата',
        'hello', 'hi', 'help', 'search', 'find', 'please', 'thanks',
    }

    # Паттерны для адресов (город + улица + дом)
    ADDRESS_PATTERNS = [
        # г. Москва, ул. Ленина, д. 1  /  г Москва ул Ленина д 1
        re.compile(
            r'(?:г\.?\s*)?(?:[А-ЯЁ][а-яё]+(?:-[А-ЯЁа-яё]+)?)\s*,?\s*'
            r'(?:ул\.?|улица|пр\.?|проспект|пер\.?|переулок|б-р|бульвар|ш\.?|шоссе|наб\.?|набережная)\s*'
            r'[А-ЯЁа-яё0-9\s\-\.]+',
            re.UNICODE | re.IGNORECASE
        ),
    ]

    # СНИЛС паттерн: XXX-XXX-XXX XX или 11 цифр подряд
    SNILS_PATTERN = re.compile(
        r'^\s*(\d{3}[\s\-]?\d{3}[\s\-]?\d{3}[\s\-]?\d{2})\s*$'
    )

    # ИНН паттерн: 10 или 12 цифр
    INN_PATTERN = re.compile(
        r'^\s*(\d{10}|\d{12})\s*$'
    )

    # Ключевые слова-маркеры адреса
    ADDRESS_KEYWORDS = [
        'ул.', 'ул ', 'улица', 'пр.', 'пр ', 'проспект', 'пер.', 'пер ', 'переулок',
        'б-р', 'бульвар', 'ш.', 'шоссе', 'наб.', 'набережная',
        'д.', 'дом ', 'кв.', 'кв ', 'корп.', 'корп ', 'стр.', 'стр ',
    ]

    @classmethod
    def detect(cls, text: str) -> DetectedData:
        """
        Анализирует текст и находит данные для поиска.

        Args:
            text: Текст сообщения пользователя

        Returns:
            DetectedData с найденными телефонами, email, именами и адресами
        """
        if not text or not text.strip():
            return DetectedData(phones=[], emails=[], names=[], addresses=[])

        text = text.strip()

        # Детектируем данные
        emails = cls._detect_emails(text)
        phones = cls._detect_phones(text)

        # СНИЛС и ИНН детектируем только если не нашли телефон/email
        snils = None
        ipn = None
        if not emails and not phones:
            snils = cls._detect_snils(text)
            if not snils:
                ipn = cls._detect_ipn(text)

        addresses = cls._detect_addresses(text) if not snils and not ipn else []
        # Если нашли адрес, не ищем имена (чтобы город+улица не распознались как ФИО)
        names = cls._detect_names(text) if not addresses and not snils and not ipn else []

        logger.debug(f"Detected in '{text[:50]}...': phones={phones}, emails={emails}, names={names}, addresses={addresses}, snils={snils}, ipn={ipn}")

        return DetectedData(phones=phones, emails=emails, names=names, addresses=addresses, snils=snils, ipn=ipn)

    @classmethod
    def _detect_emails(cls, text: str) -> List[str]:
        """Находит email адреса в тексте"""
        matches = cls.EMAIL_PATTERN.findall(text)
        # Убираем дубликаты, приводим к нижнему регистру
        return list(set(email.lower() for email in matches))

    @classmethod
    def _detect_phones(cls, text: str) -> List[str]:
        """Находит телефонные номера в тексте"""
        found_phones = []

        for pattern in cls.PHONE_PATTERNS:
            matches = pattern.findall(text)
            for match in matches:
                # Нормализуем номер
                normalized = cls._normalize_phone(match)
                if normalized and normalized not in found_phones:
                    found_phones.append(normalized)

        return found_phones

    @classmethod
    def _normalize_phone(cls, phone: str) -> Optional[str]:
        """Нормализует телефонный номер к формату +7XXXXXXXXXX"""
        # Убираем все кроме цифр и +
        cleaned = re.sub(r'[^\d+]', '', phone)

        # Российские номера
        if cleaned.startswith('+7') and len(cleaned) == 12:
            return cleaned
        elif cleaned.startswith('7') and len(cleaned) == 11:
            return '+' + cleaned
        elif cleaned.startswith('8') and len(cleaned) == 11:
            return '+7' + cleaned[1:]
        # Международные
        elif cleaned.startswith('+') and len(cleaned) >= 11:
            return cleaned
        elif len(cleaned) >= 10 and not cleaned.startswith(('+', '7', '8')):
            return '+' + cleaned

        return None

    @classmethod
    def _detect_addresses(cls, text: str) -> List[str]:
        """Находит адреса в тексте (город + улица/проспект/переулок + дом)"""
        text_lower = text.lower()

        # Проверяем наличие адресных ключевых слов
        has_address_keyword = any(kw in text_lower for kw in cls.ADDRESS_KEYWORDS)
        if not has_address_keyword:
            return []

        found_addresses = []
        for pattern in cls.ADDRESS_PATTERNS:
            matches = pattern.findall(text)
            for match in matches:
                addr = match.strip().rstrip(',').strip()
                if len(addr) >= 10 and addr not in found_addresses:
                    found_addresses.append(addr)

        # Если keywords found but regex didn't match, use the whole text as address
        if not found_addresses and has_address_keyword and len(text) >= 10:
            found_addresses.append(text.strip())

        return found_addresses[:3]  # Max 3 addresses

    @classmethod
    def _detect_snils(cls, text: str) -> Optional[str]:
        """Детектирует СНИЛС в тексте (XXX-XXX-XXX XX или 11 цифр)"""
        match = cls.SNILS_PATTERN.match(text)
        if match:
            # Извлекаем только цифры
            digits = re.sub(r'\D', '', match.group(1))
            if len(digits) == 11:
                return digits
        return None

    @classmethod
    def _detect_ipn(cls, text: str) -> Optional[str]:
        """Детектирует ИНН в тексте (10 или 12 цифр)"""
        match = cls.INN_PATTERN.match(text)
        if match:
            digits = match.group(1)
            # 11 цифр - это скорее телефон, не ИНН
            if len(digits) in (10, 12):
                return digits
        return None

    @classmethod
    def _detect_names(cls, text: str) -> List[str]:
        """Находит ФИО в тексте"""
        # Сначала проверяем, не является ли весь текст простым приветствием/командой
        text_lower = text.lower().strip()
        words = text_lower.split()

        # Если текст состоит только из "не-имен", пропускаем
        if all(word in cls.NON_NAME_WORDS for word in words):
            return []

        # Ищем паттерны ФИО
        matches = cls.NAME_PATTERN.findall(text)

        found_names = []
        for match in matches:
            # match - это tuple из групп (фамилия, имя, отчество?, четвертое_слово?)
            parts = [p for p in match if p]  # Убираем пустые группы

            if len(parts) < 2:
                continue

            # Проверяем, что слова не из списка "не-имен"
            if any(p.lower() in cls.NON_NAME_WORDS for p in parts):
                continue

            # Проверяем минимальную длину каждого слова
            if any(len(p) < 2 for p in parts):
                continue

            # Собираем полное имя
            full_name = ' '.join(parts)

            # Дополнительная проверка - имя должно выглядеть как имя
            if cls._looks_like_name(full_name):
                found_names.append(full_name)

        # Убираем дубликаты
        return list(set(found_names))

    @classmethod
    def _looks_like_name(cls, name: str) -> bool:
        """Проверяет, похоже ли строка на реальное ФИО"""
        parts = name.split()

        # 2-4 слова
        if len(parts) < 2 or len(parts) > 4:
            return False

        for part in parts:
            # Каждое слово должно начинаться с заглавной
            if not part[0].isupper():
                return False

            # Остальные символы - строчные (кроме составных фамилий)
            rest = part[1:].replace('-', '')
            if not all(c.islower() or c.isupper() for c in rest):
                return False

            # Длина от 2 до 30 символов
            if len(part) < 2 or len(part) > 30:
                return False

        return True


def detect_searchable_data(text: str) -> DetectedData:
    """
    Публичная функция для детекции данных для поиска.

    Args:
        text: Текст сообщения

    Returns:
        DetectedData с найденными данными
    """
    return SmartInputDetector.detect(text)
