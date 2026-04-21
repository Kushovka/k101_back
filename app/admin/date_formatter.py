"""
Утилита для форматирования дат в формат ДД.ММ.ГГГГ для пользовательского вывода.

Поддерживает:
- datetime объекты
- ISO строки (YYYY-MM-DD, YYYY-MM-DDTHH:MM:SS, и т.д.)
- Массивы дат
- Словари (рекурсивное форматирование всех дат)
- None значения
"""

from datetime import datetime, date
from typing import Any, Union, List, Dict, Optional
import re


# Паттерн для определения ISO дат и datetime
# Поддерживает:
# - YYYY-MM-DD
# - YYYY-MM-DDTHH:MM:SS
# - YYYY-MM-DD HH:MM:SS (с пробелом вместо T)
# - С миллисекундами и timezone
ISO_DATE_PATTERN = re.compile(
    r'^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?)?$'
)


def format_date_to_ddmmyyyy(date_value: Any) -> Optional[str]:
    """
    Форматирует дату в формат ДД.ММ.ГГГГ.

    Args:
        date_value: Дата (datetime, date, ISO string, или None)

    Returns:
        Строка в формате ДД.ММ.ГГГГ или исходное значение если не смогли распарсить

    Examples:
        >>> format_date_to_ddmmyyyy(datetime(2025, 12, 19))
        '19.12.2025'

        >>> format_date_to_ddmmyyyy('2025-12-19')
        '19.12.2025'

        >>> format_date_to_ddmmyyyy('2025-12-19T15:30:00')
        '19.12.2025'

        >>> format_date_to_ddmmyyyy(None)
        None

        >>> format_date_to_ddmmyyyy('invalid')
        'invalid'  # Возвращает исходное значение
    """
    if date_value is None:
        return None

    # Если уже datetime/date объект
    if isinstance(date_value, datetime):
        return date_value.strftime('%d.%m.%Y')

    if isinstance(date_value, date):
        return date_value.strftime('%d.%m.%Y')

    # Если строка
    if isinstance(date_value, str):
        date_value_stripped = date_value.strip()

        # Пустая строка - вернуть None
        if not date_value_stripped:
            return None

        # Если уже в формате ДД.ММ.ГГГГ - вернуть как есть
        if re.match(r'^\d{2}\.\d{2}\.\d{4}$', date_value_stripped):
            return date_value_stripped

        # Если ISO формат (YYYY-MM-DD или YYYY-MM-DDTHH:MM:SS)
        if ISO_DATE_PATTERN.match(date_value_stripped):
            try:
                # Заменяем пробел на T для совместимости с fromisoformat
                iso_normalized = date_value_stripped.replace(' ', 'T').replace('Z', '+00:00')
                dt = datetime.fromisoformat(iso_normalized)
                return dt.strftime('%d.%m.%Y')
            except (ValueError, AttributeError):
                pass

        # Попробуем другие форматы
        date_formats = [
            '%Y-%m-%d %H:%M:%S',  # YYYY-MM-DD HH:MM:SS
            '%Y-%m-%d',           # YYYY-MM-DD
            '%d.%m.%Y',           # DD.MM.YYYY
            '%d/%m/%Y',           # DD/MM/YYYY
            '%Y/%m/%d'            # YYYY/MM/DD
        ]

        for fmt in date_formats:
            try:
                dt = datetime.strptime(date_value_stripped, fmt)
                return dt.strftime('%d.%m.%Y')
            except ValueError:
                continue

    # Если не смогли преобразовать - вернуть исходное значение (безопаснее чем None)
    return date_value


def format_dates_in_dict(data: Dict[str, Any], date_fields: Optional[List[str]] = None) -> Dict[str, Any]:
    """
    Рекурсивно форматирует все даты в словаре.

    Args:
        data: Словарь с данными
        date_fields: Список полей, которые содержат даты (опционально)
                     Если None, то автоматически определяет поля по паттерну

    Returns:
        Словарь с отформатированными датами

    Examples:
        >>> data = {'birthday': '2025-12-19', 'name': 'Ivan'}
        >>> format_dates_in_dict(data)
        {'birthday': '19.12.2025', 'name': 'Ivan'}
    """
    if not isinstance(data, dict):
        return data

    result = {}

    # Список полей, которые обычно содержат даты
    common_date_fields = {
        'birthday', 'birthdays', 'birth_date',
        'upload_date', 'created_at', 'updated_at',
        'first_seen', 'last_seen', 'last_updated', 'last_merged',
        'tracked_at', 'date', 'timestamp'
    }

    # Ключевые слова в названиях полей, которые указывают на даты
    date_keywords = ['date', 'time', 'timestamp', 'created', 'updated', 'register', 'birth']

    for key, value in data.items():
        # Определяем, является ли поле датой
        is_date_field = False

        if date_fields:
            # Используем явный список полей
            is_date_field = key in date_fields
        else:
            # Автоматическое определение по имени поля
            key_lower = key.lower().replace(' ', '_').replace('-', '_')

            # Проверка 1: точное совпадение с известными полями
            if key_lower in common_date_fields:
                is_date_field = True
            # Проверка 2: содержит ключевые слова
            elif any(keyword in key_lower for keyword in date_keywords):
                # Дополнительная проверка: значение похоже на дату?
                if isinstance(value, str) and value and ISO_DATE_PATTERN.match(value.strip()):
                    is_date_field = True

        # Форматируем значение
        if is_date_field:
            # Если массив дат
            if isinstance(value, list):
                result[key] = [format_date_to_ddmmyyyy(item) for item in value]
            else:
                result[key] = format_date_to_ddmmyyyy(value)
        elif isinstance(value, dict):
            # Рекурсивная обработка вложенных словарей
            result[key] = format_dates_in_dict(value, date_fields)
        elif isinstance(value, list):
            # Обработка массивов (могут содержать словари)
            result[key] = [
                format_dates_in_dict(item, date_fields) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            result[key] = value

    return result


def format_dates_in_list(data: List[Dict[str, Any]], date_fields: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """
    Форматирует даты в списке словарей.

    Args:
        data: Список словарей с данными
        date_fields: Список полей, которые содержат даты (опционально)

    Returns:
        Список словарей с отформатированными датами

    Examples:
        >>> data = [{'birthday': '2025-12-19', 'name': 'Ivan'}]
        >>> format_dates_in_list(data)
        [{'birthday': '19.12.2025', 'name': 'Ivan'}]
    """
    return [format_dates_in_dict(item, date_fields) for item in data]


def format_dates_in_response(data: Any, date_fields: Optional[List[str]] = None) -> Any:
    """
    Универсальная функция для форматирования дат в любом типе ответа.

    Автоматически определяет тип данных и применяет нужную функцию.

    Args:
        data: Данные (dict, list, или любой другой тип)
        date_fields: Список полей, которые содержат даты (опционально)

    Returns:
        Данные с отформатированными датами
    """
    if isinstance(data, dict):
        return format_dates_in_dict(data, date_fields)
    elif isinstance(data, list):
        return format_dates_in_list(data, date_fields)
    else:
        # Для примитивных типов возвращаем как есть
        return data
