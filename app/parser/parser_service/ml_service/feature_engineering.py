import re
import warnings
import pandas as pd
import numpy as np

# --- Нормализация названий колонок (если нужно) ---
def normalize_label(name: str) -> str:
    name = str(name).lower().strip()
    mapping = {
        "email": ["email", "e-mail", "почта", "mail"],
        "phone": ["тел", "phone", "mobile", "моб", "hq phone", "work_phone", "personal_phone"],
        "name": ["name", "fio", "фамилия", "имя", "отчество", "surname", "fullname", "ф.и.о"],
        "city": ["city", "город", "location"],
        "region": ["region", "область", "район", "state"],
        "country": ["country", "страна"],
        "date": ["date", "дата", "created", "birthday", "birthdate", "start_date", "end_date"],
        "company": ["company", "organization", "work"],
        "position": ["position", "job", "должность"],
        "vin": ["vin", "грз", "госномер", "vehicle"],
        "address": ["address", "адрес", "street", "улица"],
        "comment": ["comment", "text", "note"],
        "id": ["id", "uid", "xml_id", "user_id"],
        "login": ["login", "username", "логин"],
        "password": ["password", "пароль", "pwd"],
        "gender": ["gender", "пол"],
        "price": ["price", "цена", "сумма", "rub", "₽", "usd", "eur"],
        "insurer": ["insurer", "policy", "страхов"],
    }
    for key, vals in mapping.items():
        for v in vals:
            if v in name:
                return key
    return "other"


# --- Утилита: делаем скобочные группы non-capturing чтобы избегать предупреждений pandas ---
def _to_non_capturing(pattern: str) -> str:
    # заменяет ( на (?: если не уже (?:  — простая защита
    return re.sub(r'\((?!\?:)', '(?:', pattern)


# --- Безопасный contains (векторный) ---
def safe_contains(series: pd.Series, pattern: str) -> float:
    """
    Возвращает долю значений в series, соответствующих pattern.
    Всегда возвращает float в [0,1] и не выбрасывает предупреждений.
    """
    if series is None or len(series) == 0:
        return 0.0
    try:
        pat = _to_non_capturing(pattern)
        return series.astype(str).str.contains(pat, case=False, regex=True, na=False).mean()
    except Exception:
        return 0.0


# --- Быстрая проверка is_float для элементов ---
def _is_float(x):
    try:
        float(x)
        return True
    except Exception:
        return False


# --- Основная функция: извлечение фич из колонки ---
def column_features(col: pd.Series, sample_size: int = 2000) -> dict:
    """
    Возвращает словарь числовых фич для данной колонки.
    - sample_size — максимальное число строк, по которым считаются дорогие операции (регэксы и т.п.).
    """
    # приведение к pandas.Series
    col = pd.Series(col) if not isinstance(col, pd.Series) else col
    n = len(col)

    # базовые дефолтные фичи
    default = {
        "missing_ratio": 1.0,
        "type_ratio_int": 0.0,
        "type_ratio_float": 0.0,
        "type_ratio_str": 0.0,
        "type_ratio_nan": 1.0,
        "num_mean": 0.0,
        "num_std": 0.0,
        "num_min": 0.0,
        "num_max": 0.0,
        "mean_length": 0.0,
        "max_length": 0.0,
        "has_email_pattern": 0.0,
        "has_phone_pattern": 0.0,
        "has_date_pattern": 0.0,
        "has_name_pattern": 0.0,
        "has_url_pattern": 0.0,
        "n_unique": 0.0
    }
    if n == 0:
        return default

    # считать пропуски на полном наборе
    missing_ratio = col.isna().sum() / n

    # подготовить выборку для тяжелых операций
    if n > sample_size:
        try:
            sample = col.dropna().sample(sample_size, random_state=42)
        except Exception:
            sample = col.dropna().iloc[:sample_size]
    else:
        sample = col.dropna()

    # Если после dropna ничего не осталось, вернём дефолты с корректным missing_ratio
    if len(sample) == 0:
        default["missing_ratio"] = missing_ratio
        return default

    # типы (на полной колонке или на выборке — используем выборку для скорости)
    type_map = sample.map(lambda x: "nan" if pd.isna(x)
                          else "int" if str(x).isdigit()
                          else "float" if _is_float(x)
                          else "str").value_counts()
    type_ratio_int = type_map.get("int", 0) / len(sample)
    type_ratio_float = type_map.get("float", 0) / len(sample)
    type_ratio_str = type_map.get("str", 0) / len(sample)
    type_ratio_nan = type_map.get("nan", 0) / len(sample)

    # числовые значения (векторно), dropna
    nums = pd.to_numeric(sample, errors="coerce").dropna()
    if len(nums) > 0:
        # используем pandas/numpy с ddof=0 чтобы не было предупреждений о DOF
        num_mean = float(nums.mean())
        num_std = float(nums.std(ddof=0))
        num_min = float(nums.min())
        num_max = float(nums.max())
    else:
        num_mean = num_std = num_min = num_max = 0.0

    # строковые признаки (по sample)
    str_sample = sample.astype(str)
    lengths = str_sample.map(len)
    mean_length = float(lengths.mean()) if len(lengths) > 0 else 0.0
    max_length = float(lengths.max()) if len(lengths) > 0 else 0.0

    # паттерны (векторно, безопасно)
    has_email = safe_contains(str_sample, r"@")
    has_phone = safe_contains(str_sample, r"\+?\d[\d\-\s]{5,}")
    has_date = safe_contains(str_sample, r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}")
    has_name = safe_contains(str_sample, r"[А-ЯA-Z][а-яa-z]+\s+[А-ЯA-Z][а-яa-z]+")
    has_url = safe_contains(str_sample, r"http[s]?://|www\.")

    # уникальность (на выборке)
    n_unique = float(sample.nunique())

    features = {
        "missing_ratio": float(missing_ratio),
        "type_ratio_int": float(type_ratio_int),
        "type_ratio_float": float(type_ratio_float),
        "type_ratio_str": float(type_ratio_str),
        "type_ratio_nan": float(type_ratio_nan),
        "num_mean": num_mean,
        "num_std": num_std,
        "num_min": num_min,
        "num_max": num_max,
        "mean_length": mean_length,
        "max_length": max_length,
        "has_email_pattern": float(has_email),
        "has_phone_pattern": float(has_phone),
        "has_date_pattern": float(has_date),
        "has_name_pattern": float(has_name),
        "has_url_pattern": float(has_url),
        "n_unique": n_unique
    }

    return features