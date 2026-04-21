import pandas as pd
from typing import Dict
import logging
import re

logger = logging.getLogger(__name__)

class ColumnDetector:
    """Умный детектор колонок с коррекцией ошибок"""
    
    def __init__(self):
        # Базы знаний
        self.gender_values = {'м', 'ж', 'male', 'female', 'муж', 'жен', 'мужской', 'женский', 'm', 'f', 
                             'девушка', 'парень', 'женщина', 'мужчина'}
        self.city_keywords = {'Москва', 'санкт-петербург', 'спб', 'новосибирск', 'екатеринбург', 'казань', 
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
                        logger.debug(f"Column '{column}' contains gender values, changing type")
                        corrected_mapping[column] = 'gender'

            elif col_type == 'gender':
                sample_data = df[column].dropna().head(10)
                if not sample_data.empty:
                    sample_str = sample_data.astype(str).str.lower()
                    city_like = sample_str.str.contains('|'.join(self.city_keywords), na=False)
                    if city_like.any():
                        logger.debug(f"Column '{column}' contains city values, changing type")
                        corrected_mapping[column] = 'city'

            elif col_type == 'phone':
                sample_data = df[column].dropna().head(10)
                if not sample_data.empty:
                    if self._is_snils_data(sample_data):
                        logger.debug(f"Column '{column}' contains СНИЛС data, changing type from phone to snils")
                        corrected_mapping[column] = 'snils'
                    elif self._is_inn_data(sample_data):
                        logger.debug(f"Column '{column}' contains ИНН data, changing type from phone to ipn")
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

        # Колонка "=" — разделитель в базах данных типа Меридиан, пропускаем
        if normalized_name in ('=', '==', '==='):
            return 'additional'

        # Удаляем суффиксы _2, _3 и т.д. для обработки дубликатов колонок
        normalized_name = re.sub(r'_\d+$', '', normalized_name)

        # Автомобильные поля
        if any(word in normalized_name for word in ['гос.номер', 'гос номер', 'госномер', 'рег.номер', 'рег номер', 'regnum', 'grz', 'license_plate', 'госрег', 'рег знак', 'plate', 'car_number', 'car number', 'номер авто', 'номер машины', 'автономер', 'номер тс']):
            return 'license_plate'
        elif any(word in normalized_name for word in ['vin', 'вин', 'vin-код', 'вин-код', 'vinkod']):
            return 'vin'
        elif any(word in normalized_name for word in ['марка', 'brand', 'make', 'производитель авто', 'car_brand', 'car brand', 'марка авто', 'марка машины', 'марка тс']) and 'компании' not in normalized_name:
            return 'brand'
        elif any(word in normalized_name for word in ['модель авто', 'model авто', 'модель тс', 'car_model', 'car model', 'модель машины']) or normalized_name in ['модель', 'model']:
            return 'model'
        elif any(word in normalized_name for word in ['год выпуска', 'год.выпуска', 'year выпуска', 'год тс', 'car_year', 'год авто', 'год машины']):
            return 'year'
        elif any(word in normalized_name for word in ['цвет', 'color', 'colour', 'цвет тс', 'car_color', 'car color', 'цвет авто', 'цвет машины']):
            return 'color'
        # Поля юрлиц
        elif any(word in normalized_name for word in ['наименование', 'company_name', 'название орг', 'название компании', 'org_name', 'юрлицо']) or \
             (any(word in normalized_name for word in ['компания', 'company', 'организация', 'firm']) and 'телефон' not in normalized_name):
            return 'company_name'
        elif any(word in normalized_name for word in ['огрн', 'ogrn']):
            return 'ogrn'
        elif any(word in normalized_name for word in ['кпп', 'kpp']):
            return 'kpp'
        elif any(word in normalized_name for word in ['оквэд', 'okved', 'квэд']):
            return 'okved'
        elif any(word in normalized_name for word in ['юридический адрес', 'юр.адрес', 'юр адрес', 'legal_address']):
            return 'legal_address'
        elif any(word in normalized_name for word in ['фактический адрес', 'факт.адрес', 'факт адрес', 'actual_address']):
            return 'actual_address'
        elif any(word in normalized_name for word in ['директор', 'руководитель', 'director', 'генеральный директор']):
            return 'director'
        elif any(word in normalized_name for word in ['сайт', 'website', 'web site', 'url компании']) or normalized_name in ['web', 'сайт']:
            return 'website'
        elif any(word in normalized_name for word in ['дата регистрации', 'reg_date', 'registration_date', 'дата рег']):
            return 'registration_date'

        # Обрабатываем Unnamed колонки - пробуем определить по содержимому
        if 'unnamed' in normalized_name:
            if not sample_data.empty:
                # Проверяем содержимое на паттерны
                sample_str = sample_data.dropna().astype(str).str.strip()
                if len(sample_str) > 0:
                    # Проверяем на email
                    if sample_str.str.contains(r'[\w\.-]+@[\w\.-]+', regex=True, na=False).any():
                        return 'email'
                    # Проверяем на ИНН: ровно 10 или 12 чистых цифр (до проверки phone!)
                    inn_count = sample_str.str.match(r'^\d{10}$|^\d{12}$', na=False).sum()
                    if inn_count >= len(sample_str) * 0.5:
                        return 'ipn'
                    # Проверяем на телефон (только если не ИНН)
                    if sample_str.str.contains(r'[\d\+\(\)\-\s]{7,}', regex=True, na=False).any():
                        phone_count = sample_str.str.contains(r'^[\+\d]', regex=True, na=False).sum()
                        if phone_count >= len(sample_str) * 0.3:  # Хотя бы 30% похожи на телефоны
                            return 'phone'
                    # VIN — 17 символов A-HJ-NPR-Z0-9
                    if sample_str.str.match(r'^[A-HJ-NPR-Z0-9]{17}$', na=False).sum() >= len(sample_str) * 0.4:
                        return 'vin'
                    # Гос. номер СНГ (RU/UA/KZ/BY/AM/AZ/MD/UZ)
                    _cis_plate = (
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
                    if sample_str.str.match(_cis_plate, na=False).sum() >= len(sample_str) * 0.4:
                        return 'license_plate'
                    # ОГРН — 13 цифр
                    if sample_str.str.match(r'^\d{13}$', na=False).sum() >= len(sample_str) * 0.4:
                        return 'ogrn'
                    # Проверяем на ФИО (несколько слов через пробел)
                    multi_word = sample_str.str.contains(r'^[А-Яа-яA-Za-z]+\s+[А-Яа-яA-Za-z]+', regex=True, na=False)
                    if multi_word.sum() >= len(sample_str) * 0.5:  # Хотя бы 50% - многословные
                        return 'full_name'
            return 'additional'

        # Составные имена колонок из multi-row шапок (напр. "Сотрудник_Имя", "Создал_Дата")
        # Поля, относящиеся к сотрудникам/системным данным, а не к клиенту — в additional
        NON_CLIENT_PREFIXES = [
            'сотрудник_', 'создал_', 'информация_', 'менеджер_', 'оператор_',
            'врач_', 'специалист_', 'исполнитель_', 'работник_', 'консультант_',
        ]
        if any(normalized_name.startswith(p) for p in NON_CLIENT_PREFIXES):
            return 'additional'

        # СНИЛС
        if any(word in normalized_name for word in ['снилс', 'snils']):
            return 'snils'
        # ИНН/ИПН
        elif any(word in normalized_name for word in ['инн', 'ипн', 'ipn', 'inn']):
            return 'ipn'
        # Паспорт — только если это объединённое поле (серия+номер вместе)
        elif any(word in normalized_name for word in ['серия и номер', 'серия_и_номер', 'серия номер', 'seria i nomer']):
            return 'passport'
        elif normalized_name in ('паспорт', 'passport') or (
            any(word in normalized_name for word in ['паспорт', 'passport'])
            and not any(word in normalized_name for word in ['серия', 'serial', 'номер', 'number', 'series'])
        ):
            return 'passport'
        # Серия паспорта (отдельная колонка)
        elif any(word in normalized_name for word in ['серия паспорта', 'серия пасп', 'passport series', 'passport serial']):
            return 'document_serial'
        # Номер паспорта (отдельная колонка)
        elif any(word in normalized_name for word in ['номер паспорта', 'номер пасп', 'passport number', 'passport no']):
            return 'document_number'
        # Водительское удостоверение
        elif any(word in normalized_name for word in ['водит', 'driver', 'drlic', 'вудостовер', 'ву ']):
            return 'driver_license'
        # Дата рождения
        # ВАЖНО: "место рождения", "регион рождения" и т.п. — это НЕ дата рождения, а место
        elif any(word in normalized_name for word in ['birthday', 'birth', 'рожден', 'дата рожд', 'date of birth', 'birthdate', 'день рожд']):
            birthplace_keywords = ['место', 'регион', 'населен', 'пункт', 'город', 'страна', 'район', 'область']
            if any(keyword in normalized_name for keyword in birthplace_keywords):
                return 'address'
            return 'birthday'
        # Адрес
        elif any(word in normalized_name for word in ['адрес', 'address', 'проживан', 'местожител']):
            return 'address'
        # Номер/серия (для документов — общий fallback)
        elif any(word in normalized_name for word in ['number', 'номер']) and 'телефон' not in normalized_name and 'phone' not in normalized_name:
            # Если содержимое похоже на СНИЛС (XXX-XXX-XXX XX) — возвращаем snils
            if not sample_data.empty:
                sample_str = sample_data.dropna().astype(str).str.strip()
                snils_count = sample_str.str.match(r'^\d{3}-\d{3}-\d{3}\s\d{2}$').sum()
                if snils_count >= len(sample_str) * 0.4:
                    return 'snils'
            return 'document_number'
        elif any(word in normalized_name for word in ['serial', 'серия']):
            return 'document_serial'
        # ФИО варианты - расширенный список
        elif normalized_name in ['фио', 'fio', 'pib', 'пиб'] or any(word in normalized_name for word in ['full name', 'полное имя', 'full_name', 'владелец', 'контакт', 'представитель', 'клиент', 'customer']) or (
            normalized_name.endswith('_name') and not any(word in normalized_name for word in [
                'last_name', 'first_name', 'middle_name', 'full_name',
                'place_name', 'vendor_name', 'base_name', 'product_name', 'company', 'org_name',
            ])
        ):
            # NEGATIVE KEYWORDS: если название содержит эти слова, это НЕ ФИО
            non_name_keywords = ['должност', 'position', 'информация', 'info', 'данные', 'data', 'описание', 'description']
            if any(keyword in normalized_name for keyword in non_name_keywords):
                return 'additional'  # Это метаданные, не ФИО
            return 'full_name'
        elif normalized_name in ['surname', 'фамилия', 'last name'] or (any(word in normalized_name for word in ['фамилия', 'last', 'surname']) and 'имя' not in normalized_name):
            non_last_name_keywords = ['date', 'дата', 'time', 'login', 'seen', 'update', 'visit', 'access', 'active', 'stamp']
            if any(k in normalized_name for k in non_last_name_keywords):
                return 'additional'
            return 'last_name'
        elif normalized_name in ['name', 'имя', 'first name'] or (any(word in normalized_name for word in ['имя', 'first']) and 'фамилия' not in normalized_name and normalized_name != 'surname'):
            return 'first_name'
        elif normalized_name in ['fathername', 'отчество', 'middle name'] or any(word in normalized_name for word in ['отчество', 'middle', 'patronymic']):
            return 'middle_name'
        # Контакты
        elif any(word in normalized_name for word in ['email', 'почта', 'mail', 'мейл', 'e-mail', 'e_mail']):
            return 'email'
        elif normalized_name in ['telegram', 'tg_login', 'tg_username', 'tg_nick', 'telegram_login', 'telegram_username', 'тг_логин', 'tg_логин'] or \
             any(word in normalized_name for word in ['telegram', 'телеграм', 'тг_']):
            # Исключаем telegram_id (числовой идентификатор, не логин)
            if any(w in normalized_name for w in ['_id', ' id', 'id_']):
                return 'additional'
            return 'telegram_username'
        elif any(word in normalized_name for word in ['телефон', 'phone', 'tel', 'моб', 'mobile', 'тел']):
            # NEGATIVE KEYWORDS: если название содержит эти слова, это НЕ телефон
            non_phone_keywords = ['unp', 'окпо', 'okpo', 'огрн', 'ogrn', 'егрпоу', 'edrpou',
                                 'р/с', 'р\\с', 'рс', 'счет', 'account', 'бик', 'bik', 'мфо', 'mfo',
                                 'кпп', 'kpp', 'название', 'name', 'банк', 'bank', 'к/с', 'кс']
            if any(keyword in normalized_name for keyword in non_phone_keywords):
                return 'additional'  # Это банковские/юр. данные, не телефон

            # Проверяем, похоже ли содержимое на телефон
            if not sample_data.empty:
                sample_str = sample_data.astype(str).str.strip()
                # Проверяем первые несколько значений на наличие цифр и телефонных паттернов
                phone_like = sample_str.str.contains(r'[\d\+\(\)\-\s]{7,}', regex=True, na=False)
                if phone_like.any():
                    return 'phone'
            return 'phone'  # По умолчанию считаем телефоном, если в названии есть ключевые слова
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

        # Системный номер (ID записи в системах типа Меридиан)
        elif any(word in normalized_name for word in ['системный номер', 'system number', 'sys_num', 'sn']):
            return 'id'
        # Колонки с префиксом id_ (id_OB_OKR, id_RODST, id_OSV и т.п.)
        elif normalized_name.startswith('id_') or normalized_name.startswith('id '):
            return 'id'
        # ID / идентификатор (linking column для датасетов)
        elif any(word in normalized_name for word in ['id', 'идентификатор', 'uid', 'код', 'code']) \
             and 'snils' not in normalized_name and 'паспорт' not in normalized_name \
             and 'телефон' not in normalized_name and 'phone' not in normalized_name \
             and 'почт' not in normalized_name and 'email' not in normalized_name:
            return 'id'

        return 'additional'
    
    def normalize_value(self, value) -> str:
        """Нормализация значения"""
        if pd.isna(value):
            return ""
        return str(value).lower().strip()