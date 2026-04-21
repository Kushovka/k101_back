"""
Автоматическое определение наличия заголовков в файлах
"""

import pandas as pd
import numpy as np
from typing import Tuple
import logging

logger = logging.getLogger(__name__)


def detect_has_header(df_with_header: pd.DataFrame, sample_size: int = 100) -> bool:
    """
    Определяет, содержит ли DataFrame заголовки в первой строке

    Args:
        df_with_header: DataFrame, прочитанный с header=0
        sample_size: количество строк для анализа

    Returns:
        True - если первая строка это заголовки
        False - если первая строка это данные (нет заголовков)
    """

    if df_with_header.empty:
        return True

    # Получаем названия колонок (предполагаемые заголовки)
    potential_headers = df_with_header.columns.tolist()

    # ВЕТО (проверяется до всего остального, включая проверку на кол-во строк):
    # если «заголовок» содержит email или номер телефона — это точно данные, не заголовок.
    import re as _re
    _UNNAMED_RE = _re.compile(r'^unnamed:\s*\d+$', _re.IGNORECASE)
    for col in potential_headers:
        col_str = str(col).strip()
        # Pandas-артефакт «Unnamed: N» для пустого поля в первой строке — не email
        if _UNNAMED_RE.match(col_str):
            continue
        if '@' in col_str and '.' in col_str:
            logger.info(
                f"Header detection veto: email-like column name '{col_str}' → NO header"
            )
            return False
        cleaned = col_str.replace('+', '').replace('-', '').replace(' ', '') \
                         .replace('(', '').replace(')', '')
        if cleaned.isdigit() and len(cleaned) >= 10:
            logger.info(
                f"Header detection veto: phone-like column name '{col_str}' → NO header"
            )
            return False

    if len(df_with_header) < 3:
        # Слишком мало данных — считаем что заголовки есть (по умолчанию)
        return True

    # Берем небольшую выборку данных
    sample_df = df_with_header.head(min(sample_size, len(df_with_header)))

    # Считаем признаки
    scores = []

    # 1. Проверка наличия ключевых слов в заголовках
    header_keywords = [
        'имя', 'фамилия', 'отчество', 'name', 'surname', 'first', 'last', 'middle',
        'email', 'почта', 'mail', 'e-mail', 'мейл',
        'телефон', 'тел', 'phone', 'mobile', 'моб',
        'возраст', 'age', 'лет',
        'пол', 'gender', 'sex',
        'город', 'city', 'адрес', 'address',
        'должность', 'position', 'работа', 'job',
        'компания', 'company', 'организация',
        'дата', 'date', 'id', 'uid'
    ]

    header_score = 0
    for col in potential_headers:
        col_str = str(col).lower().strip()
        # Исключаем pandas-артефакты «unnamed: N» — они не являются настоящими заголовками
        if _UNNAMED_RE.match(col_str):
            continue
        if any(keyword in col_str for keyword in header_keywords):
            header_score += 1

    # Если много ключевых слов - скорее всего это заголовки
    if header_score >= len(potential_headers) * 0.3:
        scores.append(1.0)
    else:
        scores.append(0.0)

    # 2. Проверка уникальности первой строки vs остальных
    # Заголовки обычно уникальны
    uniqueness_score = len(set(potential_headers)) / len(potential_headers) if potential_headers else 0
    scores.append(uniqueness_score)

    # 3. Проверка типов данных
    # Если первая строка (заголовки) - строки, а данные - смешанные типы
    type_consistency_scores = []

    for col in sample_df.columns:
        column_data = sample_df[col].dropna()

        if len(column_data) == 0:
            continue

        # Проверяем, являются ли значения числами
        numeric_count = pd.to_numeric(column_data, errors='coerce').notna().sum()
        numeric_ratio = numeric_count / len(column_data)

        # Если много чисел в колонке, но название не число - хороший признак заголовка
        col_str = str(col)
        col_is_numeric = col_str.replace('.', '').replace('-', '').replace('+', '').isdigit()

        if numeric_ratio > 0.5 and not col_is_numeric:
            type_consistency_scores.append(1.0)
        elif numeric_ratio < 0.3 and not col_is_numeric:
            type_consistency_scores.append(0.8)
        else:
            type_consistency_scores.append(0.3)

    if type_consistency_scores:
        scores.append(np.mean(type_consistency_scores))
    else:
        scores.append(0.5)

    # 4. Проверка длины значений
    # Заголовки обычно короче чем данные
    header_lengths = [len(str(h)) for h in potential_headers]
    avg_header_len = np.mean(header_lengths) if header_lengths else 0

    data_lengths = []
    for col in sample_df.columns[:5]:  # Берем первые 5 колонок
        col_data = sample_df[col].dropna().head(10)
        data_lengths.extend([len(str(v)) for v in col_data])

    avg_data_len = np.mean(data_lengths) if data_lengths else avg_header_len

    if avg_header_len < avg_data_len * 0.7:
        scores.append(1.0)
    elif avg_header_len > avg_data_len * 1.5:
        scores.append(0.0)
    else:
        scores.append(0.5)

    # 5. Проверка на email/phone паттерны в заголовках
    # Если в "заголовках" есть email/phone - это скорее всего данные, а не заголовки
    pattern_score = 1.0
    for col in potential_headers:
        col_str = str(col)
        # Проверка на email
        if '@' in col_str and '.' in col_str:
            pattern_score = 0.0
            break
        # Проверка на телефон (длинные числа)
        cleaned = col_str.replace('+', '').replace('-', '').replace(' ', '').replace('(', '').replace(')', '')
        if cleaned.isdigit() and len(cleaned) >= 10:
            pattern_score = 0.0
            break

    scores.append(pattern_score)

    # Итоговое решение
    final_score = np.mean(scores)

    logger.info(f"Header detection scores: {scores}, final: {final_score:.2f}")

    # Порог: если > 0.5 - считаем что заголовки есть
    has_header = final_score > 0.5
    has_header = bool(has_header)

    logger.info(f"Header detection result: {'HAS HEADERS' if has_header else 'NO HEADERS'}")

    return has_header


