import pandas as pd
from typing import Dict
import logging
import re

logger = logging.getLogger(__name__)

class ColumnDetector:
    """Умный детектор колонок с коррекцией ошибок для PDF таблиц"""

    def __init__(self):
        self.gender_values = {'м', 'ж', 'male', 'female', 'муж', 'жен', 'мужской', 'женский', 'm', 'f',
                             'девушка', 'парень', 'женщина', 'мужчина'}
        self.city_keywords = {'москва', 'санкт-петербург', 'спб', 'новосибирск', 'екатеринбург', 'казань',
                             'нижний новгород', 'челябинск', 'самара', 'омск', 'ростов', 'уфа', 'красноярск',
                             'пермь', 'воронеж', 'волгоград', 'city', 'город'}

    def _is_snils_data(self, sample_data: pd.Series) -> bool:
        """Проверяет, содержит ли колонка данные СНИЛС (XXX-XXX-XXX XX или 11 цифр с контрольной суммой)"""
        snils_formatted = re.compile(r'^\d{3}-\d{3}-\d{3}\s\d{2}$')
        snils_raw = re.compile(r'^\d{11}$')
        valid_snils = 0
        total = 0
        for value in sample_data.dropna().head(10):
            val_str = str(value).strip()
            total += 1
            if snils_formatted.match(val_str):
                valid_snils += 1
            elif snils_raw.match(val_str):
                digits = val_str
                if digits[0] not in ('7', '8'):
                    valid_snils += 1
                else:
                    try:
                        from parser_service.utils.validators import DataValidator
                        if DataValidator._snils_checksum_valid(digits):
                            valid_snils += 1
                    except Exception:
                        pass
        return total > 0 and valid_snils / total >= 0.5

    def _is_inn_data(self, sample_data: pd.Series) -> bool:
        """Проверяет, содержит ли колонка данные ИНН (10 или 12 цифр)"""
        valid_inn = 0
        total = 0
        for value in sample_data.dropna().head(10):
            total += 1
            digits = re.sub(r'\D', '', str(value).strip())
            if len(digits) in (10, 12):
                valid_inn += 1
        return total > 0 and valid_inn / total >= 0.6

    def detect_and_correct_errors(self, df: pd.DataFrame, mapping: Dict[str, str]) -> Dict[str, str]:
        """Обнаружение и исправление очевидных ошибок в определении колонок"""
        corrected_mapping = mapping.copy()

        for column, col_type in mapping.items():
            if col_type == 'city':
                sample_data = df[column].dropna().head(10)
                if not sample_data.empty:
                    gender_words = sample_data.astype(str).str.lower().isin(self.gender_values)
                    if gender_words.any():
                        logger.info(f"FIX: Column {column} have gender's args, type changed")
                        corrected_mapping[column] = 'gender'

            elif col_type == 'gender':
                sample_data = df[column].dropna().head(10)
                if not sample_data.empty:
                    sample_str = sample_data.astype(str).str.lower()
                    city_like = sample_str.str.contains('|'.join(self.city_keywords), na=False)
                    if city_like.any():
                        logger.info(f"FIX: Column {column} have city's args, type changed")
                        corrected_mapping[column] = 'city'

            elif col_type == 'phone':
                sample_data = df[column].dropna().head(10)
                if not sample_data.empty:
                    if self._is_snils_data(sample_data):
                        logger.info(f"FIX: Column {column} contains СНИЛС data, type changed from phone to snils")
                        corrected_mapping[column] = 'snils'
                    elif self._is_inn_data(sample_data):
                        logger.info(f"FIX: Column {column} contains ИНН data, type changed from phone to ipn")
                        corrected_mapping[column] = 'ipn'

        return corrected_mapping

    def map_columns(self, df: pd.DataFrame) -> Dict[str, str]:
        """Сопоставление колонок с коррекцией ошибок"""
        mapping = {}

        for column in df.columns:
            sample_data = df[column].dropna().head(15)
            col_type = self.detect_column_type(column, sample_data)
            mapping[column] = col_type

        mapping = self.detect_and_correct_errors(df, mapping)

        for column, col_type in mapping.items():
            logger.info(f"Column '{column}' -> '{col_type}'")

        return mapping

    def detect_column_type(self, column_name: str, sample_data: pd.Series) -> str:
        """Базовое определение типа колонки"""
        normalized_name = self.normalize_value(column_name)

        # Удаляем суффиксы _2, _3 и т.д. для обработки дубликатов колонок
        normalized_name = re.sub(r'_\d+$', '', normalized_name)

        # Гос. номер автомобиля
        if any(word in normalized_name for word in ['гос.номер', 'гос номер', 'госномер', 'рег.номер',
                                                    'рег номер', 'regnum', 'grz', 'license_plate',
                                                    'госрег', 'рег знак', 'plate', 'номер авто',
                                                    'номер машины', 'автономер', 'номер тс']):
            return 'license_plate'
        # VIN
        elif any(word in normalized_name for word in ['vin', 'вин', 'vin-код', 'вин-код', 'vinkod']):
            return 'vin'
        # СНИЛС
        elif any(word in normalized_name for word in ['снилс', 'snils']):
            return 'snils'
        # ИНН/ИПН
        elif any(word in normalized_name for word in ['инн', 'ипн', 'ipn', 'inn']):
            return 'ipn'
        # Дата рождения
        elif any(word in normalized_name for word in ['birthday', 'birth', 'рожден', 'дата рожд', 'date of birth', 'birthdate']):
            return 'birthday'
        # Адрес
        elif any(word in normalized_name for word in ['адрес', 'address', 'проживан', 'местожител']):
            return 'address'
        # Номер/серия (для документов)
        elif any(word in normalized_name for word in ['number', 'номер']) and 'телефон' not in normalized_name and 'phone' not in normalized_name:
            return 'document_number'
        elif any(word in normalized_name for word in ['serial', 'серия']):
            return 'document_serial'
        # ФИО варианты
        elif normalized_name in ['фио', 'fio', 'pib', 'пиб'] or any(word in normalized_name for word in ['full name', 'полное имя', 'full_name']):
            return 'full_name'
        elif normalized_name in ['surname', 'фамилия'] or (any(word in normalized_name for word in ['фамилия', 'last', 'surname']) and 'имя' not in normalized_name):
            return 'last_name'
        elif normalized_name in ['name', 'имя'] or (any(word in normalized_name for word in ['имя', 'first']) and 'фамилия' not in normalized_name and normalized_name != 'surname'):
            return 'first_name'
        elif normalized_name in ['fathername', 'отчество'] or any(word in normalized_name for word in ['отчество', 'middle', 'patronymic']):
            return 'middle_name'
        # Контакты
        elif any(word in normalized_name for word in ['email', 'почта', 'mail', 'мейл', 'e-mail']):
            return 'email'
        elif any(word in normalized_name for word in ['телефон', 'phone', 'tel', 'моб', 'mobile']):
            return 'phone'
        # Другие поля
        elif any(word in normalized_name for word in ['город', 'city', 'местожительств']):
            return 'city'
        elif any(word in normalized_name for word in ['должность', 'position', 'профессия']):
            return 'position'
        elif any(word in normalized_name for word in ['зарплат', 'salary', 'оплат']):
            return 'salary'
        elif any(word in normalized_name for word in ['пол', 'gender', 'sex']):
            return 'gender'
        elif any(word in normalized_name for word in ['возраст', 'age', 'лет']):
            return 'age'

        return 'additional'

    def normalize_value(self, value) -> str:
        """Нормализация значения"""
        if pd.isna(value):
            return ""
        return str(value).lower().strip()
