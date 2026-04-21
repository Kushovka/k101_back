from pathlib import Path
from typing import AsyncGenerator, Dict, Any, Optional
import pandas as pd
import csv
import asyncio
import re
import logging
from chardet import detect as _chardet_detect


def _detect_encoding(raw_data: bytes) -> str:
    """
    Detect encoding with fallback logic for Cyrillic files.

    chardet often confuses Windows-1251 with KOI8-R.
    When it suggests KOI8-R (or other legacy Cyrillic), we compare
    both candidates and pick the one that decodes with fewer replacement chars.
    """
    result = _chardet_detect(raw_data)
    detected = (result.get('encoding') or 'utf-8').lower().replace('-', '').replace('_', '')

    # Prefer UTF-8 when clearly detected with high confidence
    if detected == 'utf8' and (result.get('confidence') or 0) > 0.8:
        return 'utf-8'

    # Candidates to try for Cyrillic files (in priority order)
    CYRILLIC_LEGACY = {'koi8r', 'koi8u', 'cp866', 'iso88595', 'maccyrillic'}
    if detected in CYRILLIC_LEGACY or detected in {'cp1251', 'windows1251'}:
        candidates = ['cp1251', detected, 'utf-8']
    else:
        return result.get('encoding') or 'utf-8'

    def _score(enc: str) -> int:
        """Count replacement characters — lower is better."""
        try:
            text = raw_data.decode(enc, errors='replace')
            return text.count('\ufffd')
        except (LookupError, UnicodeDecodeError):
            return len(raw_data)

    best = min(dict.fromkeys(candidates), key=_score)
    return best

from ...core.base_parser import BaseParser
from .column_detector import ColumnDetector
from ....utils.validators import DataValidator
from ..column_detection_hybrid import HybridColumnDetector
from ..header_detection import detect_has_header
from ..llm_header_generator import create_llm_header_generator

logger = logging.getLogger(__name__)

