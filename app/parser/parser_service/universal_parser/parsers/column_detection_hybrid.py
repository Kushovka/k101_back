"""
Гибридный детектор колонок: rule-based + ML
"""

import pandas as pd
import logging
import sys
import os
import re
from typing import Dict

logger = logging.getLogger(__name__)

# Импортируем ML-сервис с обработкой ошибок
ML_AVAILABLE = False
predict_headers_from_df = None

try:
    # Импортируем ML service из parser_service
    from parser_service.ml_service import predict_headers_from_df
    ML_AVAILABLE = True
except ImportError as e:
    logger.warning(f"ML service not available: {e}. Using rule-based detection only")
    ML_AVAILABLE = False
    predict_headers_from_df = None


class HybridColumnDetector:
    """Гибридный детектор: правила + ML модель"""

    def __init__(self, use_ml: bool = True, ml_threshold: float = 0.7):
        """
        Args:
            use_ml: использовать ли ML модель
            ml_threshold: порог уверенности для ML предсказаний (0.0-1.0)
        """
        self.use_ml = use_ml
        self.ml_threshold = ml_threshold
        self._ml_model_available = False

        # Проверяем доступность ML модели
        if self.use_ml and ML_AVAILABLE:
            try:
                from parser_service.ml_service import load_model
                load_model()
                self._ml_model_available = True
                logger.info("ML model loaded successfully for column detection")
            except Exception as e:
                logger.warning(f"ML model not available: {e}. Using rule-based detection only.")
                self._ml_model_available = False
        elif self.use_ml and not ML_AVAILABLE:
            logger.warning("ML service module not available. Using rule-based detection only.")

    def detect_with_ml(self, df: pd.DataFrame) -> Dict[str, str]:
        """Определяет типы колонок используя ML модель"""

        try:
            # Предсказываем заголовки
            df_predicted = predict_headers_from_df(df.copy(), threshold=self.ml_threshold)

            # Создаем маппинг старых колонок -> предсказанных типов
            mapping = {}
            for old_col, new_col in zip(df.columns, df_predicted.columns):
                # Пропускаем "unknown" - для них будет "additional"
                if new_col != "unknown":
                    mapping[str(old_col)] = new_col
                else:
                    mapping[str(old_col)] = "additional"

            logger.info(f"ML detected: {mapping}")
            return mapping

        except Exception as e:
            logger.error(f"ML detection failed: {e}", exc_info=True)
            # Возвращаем все как additional
            return {str(col): "additional" for col in df.columns}

    def detect_with_rules(self, df: pd.DataFrame) -> Dict[str, str]:
        """Определяет типы колонок используя правила"""

        mapping = {}

        for column in df.columns:
            sample_data = df[column].dropna().head(15)
            col_type = self._detect_column_type(column, sample_data)
            mapping[str(column)] = col_type

        # Применяем коррекцию ошибок
        mapping = self._detect_and_correct_errors(df, mapping)

        logger.info(f"Rule-based detected: {mapping}")
        return mapping

    def _is_phone_data(self, sample_data: pd.Series) -> bool:
        """Проверяет, содержит ли колонка телефонные номера по содержимому"""
        if sample_data.empty:
            return False

        # Паттерн для распознавания телефонов
        phone_pattern = re.compile(r'^\+?[78]?\d{10,11}$|^\+?\d{1,4}[\s\-\u2010-\u2015\u2212]?\(?\d{1,4}\)?[\s\-\u2010-\u2015\u2212]?\d{1,4}[\s\-\u2010-\u2015\u2212]?\d{1,9}$')

        valid_phones = 0
        total_checked = 0

        for value in sample_data.dropna().head(10):
            if pd.isna(value):
                continue

            total_checked += 1

            val_str = str(value).strip()

            # Форматированный СНИЛС (XXX-XXX-XXX XX) — не телефон
            if re.match(r'^\d{3}-\d{3}-\d{3}\s\d{2}$', val_str):
                continue

            # Убираем пробелы, скобки, тире для проверки
            cleaned = re.sub(r'[\s\-\(\)]', '', val_str)

            # Отсекаем годы (1900-2099) и короткие числа (до 9 символов)
            digits_only = cleaned.replace('+', '')
            if digits_only.isdigit():
                num = int(digits_only)
                # Год выпуска или слишком короткое число
                if 1900 <= num <= 2099 or len(digits_only) < 10:
                    continue

                # 12 цифр — ИНН физлица, не телефон
                if len(digits_only) == 12:
                    continue

                # 10 цифр без ведущей 9 — ИНН юрлица, не российский телефон
                if len(digits_only) == 10 and not digits_only.startswith('9'):
                    continue

                # Сырые 11 цифр — проверяем, не является ли СНИЛС (по контрольной сумме)
                if len(digits_only) == 11:
                    try:
                        from parser_service.utils.validators import DataValidator
                        if DataValidator._snils_checksum_valid(digits_only):
                            continue  # это СНИЛС, не телефон
                    except Exception:
                        pass

            # Проверяем паттерн
            if phone_pattern.match(cleaned):
                valid_phones += 1
            # Дополнительная проверка для российских номеров
            elif len(cleaned) >= 10 and cleaned.replace('+', '').isdigit():
                valid_phones += 1

        # Если >70% похожи на телефоны - это phone колонка
        if total_checked > 0:
            phone_ratio = valid_phones / total_checked
            logger.debug(f"Phone detection: {valid_phones}/{total_checked} = {phone_ratio:.2f}")
            return phone_ratio > 0.7

        return False

    def _is_snils_data(self, sample_data: pd.Series) -> bool:
        """Проверяет, содержит ли колонка СНИЛС по содержимому.
        Определяет как форматированный вид (XXX-XXX-XXX XX), так и сырые 11 цифр
        с валидной контрольной суммой."""
        if sample_data.empty:
            return False

        snils_formatted = re.compile(r'^\d{3}-\d{3}-\d{3}\s\d{2}$')
        snils_raw = re.compile(r'^\d{11}$')
        valid_snils = 0
        total = 0

        for value in sample_data.dropna().head(10):
            if pd.isna(value):
                continue
            total += 1
            val_str = str(value).strip()
            if snils_formatted.match(val_str):
                valid_snils += 1
            elif snils_raw.match(val_str):
                # Сырые 11 цифр: проверяем контрольную сумму чтобы отличить СНИЛС от телефона.
                # Числа, начинающиеся с 7/8, могут быть телефоном — требуем checksum.
                # Числа с другим первым знаком не могут быть российским телефоном → СНИЛС.
                digits = val_str
                if not (digits[0] in ('7', '8')):
                    valid_snils += 1
                else:
                    try:
                        from parser_service.utils.validators import DataValidator
                        if DataValidator._snils_checksum_valid(digits):
                            valid_snils += 1
                    except Exception:
                        pass

        return total > 0 and valid_snils / total >= 0.4

    def _is_inn_data(self, sample_data: pd.Series) -> bool:
        """Проверяет, содержит ли колонка ИНН (10 или 12 цифр)."""
        if sample_data.empty:
            return False

        valid_inn = 0
        total = 0
        for value in sample_data.dropna().head(10):
            if pd.isna(value):
                continue
            total += 1
            digits = re.sub(r'\D', '', str(value).strip())
            if len(digits) in (10, 12):
                valid_inn += 1

        return total > 0 and valid_inn / total >= 0.6

    def _is_vin_data(self, sample_data: pd.Series) -> bool:
        """Проверяет, содержит ли колонка VIN-коды по содержимому (17 символов, A-H/J-N/P/R-Z/0-9)"""
        if sample_data.empty:
            return False

        vin_pattern = re.compile(r'^[A-HJ-NPR-Z0-9]{17}$')
        valid_vins = 0
        total = 0

        for value in sample_data.dropna().head(10):
            if pd.isna(value):
                continue
            total += 1
            if vin_pattern.match(str(value).strip().upper()):
                valid_vins += 1

        return total > 0 and valid_vins / total >= 0.4

    def _is_license_plate_data(self, sample_data: pd.Series) -> bool:
        """Проверяет, содержит ли колонка российские гос. номера (А000АА77/А000АА777)"""
        if sample_data.empty:
            return False

        plate_pattern = re.compile(r'^[А-Я]\d{3}[А-Я]{2}\d{2,3}$')
        valid_plates = 0
        total = 0

        for value in sample_data.dropna().head(10):
            if pd.isna(value):
                continue
            total += 1
            cleaned = re.sub(r'\s', '', str(value).strip()).upper()
            if plate_pattern.match(cleaned):
                valid_plates += 1

        return total > 0 and valid_plates / total >= 0.4

    def _is_email_data(self, sample_data: pd.Series) -> bool:
        """Проверяет, содержит ли колонка email адреса по содержимому"""
        if sample_data.empty:
            return False

        email_pattern = re.compile(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')

        valid_emails = 0
        total_checked = 0

        for value in sample_data.dropna().head(10):
            if pd.isna(value):
                continue

            total_checked += 1
            if email_pattern.match(str(value).strip()):
                valid_emails += 1

        # Если >70% похожи на email - это email колонка
        if total_checked > 0:
            email_ratio = valid_emails / total_checked
            logger.debug(f"Email detection: {valid_emails}/{total_checked} = {email_ratio:.2f}")
            return email_ratio > 0.7

        return False

    def _detect_column_type(self, column_name: str, sample_data: pd.Series) -> str:
        """Базовое определение типа колонки по ключевым словам + анализ содержимого"""

        normalized_name = str(column_name).lower().strip()

        # СНИЛС
        if any(word in normalized_name for word in ['снилс', 'snils']):
            return 'snils'

        # ИНН
        if any(word in normalized_name for word in ['инн', 'ипн', 'ipn', 'inn']):
            return 'ipn'

        # Дата рождения
        if any(word in normalized_name for word in ['birthday', 'birth', 'рожден', 'дата рожд', 'date of birth', 'birthdate']):
            return 'birthday'

        # Email
        if any(word in normalized_name for word in ['email', 'почта', 'mail', 'мейл', 'e-mail']):
            return 'email'

        # Phone - проверяем как по названию, так и по содержимому
        if any(word in normalized_name for word in ['телефон', 'тел', 'phone', 'моб', 'mobile', 'номер владельца', 'контакт']):
            return 'phone'

        # Name fields (check specific fields BEFORE generic 'name')
        if any(word in normalized_name for word in ['фио', 'fio', 'full', 'полное имя', 'pib']):
            return 'full_name'
        if any(word in normalized_name for word in ['фамилия', 'last', 'surname', 'lastname']):
            return 'last_name'
        if any(word in normalized_name for word in ['отчество', 'middle', 'patronymic', 'fathername', 'middlename']):
            return 'middle_name'
        if any(word in normalized_name for word in ['имя', 'first', 'firstname']) and 'фамилия' not in normalized_name:
            return 'first_name'
        # Владелец, контактное лицо - тоже имя
        if any(word in normalized_name for word in ['владелец', 'owner', 'контактное лицо', 'ответственный']):
            return 'first_name'
        # Fallback: if just 'name' without qualifiers
        if 'name' in normalized_name and 'last' not in normalized_name and 'middle' not in normalized_name:
            return 'first_name'

        # Age
        if any(word in normalized_name for word in ['возраст', 'age', 'лет']):
            return 'age'

        # Gender
        if any(word in normalized_name for word in ['пол', 'gender', 'sex']):
            return 'gender'

        # Address fields
        if any(word in normalized_name for word in ['адрес', 'address', 'проживан', 'местожител', 'улица', 'street']):
            return 'address'
        if any(word in normalized_name for word in ['город', 'city']):
            return 'city'
        if any(word in normalized_name for word in ['регион', 'region', 'область', 'state']):
            return 'region'
        if any(word in normalized_name for word in ['страна', 'country']):
            return 'country'

        # УЛУЧШЕНИЕ: Для колонки "номер" - проверяем содержимое
        if any(word in normalized_name for word in ['number', 'номер']) and 'телефон' not in normalized_name and 'phone' not in normalized_name:
            if self._is_snils_data(sample_data):
                logger.info(f"Column '{column_name}' contains SNILS data, classifying as 'snils'")
                return 'snils'
            elif self._is_phone_data(sample_data):
                logger.info(f"Column '{column_name}' contains phone data, classifying as 'phone'")
                return 'phone'
            elif self._is_email_data(sample_data):
                logger.info(f"Column '{column_name}' contains email data, classifying as 'email'")
                return 'email'
            else:
                return 'document_number'

        if any(word in normalized_name for word in ['serial', 'серия']):
            return 'document_serial'

        # Job fields
        if any(word in normalized_name for word in ['должность', 'position', 'профессия', 'job']):
            return 'position'
        if any(word in normalized_name for word in ['компания', 'company', 'организация', 'work']):
            return 'company'
        if any(word in normalized_name for word in ['зарплат', 'salary', 'оплат', 'wage']):
            return 'salary'
        if any(word in normalized_name for word in ['опыт', 'experience', 'стаж']):
            return 'experience'

        # Date (general)
        if any(word in normalized_name for word in ['дата', 'date']) and 'рожден' not in normalized_name:
            return 'date'

        # Comment
        if any(word in normalized_name for word in ['комментарий', 'comment', 'примечание', 'note']):
            return 'comment'

        # ID
        if any(word in normalized_name for word in ['id', 'идентификатор', 'uid']) and 'snils' not in normalized_name:
            return 'id'

        # VIN
        if any(word in normalized_name for word in ['vin', 'вин', 'идентификационный номер автомобиля', 'vin_code', 'vin_номер']):
            return 'vin'

        # License plate
        if any(word in normalized_name for word in ['госномер', 'гос_номер', 'гос. номер', 'регномер', 'рег. номер',
                                                     'регистрационный номер', 'номер автомобиля', 'автономер',
                                                     'license_plate', 'license plate', 'car_number', 'auto_number']):
            return 'license_plate'

        # УЛУЧШЕНИЕ: Если не определили тип по названию - анализируем содержимое
        # Порядок важен: более специфичные типы идут первыми
        if self._is_snils_data(sample_data):
            logger.info(f"Column '{column_name}' auto-detected as 'snils' by content analysis")
            return 'snils'
        elif self._is_inn_data(sample_data):
            logger.info(f"Column '{column_name}' auto-detected as 'ipn' by content analysis")
            return 'ipn'
        elif self._is_phone_data(sample_data):
            logger.info(f"Column '{column_name}' auto-detected as 'phone' by content analysis")
            return 'phone'
        elif self._is_email_data(sample_data):
            logger.info(f"Column '{column_name}' auto-detected as 'email' by content analysis")
            return 'email'
        elif self._is_vin_data(sample_data):
            logger.info(f"Column '{column_name}' auto-detected as 'vin' by content analysis")
            return 'vin'
        elif self._is_license_plate_data(sample_data):
            logger.info(f"Column '{column_name}' auto-detected as 'license_plate' by content analysis")
            return 'license_plate'

        return 'additional'

    def _detect_and_correct_errors(self, df: pd.DataFrame, mapping: Dict[str, str]) -> Dict[str, str]:
        """Исправляет очевидные ошибки детекции"""

        corrected_mapping = mapping.copy()
        gender_values = {'м', 'ж', 'male', 'female', 'муж', 'жен', 'm', 'f'}

        for column, col_type in mapping.items():
            if col_type == 'city':
                sample_data = df[column].dropna().head(10)
                if not sample_data.empty:
                    gender_words = sample_data.astype(str).str.lower().isin(gender_values)
                    if bool(gender_words.any()):
                        logger.info(f"Corrected '{column}': city -> gender")
                        corrected_mapping[column] = 'gender'

            elif col_type == 'gender':
                sample_data = df[column].dropna().head(10)
                if not sample_data.empty:
                    # Если средняя длина > 10, вероятно это не пол
                    avg_len = sample_data.astype(str).str.len().mean()
                    if avg_len > 10:
                        logger.info(f"Corrected '{column}': gender -> additional")
                        corrected_mapping[column] = 'additional'

            elif col_type == 'phone':
                sample_data = df[column].dropna().head(10)
                if not sample_data.empty:
                    # Перепроверяем: если данные больше похожи на СНИЛС — исправляем
                    if self._is_snils_data(sample_data):
                        logger.info(f"Corrected '{column}': phone -> snils (checksum match)")
                        corrected_mapping[column] = 'snils'
                    # Если данные больше похожи на ИНН — исправляем
                    elif self._is_inn_data(sample_data):
                        logger.info(f"Corrected '{column}': phone -> ipn (INN pattern)")
                        corrected_mapping[column] = 'ipn'

        return corrected_mapping

    def detect(self, df: pd.DataFrame, prefer_ml: bool = False) -> Dict[str, str]:
        """
        Определяет типы колонок гибридным методом

        Args:
            df: DataFrame для анализа
            prefer_ml: предпочитать ли ML модель (по умолчанию False - сначала правила)

        Returns:
            Словарь {column_name: column_type}
        """

        if prefer_ml and self._ml_model_available:
            # Сначала ML, потом правила для неопределенных
            ml_mapping = self.detect_with_ml(df)
            unknown_count = sum(1 for v in ml_mapping.values() if v == 'additional')

            if unknown_count > len(df.columns) * 0.5:
                # Если ML не уверен в > 50% колонок, используем правила
                logger.info("ML confidence low, using rules as primary method")
                return self.detect_with_rules(df)

            return ml_mapping

        else:
            # Сначала правила, потом ML для неопределенных
            rule_mapping = self.detect_with_rules(df)
            unknown_count = sum(1 for v in rule_mapping.values() if v == 'additional')

            # Если правила не смогли определить > 50% колонок И есть минимум 10 строк, применяем ML
            if unknown_count > len(df.columns) * 0.5 and len(df) >= 10 and self._ml_model_available:
                logger.info(f"Rules detected {unknown_count}/{len(df.columns)} as additional, applying ML")

                # Применяем ML только к неопределенным колонкам
                unknown_cols = [col for col, typ in rule_mapping.items() if typ == 'additional']

                if unknown_cols:
                    unknown_df = df[unknown_cols].copy()
                    ml_mapping = self.detect_with_ml(unknown_df)

                    # Объединяем результаты
                    for col in unknown_cols:
                        if ml_mapping.get(col, 'additional') != 'additional':
                            rule_mapping[col] = ml_mapping[col]
                            logger.info(f"ML enhanced '{col}': additional -> {ml_mapping[col]}")

            return rule_mapping