def read_csv_smart(file_path, encoding, delimiter, **kwargs) -> Tuple[pd.DataFrame, bool]:
    """
    Читает CSV с автоопределением наличия заголовков

    Returns:
        (DataFrame, has_header)
    """

    # Сначала читаем с предположением что заголовки есть
    df_test = pd.read_csv(
        file_path,
        sep=delimiter,
        encoding=encoding,
        header=0,
        nrows=100,
        **kwargs
    )

    # Определяем наличие заголовков
    has_header = detect_has_header(df_test)

    # Если заголовков нет - перечитываем без header
    if not has_header:
        logger.info(f"No headers detected, reading with header=None")
        return pd.read_csv(
            file_path,
            sep=delimiter,
            encoding=encoding,
            header=None,
            **kwargs
        ), False
    else:
        logger.info(f"Headers detected, using first row as column names")
        return pd.read_csv(
            file_path,
            sep=delimiter,
            encoding=encoding,
            header=0,
            **kwargs
        ), True


def read_excel_smart(file_path, engine, **kwargs) -> Tuple[pd.DataFrame, bool]:
    """
    Читает Excel с автоопределением наличия заголовков

    Returns:
        (DataFrame, has_header)
    """

    # Сначала читаем с предположением что заголовки есть
    df_test = pd.read_excel(
        file_path,
        engine=engine,
        header=0,
        nrows=100,
        **kwargs
    )

    # Определяем наличие заголовков
    has_header = detect_has_header(df_test)

    # Если заголовков нет - перечитываем без header
    if not has_header:
        logger.info(f"No headers detected in Excel, reading with header=None")
        return pd.read_excel(
            file_path,
            engine=engine,
            header=None,
            **kwargs
        ), False
    else:
        logger.info(f"Headers detected in Excel, using first row as column names")
        return pd.read_excel(
            file_path,
            engine=engine,
            header=0,
            **kwargs
        ), True
