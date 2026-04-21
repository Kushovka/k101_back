"""
Utility to calculate age from birthday string.
"""
import re
from datetime import datetime
from typing import Optional, List


def calculate_age_from_birthday(birthday_str: str) -> Optional[int]:
    """
    Calculate age from birthday string.
    Supports formats: DD.MM.YYYY, DD/MM/YYYY, YYYY-MM-DD, DD-MM-YYYY,
    ISO datetime (YYYY-MM-DDTHH:MM:SS), and 2-digit year variants.
    """
    if not birthday_str or not isinstance(birthday_str, str):
        return None

    birthday_str = str(birthday_str).strip()

    # Strip time component: "T00:00:00..." or " 00:00:00..."
    birthday_str = re.sub(r'[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?$', '', birthday_str)
    birthday_str = birthday_str.strip()

    if not birthday_str:
        return None

    date_formats = [
        '%d.%m.%Y',
        '%d/%m/%Y',
        '%Y-%m-%d',
        '%d-%m-%Y',
        '%d.%m.%y',
        '%d/%m/%y',
    ]

    birth_date = None
    for date_format in date_formats:
        try:
            birth_date = datetime.strptime(birthday_str, date_format)
            break
        except ValueError:
            continue

    if not birth_date:
        return None

    today = datetime.today()
    age = today.year - birth_date.year

    if (today.month, today.day) < (birth_date.month, birth_date.day):
        age -= 1

    if age < 0 or age > 120:
        return None

    return age


def calculate_age_from_birthdays(birthdays: Optional[List[str]]) -> Optional[int]:
    """
    Calculate age from a list of birthday strings.
    Returns age from the first successfully parsed birthday.
    """
    if not birthdays:
        return None

    for birthday in birthdays:
        age = calculate_age_from_birthday(birthday)
        if age is not None:
            return age

    return None