class CSVParser(BaseParser):
    # ОПТИМИЗАЦИЯ: Предкомпилированные regex паттерны для ускорения парсинга
    EMAIL_PATTERN = re.compile(r'[\w\.-]+@[\w\.-]+\.\w+')
    PHONE_PATTERN = re.compile(r'[\+\d][\d\(\)\-\s\u2010-\u2015\u2212]{6,}')
    MULTIWORD_PATTERN = re.compile(r'^[А-Яа-яA-Za-z]+\s+[А-Яа-яA-Za-z]+', re.UNICODE)
    SINGLE_WORD_PATTERN = re.compile(r'^[А-Яа-яA-Za-z]+$', re.UNICODE)
    DATE_PATTERN = re.compile(r'\d{2}[./\-]\d{2}[./\-]\d{2,4}')
    # ISO 8601 формат: 2022-11-10T17:30:35+03:00 или 2022-11-10T17:30:35Z
    ISO_DATE_PATTERN = re.compile(r'\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}')
    SNILS_PATTERN = re.compile(r'\d{3}[-\s]?\d{3}[-\s]?\d{3}[-\s]?\d{2}')
    INN_PATTERN = re.compile(r'^\d{10,12}$')
    VIN_PATTERN = re.compile(r'\b[A-HJ-NPR-Z0-9]{17}\b')
    PLATE_PATTERN = re.compile(
        r'(?:'
        r'[А-ЯA-Z]\d{3}[А-ЯA-Z]{2}\d{2,3}'   # RU/KG/TJ/TM: А000АА77
        r'|[А-ЯA-Z]{2}\d{4}[А-ЯA-Z]{2}'        # UA: АА0000АА
        r'|\d{3}[A-Z]{2,3}\d{2}'                # KZ: 777ABC02
        r'|\d{4}[А-ЯA-Z]{2}\d'                  # BY: 1234АА7
        r'|\d{2}[А-ЯA-Z]{2}\d{3}'              # AM: 00АА000
        r'|[А-ЯA-Z]{2}\d{3}[А-ЯA-Z]{2}'        # MD: АА000АА
        r'|\d{2}[A-Z]{2}\d{3}'                  # AZ: 10AA000
        r'|\d{2}[A-Z]\d{3}[A-Z]{2}'             # UZ: 01A123AA
        r')'
    )

    def __init__(self, use_ml_detection: bool = False):
        self.detector = ColumnDetector()
        self.hybrid_detector = HybridColumnDetector(use_ml=use_ml_detection, ml_threshold=0.65)
        self.validator = DataValidator()
        self.use_ml_detection = use_ml_detection
        # Генератор заголовков через LLM для файлов без заголовков
        self.llm_header_gen = create_llm_header_generator()

    def can_parse(self, filename: str) -> bool:
        return filename.lower().endswith(".csv")

    async def parse_file(self, file_path: Path) -> AsyncGenerator[Dict[str, Any], None]:  # type: ignore
        """
        Асинхронно читает CSV порциями и отдаёт готовые записи по одной.
        Автоматически определяет наличие заголовков.
        """
        column_mapping: Optional[Dict[str, str]] = None
        preprocessed_file: Optional[Path] = None  # для cleanup временного файла

        try:
            # ОПТИМИЗИРОВАНО: Объединяем детекцию кодировки и разделителя в один проход
            # Читаем 32KB один раз для обоих детекций (было 2 прохода по 10KB + 5KB)
            with open(file_path, 'rb') as f:
                raw_data = f.read(32768)  # 32KB достаточно для обеих детекций

            # Определяем кодировку из бинарных данных
            enc = _detect_encoding(raw_data)

            # Декодируем для определения разделителя (используем те же данные)
            try:
                sample = raw_data.decode(enc, errors='replace')[:8000]
            except (UnicodeDecodeError, LookupError):
                sample = raw_data.decode('utf-8', errors='replace')[:8000]
                enc = 'utf-8'

            # Определяем разделитель из декодированного sample
            try:
                dialect = csv.Sniffer().sniff(sample=sample, delimiters=";,|\t")
                delimiter = dialect.delimiter
            except csv.Error:
                # Fallback: пробуем определить по частоте символов
                delimiter = max([',', ';', '\t', '|'], key=lambda d: sample.count(d))

            logger.info(f"Detected encoding: {enc}, delimiter: {repr(delimiter)}")

            # Препроцессинг: если файл содержит \x1a (SUB) — многострочные значения полей
            # (формат баз данных типа Меридиан: multiline values separated by \x1a\x1a)
            if b'\x1a' in raw_data:
                file_path = self._preprocess_sub_delimited_file(file_path, enc)
                preprocessed_file = file_path  # запоминаем для cleanup
                logger.info(f"Preprocessed file with SUB delimiters: {file_path}")

            # Автодетекция пролога (строки перед реальными CSV-данными)
            skiprows = self.detect_preamble_rows(file_path, enc, delimiter)

            # Сначала читаем небольшой кусок для определения наличия заголовков
            # Обёрнуто в asyncio.wait_for — защита от зависания на кривых файлах
            try:
                df_test = await asyncio.wait_for(
                    asyncio.to_thread(
                        pd.read_csv,
                        file_path,
                        sep=delimiter,
                        encoding=enc,
                        encoding_errors='replace',
                        nrows=100,
                        header=0,
                        skiprows=skiprows if skiprows > 0 else None,
                        on_bad_lines='warn',
                    ),
                    timeout=100,
                )
            except asyncio.TimeoutError:
                raise RuntimeError(
                    f"[PARSE] pd.read_csv timed out after 100s on {file_path.name} "
                    f"— возможно кривой файл (незакрытые кавычки, битая кодировка)"
                )

            # Определяем наличие заголовков
            has_header = detect_has_header(df_test)

            # Пытаемся прочитать файл с разными уровнями строгости
            reader = None
            parse_error = None

            # Читаем файл с C engine (быстрее) и пропуском битых строк
            # ОПТИМИЗИРОВАНО: low_memory=True + dtype=str для консистентных типов
            # MySQL/PostgreSQL дампы используют \N для NULL
            _NULL_VALUES = [r'\N', 'NULL', 'null', 'None', 'NONE', 'N/A', 'n/a', '#N/A']

            if has_header:
                reader = pd.read_csv(
                    file_path,
                    sep=delimiter,
                    encoding=enc,
                    encoding_errors='replace',
                    dtype=str,        # БЕЗОПАСНОСТЬ: все колонки как строки
                    low_memory=True,  # ОПТИМИЗАЦИЯ: экономия памяти
                    chunksize=5000,   # ОПТИМИЗАЦИЯ: уменьшен для снижения пикового потребления
                    header=0,
                    skiprows=skiprows if skiprows > 0 else None,
                    on_bad_lines='skip',  # Пропускаем битые строки
                    na_values=_NULL_VALUES,
                    keep_default_na=True,
                )
            else:
                reader = pd.read_csv(
                    file_path,
                    sep=delimiter,
                    encoding=enc,
                    encoding_errors='replace',
                    dtype=str,        # БЕЗОПАСНОСТЬ: все колонки как строки
                    low_memory=True,  # ОПТИМИЗАЦИЯ: экономия памяти
                    chunksize=5000,   # ОПТИМИЗАЦИЯ: уменьшен для снижения пикового потребления
                    header=None,
                    skiprows=skiprows if skiprows > 0 else None,
                    on_bad_lines='skip',
                    na_values=_NULL_VALUES,
                    keep_default_na=True,
                )

            async for records in self._process_chunks(reader, has_header=has_header):
                for rec in records:
                    yield rec

        except pd.errors.ParserError as e:
            logger.error(f"Ошибка парсинга {file_path}: {e}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Ошибка парсинга {file_path}: {e}", exc_info=True)
            raise
        finally:
            # Cleanup временного файла от препроцессинга SUB-разделителей
            if preprocessed_file and preprocessed_file.exists():
                try:
                    import os
                    os.unlink(preprocessed_file)
                except OSError:
                    pass

    def _preprocess_sub_delimited_file(self, file_path: Path, encoding: str) -> Path:
        """
        Препроцессинг файлов с \x1a\x1a (SUB) разделителями многострочных полей.

        В базах данных типа Меридиан многострочные значения полей разделяются
        символами \x1a\x1a. Текст внутри поля может содержать \r\n (переносы строк),
        которые ломают CSV парсинг.

        Алгоритм:
        1. Читаем файл бинарно
        2. Заменяем \x1a\x1a на пробел (схлопываем маркер конца multivalue)
        3. Заменяем \r\n вн��три multivalue-полей на пробел (оставляем только итоговые строки)
        4. Записываем во временный файл
        """
        import tempfile

        with open(file_path, 'rb') as f:
            data = f.read()

        # Стратегия: разбиваем по строкам, пересобирае�� корректные CSV-строки.
        # Строка CSV начинается с числа (Системный номе��) или заголовка.
        # Строки, не начинающиеся с нового Системный номер — часть преды��ущего поля.

        text = data.decode(encoding, errors='replace')

        # Убираем символы SUB (\x1a)
        text = text.replace('\x1a', ' ')

        # Склеиваем строки, являющиеся продолжением multivalue-поля.
        # Стратегия: полноценная CSV-строка имеет примерно столько же разделителей
        # как заголовок. Строка с меньшим числом — продолжение предыдущей.
        lines = text.split('\n')
        result_lines = []
        delimiter = ';'

        # Считаем количество колонок из заголовка
        header_col_count = (lines[0].count(delimiter) + 1) if lines else 1

        for i, line in enumerate(lines):
            stripped = line.rstrip('\r')
            if not stripped:
                continue

            col_count = stripped.count(delimiter) + 1

            # Заголовок (первая строка) всегда отдельно
            if not result_lines:
                result_lines.append(stripped)
            elif col_count >= header_col_count * 0.7:
                # Полноценная строка CSV (достаточно колонок)
                result_lines.append(stripped)
            elif stripped[0:1].isdigit():
                # Начало новой записи (Системный номер) — даже если мало колонок
                # (multivalue-поле обрезало строку, продолжение будет склеено позже)
                result_lines.append(stripped)
            else:
                # Продолжение предыдущей строки — склеиваем через пробел
                result_lines[-1] = result_lines[-1] + ' ' + stripped

        # Записываем во временный файл
        tmp = tempfile.NamedTemporaryFile(
            mode='w', suffix='.csv', delete=False, encoding=encoding, errors='replace'
        )
        tmp.write('\n'.join(result_lines))
        tmp.close()

        return Path(tmp.name)

    async def _process_chunks(self, reader, has_header: bool = True) -> AsyncGenerator[list[Dict[str, Any]], None]:
        """
        Асинхронная обработка чанков через asyncio.to_thread

        Args:
            reader: pandas CSV reader
            has_header: есть ли заголовки в файле
        """
        column_mapping: Optional[Dict[str, str]] = None

        for chunk in reader:
            if chunk.empty:
                continue

            if column_mapping is None:
                if has_header:
                    # Файл с заголовками - используем гибридный детектор
                    if self.use_ml_detection:
                        column_mapping = self.hybrid_detector.detect(chunk)
                    else:
                        column_mapping = self.detector.map_columns(chunk)
                else:
                    # Файл БЕЗ заголовков - колонки имеют числовые имена (0, 1, 2...)
                    logger.info("No headers in file, attempting LLM header generation")

                    # ========== НОВОЕ: LLM генерация заголовков ==========
                    llm_headers = None
                    if self.llm_header_gen.enabled:
                        try:
                            llm_headers = self.llm_header_gen.generate_headers(chunk)
                            if llm_headers:
                                logger.info(f"✅ LLM generated headers: {llm_headers}")
                                # Переименовываем колонки DataFrame
                                chunk.columns = llm_headers
                                # Теперь у нас есть осмысленные заголовки!
                                # Используем обычную rule-based детекцию
                                column_mapping = self.detector.map_columns(chunk)
                            else:
                                logger.warning("LLM header generation returned None, fallback to content detection")
                        except Exception as e:
                            logger.error(f"LLM header generation failed: {e}", exc_info=True)

                    # Если LLM не сработал - используем старую логику
                    if llm_headers is None:
                        logger.info("Using content-based detection (no LLM headers)")
                        if self.use_ml_detection:
                            # ML модель определит типы колонок по их содержимому
                            logger.info("Trying ML detection for headerless file")
                            column_mapping = self.hybrid_detector.detect(chunk, prefer_ml=True)
                        else:
                            # Без ML используем rule-based детекцию по содержимому
                            logger.info("ML detection disabled, using rule-based content analysis")
                            column_mapping = self.detector.map_columns(chunk)

                    # Проверяем, что хоть что-то распознано (не все additional)
                    non_additional = sum(1 for v in column_mapping.values() if v != 'additional')
                    if non_additional == 0:
                        logger.warning("No columns detected, trying smart column order detection")
                        # Пробуем определить по порядку и содержимому
                        column_mapping = self._detect_columns_by_order_and_content(chunk)

                if not column_mapping:
                    logger.warning("Не удалось определить маппинг колонок, используем как есть")
                    column_mapping = {str(col): "additional" for col in chunk.columns}

                # Нормализуем ключи маппинга в строки: для файлов без заголовков
                # pandas даёт числовые имена колонок (0, 1, 2...), а _process_dataframe
                # ищет по str(column) — без нормализации все колонки падают в 'additional'
                column_mapping = {str(k): v for k, v in column_mapping.items()}

                logger.info(f"Column mapping: {column_mapping}")

            records = await asyncio.to_thread(self._process_dataframe, chunk, column_mapping)
            yield records

    # Строки, которые считаются NULL в дампах MySQL/PostgreSQL
    _NULL_STRINGS = frozenset([r'\N', '\\N', 'NULL', 'null', 'None', 'NONE', 'N/A', 'n/a', '#N/A'])

    def _clean_value(self, value: Any) -> str:
        """Очищает значение, убирает .0 у целых чисел"""
        if pd.isna(value):
            return ""

        # Если это число с плавающей точкой
        if isinstance(value, (float, int)):
            # Проверяем, является ли число целым
            if isinstance(value, float) and value.is_integer():
                return str(int(value))
            return str(value)

        str_value = str(value).strip()

        # NULL-представления из дампов MySQL/PostgreSQL
        if str_value in self._NULL_STRINGS:
            return ""

        # Убираем .0 из строковых представлений чисел
        if str_value.endswith('.0'):
            try:
                float_val = float(str_value)
                if float_val.is_integer():
                    return str(int(float_val))
            except ValueError:
                pass

        return str_value

    def _normalize_address(self, value: str) -> str:
        """
        Нормализует адреса в JSON-массив формате.

        Некоторые источники хранят адрес как:
          '664009    [" Иркутская обл"," "," Иркутск г"," ул Советская"," д.176"," кв.8'
        → '664009, Иркутская обл, Иркутск г, ул Советская, д.176, кв.8'
        """
        if not value or ('[' not in value and '"' not in value):
            return value

        # Извлекаем индекс (6 цифр в начале)
        postal_match = re.match(r'^(\d{5,6})\s*', value)
        postal_code = postal_match.group(1) if postal_match else None

        # Извлекаем все строки в кавычках
        parts = re.findall(r'"([^"]*)"', value)
        parts = [p.strip() for p in parts if p.strip()]

        if not parts:
            return value

        result = ', '.join(parts)
        if postal_code and not any(p.startswith(postal_code) for p in parts):
            result = postal_code + ', ' + result

        return result

    def _process_dataframe(self, df: pd.DataFrame, column_mapping: Dict[str, str]) -> list[Dict[str, Any]]:
        processed_records: list[Dict[str, Any]] = []

        # OPTIMIZATION: to_dict('records') is 2-5x faster than iterrows()
        for row in df.to_dict('records'):
            person_data: Dict[str, Any] = {
                "first_name": None,
                "last_name": None,
                "middle_name": None,
                "age": None,
                "email": None,
                "gender": None,
                "phone": None,
                "snils": None,
                "ipn": None,
                "driver_license": None,
                "passport": None,
                "birthday": None,
                "address": None,
                "city": None,
                "linking_id": None,
                "linking_ids": [],
            }
            person_additional: Dict[str, str] = {}
            doc_serial: Optional[str] = None
            doc_number: Optional[str] = None

            for column, value in row.items():
                if pd.isna(value) or str(value).strip() == "":
                    continue

                col_type = column_mapping.get(str(column), "additional")
                str_value = self._clean_value(value)

                if col_type == "id":
                    # Сохраняем ВСЕ id колонки в linking_ids как "column_name:value"
                    person_data["linking_ids"].append(f"{column}:{str_value}")
                    # Первый id также в linking_id (обратная совместимость)
                    if person_data["linking_id"] is None:
                        person_data["linking_id"] = str_value
                    # Все id-колонки также в additional для доступа по имени
                    person_additional[str(column)] = str_value
                elif col_type == "full_name":
                    parsed_name = self._parse_full_name(str_value)
                    for key in ["last_name", "first_name", "middle_name"]:
                        if person_data[key] is None:
                            person_data[key] = parsed_name.get(key)
                elif col_type == "timestamp":
                    # ISO datetime (2022-11-10T17:30:35, 1961-07-04 00:00:00.000) → birthday
                    if person_data["birthday"] is None:
                        person_data["birthday"] = self.validator.validate_birthday(value)
                    else:
                        person_additional[str(column)] = str_value
                elif col_type in person_data:
                    # Если основное поле уже заполнено, добавляем в additional с оригинальным именем колонки
                    if person_data[col_type] is not None:
                        person_additional[str(column)] = str_value
                        continue
                    if col_type == "age":
                        person_data["age"] = self.validator.validate_age(value)
                    elif col_type == "email":
                        person_data["email"] = self.validator.validate_email(value)
                    elif col_type == "gender":
                        person_data["gender"] = self.validator.validate_gender(value)
                    elif col_type == "phone":
                        person_data["phone"] = self.validator.validate_phone(value)
                    elif col_type == "snils":
                        person_data["snils"] = self.validator.validate_snils(value)
                    elif col_type == "ipn":
                        person_data["ipn"] = self.validator.validate_ipn(value)
                    elif col_type == "driver_license":
                        person_data["driver_license"] = self.validator.validate_driver_license(value)
                    elif col_type == "passport":
                        person_data["passport"] = self.validator.validate_passport(value)
                    elif col_type == "birthday":
                        person_data["birthday"] = self.validator.validate_birthday(value)
                    elif col_type == "address":
                        person_data["address"] = self._normalize_address(str_value)
                    elif col_type == "city":
                        person_data["city"] = str_value
                    else:
                        person_data[col_type] = str_value
                elif col_type == "document_serial":
                    doc_serial = re.sub(r'\D', '', str_value)
                elif col_type == "document_number":
                    doc_number = re.sub(r'\D', '', str_value)
                else:
                    person_additional[str(column)] = str_value

            # Объединяем серию и номер паспорта если оба присутствуют и passport не заполнен
            if person_data["passport"] is None and doc_serial and doc_number:
                combined = f"{doc_serial} {doc_number}"
                person_data["passport"] = self.validator.validate_passport(combined)

            # ========== CRITICAL: Извлечение идентификаторов из строки ==========
            # Даже если колонки не определены, ищем email/phone/имя во ВСЕХ значениях строки
            # Это критично для файлов без заголовков, где column_mapping может быть неточным

            # 1. Извлекаем email из дополнительных полей, если основное поле пусто
            if person_data.get("email") is None:
                # Сначала пробуем валидатор (он ищет по ключевым словам)
                if person_additional:
                    extracted_email = self.validator.extract_email_from_dict(person_additional)
                    if extracted_email:
                        person_data["email"] = extracted_email
                        logger.debug(f"Extracted email from additional_data: {extracted_email}")

                # Если не нашли - ищем по паттерну только в колонках,
                # тип которых не определён (additional) или явно email-связан.
                # НЕ сканируем address, phone, snils и другие известные поля —
                # иначе email вытаскивается из адресов, комментариев и прочего мусора.
                _non_email_types = frozenset({
                    'phone', 'snils', 'ipn', 'address', 'city', 'region', 'country',
                    'birthday', 'age', 'gender', 'last_name', 'first_name', 'middle_name',
                    'full_name', 'passport', 'driver_license', 'vin', 'license_plate',
                    'brand', 'model', 'year', 'color', 'salary', 'date', 'id',
                    'comment', 'position', 'company', 'experience',
                })
                if person_data.get("email") is None:
                    for column, value in row.items():
                        col_type = column_mapping.get(str(column), 'additional')
                        if col_type in _non_email_types:
                            continue
                        if pd.isna(value):
                            continue
                        str_val = str(value)
                        # ОПТИМИЗАЦИЯ: Быстрая проверка на @ перед regex
                        if '@' not in str_val:
                            continue
                        match = self.EMAIL_PATTERN.search(str_val)
                        if match:
                            extracted = match.group(0)
                            validated = self.validator.validate_email(extracted)
                            if validated:
                                person_data["email"] = validated
                                logger.info(f"Found email in row by pattern: {validated} (column {column})")
                                break  # EARLY EXIT

            # 2. Извлекаем phone из дополнительных полей, если основное поле пусто
            if person_data.get("phone") is None:
                # ОПТИМИЗИРОВАНО: Объединённый поиск с early exit
                phone_found = False

                # Сначала пробуем в additional_data (приоритетные ключи)
                if person_additional and not phone_found:
                    for key, value in person_additional.items():
                        validated_phone = self.validator.validate_phone(value)
                        if validated_phone:
                            person_data["phone"] = validated_phone
                            logger.debug(f"Extracted phone from additional_data[{key}]: {validated_phone}")
                            phone_found = True
                            break  # EARLY EXIT

                # Если не нашли - ищем во ВСЕХ значениях строки
                if not phone_found:
                    for column, value in row.items():
                        if pd.isna(value):
                            continue
                        str_val = str(value).strip()
                        # ОПТИМИЗАЦИЯ: Быстрая проверка минимальной длины
                        # Убрана верхняя граница — телефоны с доб. номерами могут быть длинными
                        if len(str_val) < 7:
                            continue  # Слишком короткое для телефона
                        # Пропускаем ИНН: чистые цифры длиной 10 или 12 без спецсимволов
                        if str_val.isdigit() and len(str_val) in (10, 12):
                            continue
                        # Пропускаем СНИЛС: формат XXX-XXX-XXX XX
                        if re.match(r'^\d{3}-\d{3}-\d{3}\s\d{2}$', str_val):
                            continue
                        # Проверяем, похоже ли на телефон
                        if self.PHONE_PATTERN.match(str_val):
                            validated = self.validator.validate_phone(str_val)
                            if validated:
                                person_data["phone"] = validated
                                logger.info(f"Found phone in row by pattern: {validated} (column {column})")
                                break  # EARLY EXIT

            # 3. НЕ извлекаем имя автоматически из строк!
            # Причина: несколько слов могут быть НЕ ФИО (адрес, описание, etc)
            # Только если колонка определена как full_name - тогда парсим
            # В противном случае entity будет создан по email/phone/snils/ipn

            if self._is_valid_person(person_data):
                if person_additional:
                    person_data["additional_data"] = person_additional
                # Убираем пустой linking_ids чтобы не засорять данные
                if not person_data.get("linking_ids"):
                    person_data.pop("linking_ids", None)
                processed_records.append(person_data)
            else:
                # Логируем почему запись не прошла валидацию
                logger.warning(
                    f"Record SKIPPED - no valid identifying fields. "
                    f"first_name={person_data.get('first_name')}, "
                    f"last_name={person_data.get('last_name')}, "
                    f"email={person_data.get('email')}, "
                    f"phone={person_data.get('phone')}, "
                    f"snils={person_data.get('snils')}, "
                    f"ipn={person_data.get('ipn')}. "
                    f"Additional data fields: {list(person_additional.keys())[:5]}"
                )

        if processed_records:
            logger.info(f"Processed {len(processed_records)} valid records from chunk")
        else:
            logger.warning(f"No valid records found in chunk of {len(df)} rows")

        return processed_records

    def _detect_columns_by_order_and_content(self, df: pd.DataFrame) -> Dict[str, str]:
        """
        Умное определение колонок для файлов БЕЗ заголовков.
        Использует комбинацию: порядок колонок + анализ содержимого.

        ОПТИМИЗИРОВАНО v2: Замена apply() на str.contains() (10-100x быстрее).

        Стратегия:
        1. Анализируем содержимое каждой колонки
        2. Определяем типы по паттернам (email, phone, ФИО)
        3. Используем эвристики для порядка (обычно: ФИО, контакты, доп.данные)
        """
        mapping = {}
        detected_types = {}

        # Проходим по всем колонкам и определяем их тип по содержимому
        for col_idx, col in enumerate(df.columns):
            sample_data = df[col].dropna().head(20)

            if sample_data.empty:
                detected_types[col] = 'additional'
                continue

            # БЕЗОПАСНОСТЬ: astype(str) гарантирует работу с любыми типами данных
            sample_str = sample_data.astype(str).str.strip()
            sample_len = len(sample_str)

            # Проверяем паттерны в порядке приоритета
            detected_type = 'additional'

            # 1. Email (высокий приоритет) - ОПТИМИЗИРОВАНО: str.contains вместо apply
            # na=False обрабатывает NaN как False
            email_count = sample_str.str.contains(r'[\w\.-]+@[\w\.-]+\.\w+', regex=True, na=False).sum()
            if email_count >= sample_len * 0.5:  # 50%+ похожи на email
                detected_type = 'email'
                logger.info(f"Column {col} detected as EMAIL ({email_count}/{sample_len} matches)")

            # 2. СНИЛС (XXX-XXX-XXX XX) — проверяем ДО телефона, т.к. формат совпадает с phone паттерном
            elif sample_str.str.match(r'^\d{3}-\d{3}-\d{3}\s\d{2}$', na=False).sum() >= sample_len * 0.4:
                detected_type = 'snils'
                logger.info(f"Column {col} detected as SNILS")

            # 3. Phone (высокий приоритет)
            elif sample_str.str.match(r'[\+\d][\d\(\)\-\s\u2010-\u2015\u2212]{6,}', na=False).sum() >= sample_len * 0.4:
                detected_type = 'phone'
                logger.info(f"Column {col} detected as PHONE")

            # 4. ISO дата (2022-11-10T17:30:35+03:00, 1961-07-04 00:00:00.000) - КРИТИЧНО: проверять ДО имён!
            elif sample_str.str.contains(r'\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}', regex=True, na=False).sum() >= sample_len * 0.4:
                detected_type = 'timestamp'
                logger.info(f"Column {col} detected as TIMESTAMP (ISO datetime format)")

            # 4. Дата ISO без времени (YYYY-MM-DD)
            elif sample_str.str.contains(r'^\d{4}-\d{2}-\d{2}$', regex=True, na=False).sum() >= sample_len * 0.4:
                detected_type = 'birthday'
                logger.info(f"Column {col} detected as BIRTHDAY (ISO date YYYY-MM-DD)")

            # 5. Дата (разные форматы DD.MM.YYYY, DD/MM/YYYY, DD-MM-YYYY)
            elif sample_str.str.contains(r'\d{2}[./\-]\d{2}[./\-]\d{2,4}', regex=True, na=False).sum() >= sample_len * 0.5:
                detected_type = 'birthday'
                logger.info(f"Column {col} detected as BIRTHDAY (date patterns)")

            # 5. ФИО (несколько слов кириллицей/латиницей) - ОПТИМИЗИРОВАНО: str.match вместо apply
            elif sample_str.str.match(r'^[А-Яа-яA-Za-z]+\s+[А-Яа-яA-Za-z]+', na=False).sum() >= sample_len * 0.5:
                # Проверяем, не являются ли эти слова автомобилями/брендами/техникой
                # Стоп-слова: марки автомобилей, техники, товаров
                stop_words = {
                    # Марки авто (русские и латиница)
                    'ваз', 'газ', 'уаз', 'лада', 'нива', 'камаз', 'маз',
                    'ford', 'форд', 'toyota', 'тойота', 'honda', 'хонда',
                    'nissan', 'ниссан', 'mazda', 'мазда', 'kia', 'киа',
                    'hyundai', 'хендэ', 'хендай', 'volkswagen', 'фольксваген',
                    'bmw', 'бмв', 'mercedes', 'мерседес', 'audi', 'ауди',
                    'renault', 'рено', 'peugeot', 'пежо', 'citroen', 'ситроен',
                    'skoda', 'шкода', 'chevrolet', 'шевроле', 'opel', 'опель',
                    # Модели авто
                    'камри', 'camry', 'фокус', 'focus', 'солярис', 'solaris',
                    'рио', 'rio', 'логан', 'logan', 'сандero', 'sandero',
                    'веста', 'гранта', 'калина', 'приора', 'октавия', 'octavia',
                    'поло', 'polo', 'рапид', 'rapid', 'короля', 'corolla',
                    'церато', 'cerato', 'спортейдж', 'sportage'
                }

                # Проверяем наличие стоп-слов в данных
                sample_lower = sample_str.str.lower()
                has_stop_words = False
                for stop_word in stop_words:
                    if sample_lower.str.contains(stop_word, regex=False, na=False).sum() >= len(sample_str) * 0.3:
                        has_stop_words = True
                        logger.info(f"Column {col} contains automotive keywords ('{stop_word}'), marking as additional")
                        break

                if not has_stop_words:
                    detected_type = 'full_name'
                    logger.info(f"Column {col} detected as FULL_NAME (multi-word patterns)")
                else:
                    detected_type = 'additional'

            # 4. Одно слово (может быть имя или фамилия) - ОПТИМИЗИРОВАНО: str.match вместо apply
            elif sample_str.str.match(r'^[А-Яа-яA-Za-z]+$', na=False).sum() >= sample_len * 0.6:
                # Смотрим на позицию: первые колонки обычно имя/фамилия
                if col_idx == 0:
                    detected_type = 'last_name'  # Первая колонка обычно фамилия
                elif col_idx == 1:
                    detected_type = 'first_name'  # Вторая - имя
                elif col_idx == 2:
                    detected_type = 'middle_name'  # Третья - отчество
                else:
                    detected_type = 'additional'
                logger.info(f"Column {col} (position {col_idx}) detected as {detected_type}")

            # 7. Пол (м/ж/male/female)
            elif sample_str.str.lower().isin(['м', 'ж', 'male', 'female', 'муж', 'жен', 'm', 'f']).sum() >= sample_len * 0.5:
                detected_type = 'gender'
                logger.info(f"Column {col} detected as GENDER")

            # 7. Возраст (числа 1-120)
            elif pd.to_numeric(sample_str, errors='coerce').between(1, 120).sum() >= sample_len * 0.5:
                detected_type = 'age'
                logger.info(f"Column {col} detected as AGE")

            # 8. ИНН (10-12 цифр) - ОПТИМИЗИРОВАНО: str.match вместо apply
            elif sample_str.str.match(r'^\d{10,12}$', na=False).sum() >= sample_len * 0.4:
                detected_type = 'ipn'
                logger.info(f"Column {col} detected as IPN")

            detected_types[col] = detected_type

        # Постобработка: если нашли email/phone но нет имен - ищем имена в оставшихся колонках
        has_contact = any(t in ['email', 'phone'] for t in detected_types.values())
        has_name = any(t in ['first_name', 'last_name', 'full_name'] for t in detected_types.values())

        if has_contact and not has_name:
            # Ищем текстовые колонки, которые могут быть именами
            for col in df.columns:
                if detected_types[col] == 'additional':
                    sample_data = df[col].dropna().head(20)
                    if not sample_data.empty:
                        sample_str = sample_data.astype(str).str.strip()
                        # Текст без спецсимволов
                        if sample_str.str.match(r'^[А-Яа-яA-Za-z\s\-]+$', na=False).sum() >= len(sample_str) * 0.6:
                            detected_types[col] = 'full_name'
                            logger.info(f"Column {col} reassigned as FULL_NAME (found contact, looking for names)")
                            break

        # Конвертируем в маппинг
        for col, col_type in detected_types.items():
            mapping[str(col)] = col_type

        detected_count = sum(1 for v in mapping.values() if v != 'additional')
        logger.info(f"Smart detection result: {detected_count} columns identified, {len(mapping) - detected_count} as additional")

        return mapping

    def _parse_full_name(self, full_name: str) -> Dict[str, Optional[str]]:
        """
        Улучшенный парсинг ФИО с поддержкой разных форматов:
        - "Фамилия Имя Отчество" (русский формат)
        - "Имя Фамилия" (западный формат)
        - "Фамилия Имя" (без отчества)
        """
        if not full_name or pd.isna(full_name):
            return {'last_name': None, 'first_name': None, 'middle_name': None}

        # ЗАЩИТА: Не парсить даты как имена
        str_value = str(full_name).strip()
        # ISO дата: 2022-11-10T17:30:35+03:00
        if self.ISO_DATE_PATTERN.search(str_value):
            logger.debug(f"Skipping ISO date as name: {str_value[:30]}")
            return {'last_name': None, 'first_name': None, 'middle_name': None}
        # Обычная дата: 10.11.2022
        if self.DATE_PATTERN.search(str_value) and not re.search(r'[А-Яа-яA-Za-z]{2,}', str_value):
            logger.debug(f"Skipping date as name: {str_value[:30]}")
            return {'last_name': None, 'first_name': None, 'middle_name': None}

        # Очищаем от знаков препинания и лишних пробелов
        cleaned = re.sub(r'[,.;]', ' ', str(full_name)).strip()
        # Убираем множественные пробелы
        cleaned = re.sub(r'\s+', ' ', cleaned)
        parts = cleaned.split(' ')

        # Фильтруем пустые части
        parts = [p.strip() for p in parts if p.strip()]

        if len(parts) == 0:
            return {'last_name': None, 'first_name': None, 'middle_name': None}

        # 3+ слова: предполагаем русский формат "Фамилия Имя Отчество"
        if len(parts) >= 3:
            # Если первое слово очень длинное и похоже на составную фамилию - склеиваем
            if len(parts) > 3 and '-' in parts[0]:
                return {
                    'last_name': parts[0],
                    'first_name': parts[1],
                    'middle_name': ' '.join(parts[2:])
                }
            # Стандартный случай: Фамилия Имя Отчество [+ остальное]
            return {
                'last_name': parts[0],
                'first_name': parts[1],
                'middle_name': ' '.join(parts[2:])
            }

        # 2 слова: может быть "Фамилия Имя" или "Имя Фамилия"
        if len(parts) == 2:
            # Эвристика: если первое слово заканчивается на типичные окончания имен (а, я, й)
            # и не похоже на фамилию, то это может быть "Имя Фамилия"
            first_word = parts[0].lower()
            second_word = parts[1].lower()

            # Типичные окончания русских имен
            name_endings = ['а', 'я', 'й', 'ь', 'ия', 'ья']
            # Типичные окончания фамилий
            surname_endings = ['ов', 'ев', 'ин', 'ын', 'ский', 'цкий', 'ской', 'цкой', 'ова', 'ева', 'ина']

            # Проверяем окончания
            is_first_like_name = any(first_word.endswith(end) for end in name_endings)
            is_second_like_surname = any(second_word.endswith(end) for end in surname_endings)

            # Если первое похоже на имя, а второе на фамилию - меняем местами
            if is_first_like_name and is_second_like_surname:
                return {
                    'last_name': parts[1],
                    'first_name': parts[0],
                    'middle_name': None
                }

            # По умолчанию: русский формат "Фамилия Имя"
            return {
                'last_name': parts[0],
                'first_name': parts[1],
                'middle_name': None
            }

        # 1 слово: записываем как фамилию
        if len(parts) == 1:
            return {
                'last_name': parts[0],
                'first_name': None,
                'middle_name': None
            }

        return {'last_name': None, 'first_name': None, 'middle_name': None}

    def _is_valid_person(self, person_data: Dict[str, Optional[Any]]) -> bool:
        """
        Проверяет, является ли запись валидной.
        Достаточно ЛЮБОГО непустого поля из списка идентифицирующих полей.
        """
        # Ключевые поля для идентификации человека - расширенный список
        key_fields = ["first_name", "last_name", "email", "phone", "snils", "ipn", "driver_license"]

        # Проверяем наличие хотя бы одного ключевого поля
        has_key_field = any(person_data.get(k) is not None and str(person_data.get(k)).strip() for k in key_fields)

        # Также считаем валидной запись, если есть хотя бы 2 любых поля (не только ключевых)
        all_fields = ["first_name", "last_name", "middle_name", "email", "phone",
                      "age", "gender", "snils", "ipn", "driver_license", "birthday", "address", "city"]
        filled_fields = sum(1 for k in all_fields if person_data.get(k) is not None and str(person_data.get(k)).strip())

        # Записи с linking_ids также валидны (для связывания в датасетах)
        has_linking_ids = bool(person_data.get("linking_ids"))

        return has_key_field or filled_fields >= 2 or has_linking_ids
