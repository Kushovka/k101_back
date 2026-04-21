import re
import os
import csv
import io
from pathlib import Path
from typing import AsyncGenerator, Dict, Any, Optional, List
import logging
import pandas as pd
from ....utils.validators import DataValidator
from ...core.base_parser import BaseParser
from ..llm_text_extractor import create_llm_text_extractor
from ..csv_parse.column_detector import ColumnDetector

logger = logging.getLogger(__name__)


class TXTParser:
    """
    Продвинутый TXT парсер с извлечением персональных данных.

    Поддерживает:
    - Автоматическое извлечение email, phone, имен, SNILS, IPN
    - Различные форматы разделителей (пробел, табуляция, запятая, точка с запятой)
    - Критичный поиск идентификаторов во всех частях строки
    - Валидацию и нормализацию данных
    """

    def __init__(self):
        self.validator = DataValidator()
        self.column_detector = ColumnDetector()

        # LLM extractor для template learning
        self.llm_extractor = create_llm_text_extractor()

        # Настройки из окружения
        self.max_llm_lines = int(os.getenv("TXT_LLM_MAX_LINES", "10000"))
        self.use_template_learning = os.getenv("TXT_USE_LLM_TEMPLATE_LEARNING", "true").lower() == "true"
        self.max_memory_mb = int(os.getenv("TXT_MAX_MEMORY_MB", "100"))

        # Паттерны для извлечения данных (fallback)
        self.email_pattern = re.compile(r'\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b')
        self.phone_pattern = re.compile(r'[\+\d][\d\(\)\-\s\u2010-\u2015\u2212]{6,}')
        # SNILS: строго 3-3-3-2 цифры с разделителями (дефис или пробел), но НЕ начинается с +
        self.snils_pattern = re.compile(r'(?<!\+)\b\d{3}[\-\s]\d{3}[\-\s]\d{3}[\-\s]\d{2}\b')
        self.ipn_pattern = re.compile(r'\b\d{10,12}\b')

        # Паттерны для имен (кириллица и латиница, регистронезависимые)
        self.full_name_pattern = re.compile(
            r'\b([А-ЯЁA-Zа-яёa-z][а-яёa-z]+(?:[\-\s][А-ЯЁA-Zа-яёa-z][а-яёa-z]+){1,2})\b',
            re.IGNORECASE,
        )
        self.single_name_pattern = re.compile(
            r'\b[А-ЯЁA-Zа-яёa-z][а-яёa-z]{2,}\b', re.IGNORECASE
        )

        # Паттерны для дат
        self.date_patterns = [
            re.compile(r'\b(\d{4})-(\d{2})-(\d{2})\b'),  # YYYY-MM-DD
            re.compile(r'\b(\d{2})\.(\d{2})\.(\d{4})\b'),  # DD.MM.YYYY
            re.compile(r'\b(\d{2})/(\d{2})/(\d{4})\b'),  # DD/MM/YYYY
        ]

        # VIN и гос. номера (СНГ форматы)
        self.vin_pattern = re.compile(r'\b[A-HJ-NPR-Z0-9]{17}\b')
        self.plate_pattern = re.compile(
            r'(?:'
            r'[А-ЯA-Z]\d{3}[А-ЯA-Z]{2}\d{2,3}'   # RU/KG/TJ/TM: А000АА77
            r'|[А-ЯA-Z]{2}\d{4}[А-ЯA-Z]{2}'        # UA: АА0000АА
            r'|\d{3}[A-Z]{2,3}\d{2}'                # KZ: 777ABC02
            r'|\d{4}[А-ЯA-Z]{2}\d'                  # BY: 1234АА7
            r'|\d{2}[А-ЯA-Z]{2}\d{3}'               # AM: 00АА000
            r'|[А-ЯA-Z]{2}\d{3}[А-ЯA-Z]{2}'         # MD: АА000АА
            r'|\d{2}[A-Z]{2}\d{3}'                  # AZ: 10AA000
            r'|\d{2}[A-Z]\d{3}[A-Z]{2}'             # UZ: 01A123AA
            r')'
        )

        # Возможные разделители
        self.separators = ['\t', ';', ',', '|', ' ']

    def _detect_encoding(self, file_path: Path) -> Optional[str]:
        """Определяет кодировку файла, пробуя несколько вариантов."""
        for encoding in ['utf-8', 'windows-1251', 'cp1252', 'latin-1']:
            try:
                with open(file_path, 'r', encoding=encoding) as f:
                    f.read(4096)  # пробное чтение
                logger.info(f"Detected encoding: {encoding}")
                return encoding
            except Exception as e:
                logger.debug(f"Failed to read with {encoding}: {e}")
                continue
        return None

    async def parse_file(self, file_path: Path) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Парсит TXT файл и извлекает структурированные данные.

        Стратегия выбирается автоматически в зависимости от размера файла:
        - Файлы <= TXT_MAX_MEMORY_MB: загружаются целиком в RAM
        - Файлы > TXT_MAX_MEMORY_MB: потоковое 2-проходное чтение
        - Маленькие файлы (<10K строк) — LLM Template Learning
        - Большие файлы (>10K строк) — только regex
        """
        logger.info(f"Starting TXT parsing: {file_path}")

        try:
            encoding = self._detect_encoding(file_path)
            if encoding is None:
                logger.error(f"Failed to read file {file_path} with any encoding")
                return

            file_size_mb = os.path.getsize(file_path) / 1024 / 1024
            logger.info(f"File size: {file_size_mb:.1f} MB (threshold: {self.max_memory_mb} MB)")

            # ========== БОЛЬШИЕ ФАЙЛЫ — STREAMING ==========
            if file_size_mb > self.max_memory_mb:
                logger.info(f"Large file ({file_size_mb:.1f} MB) - using streaming mode")

                # Pass 1: читаем первые 50 строк для детекции пролога + разделителя, считаем строки
                sample_lines = []
                total_lines = 0
                with open(file_path, 'r', encoding=encoding, errors='replace') as f:
                    for line in f:
                        total_lines += 1
                        if len(sample_lines) < 50:
                            sample_lines.append(line.replace('\x1a', ' ').rstrip('\n'))

                logger.info(f"Streaming: {total_lines} lines total")

                # Детектируем пролог и используем чистые строки для определения разделителя
                preamble_rows = BaseParser._preamble_from_lines(sample_lines)
                if preamble_rows > 0:
                    logger.info(f"[PREAMBLE] Streaming: skipping {preamble_rows} preamble rows")
                clean_sample = sample_lines[preamble_rows:preamble_rows + 10] or sample_lines[:10]
                separator = self._detect_separator(clean_sample)

                # Pass 2: потоковый парсинг строк
                if separator:
                    logger.info(f"Streaming tabular with separator '{separator}'")
                    # Инферируем column_mapping из sample-строк (только если нет заголовка)
                    stream_mapping: Optional[Dict[int, str]] = None
                    data_sample = [l for l in sample_lines[preamble_rows:] if l.strip()]
                    if data_sample and self._detect_header(data_sample[0], separator) is None:
                        stream_mapping = self._infer_column_schema(data_sample[:30], separator)
                        if stream_mapping:
                            logger.info(f"[TXT stream] Inferred headerless mapping: {stream_mapping}")
                    async for record in self._stream_parse_tabular(
                        file_path, encoding, separator,
                        skip_rows=preamble_rows, column_mapping=stream_mapping,
                    ):
                        yield record
                else:
                    logger.info("Streaming free-text mode")
                    async for record in self._stream_parse_free_text(file_path, encoding, skip_rows=preamble_rows):
                        yield record

                return

            # ========== ОБЫЧНЫЕ ФАЙЛЫ — в RAM ==========
            with open(file_path, 'r', encoding=encoding, errors='replace') as f:
                content = f.read()

            # Убираем SUB-символы (\x1a) — маркеры multivalue в базах типа Меридиан
            if '\x1a' in content:
                content = content.replace('\x1a', ' ')

            lines = content.strip().split('\n')
            if not lines:
                logger.warning(f"File {file_path} is empty")
                return

            # Детектируем и пропускаем пролог
            preamble_rows = BaseParser._preamble_from_lines(lines[:50])
            if preamble_rows > 0:
                logger.info(f"[PREAMBLE] In-memory: skipping {preamble_rows} preamble rows")
                lines = lines[preamble_rows:]

            total_lines = len(lines)
            logger.info(f"File: {total_lines} lines, {file_size_mb:.1f} MB")

            # ========== СТРАТЕГИЯ ПАРСИНГА ==========

            # Для средних файлов - используем LLM Template Learning
            if (self.use_template_learning and
                self.llm_extractor.enabled and
                total_lines <= self.max_llm_lines):

                logger.info(f"Medium file ({total_lines} lines) - using LLM Template Learning")

                # Учим шаблон на первых 50 строках
                sample_size = min(self.llm_extractor.sample_size, total_lines)
                sample_lines = lines[:sample_size]

                template = self.llm_extractor.learn_template(sample_lines)

                if template:
                    logger.info(f"LLM template learned successfully")
                    # Применяем шаблон ко всем строкам
                    async for record in self._parse_with_template(lines, template):
                        yield record
                else:
                    logger.warning("LLM template learning failed, fallback to regex")
                    # Fallback на старый подход
                    async for record in self._parse_with_regex(lines):
                        yield record

            # Для больших файлов или если LLM выключен - только regex
            else:
                if total_lines > self.max_llm_lines:
                    logger.info(f"Large file ({total_lines} lines) - using regex only (performance)")
                else:
                    logger.info(f"Small file - using regex (LLM disabled or not needed)")

                async for record in self._parse_with_regex(lines):
                    yield record

        except Exception as e:
            logger.error(f"Error parsing TXT file {file_path}: {e}", exc_info=True)

    async def _parse_with_template(self, lines: List[str], template: Dict[str, Any]) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Применяет LLM шаблон ко всем строкам файла (быстро, без LLM вызовов)

        Args:
            lines: Все строки файла
            template: Шаблон извлечения от LLM
        """
        logger.info(f"Parsing {len(lines)} lines with LLM template")

        processed_count = 0
        valid_count = 0

        for line_num, line in enumerate(lines, 1):
            line = line.strip()
            if not line:
                continue

            # Пропускаем SQL запросы
            if re.match(r'(?i)^\s*(SELECT|INSERT|UPDATE|DELETE|CREATE)\b', line):
                continue

            # Применяем шаблон к строке
            extracted = self.llm_extractor.apply_template_to_line(line, template)

            if extracted:
                # Валидируем извлеченные данные
                person_data = self._validate_and_normalize(extracted)

                if self._is_valid_person(person_data):
                    valid_count += 1
                    yield person_data

            processed_count += 1

            # Логируем прогресс каждые 1000 строк
            if processed_count % 1000 == 0:
                logger.info(f"Processed {processed_count}/{len(lines)} lines, valid: {valid_count}")

        logger.info(f"✅ Template parsing complete: {valid_count} valid records from {processed_count} lines")

    async def _parse_with_regex(self, lines: List[str]) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Парсит используя старый regex-подход (fallback)

        Args:
            lines: Все строки файла
        """
        logger.info(f"Parsing {len(lines)} lines with regex (fallback mode)")

        # Определяем формат файла: табличный или свободный текст
        separator = self._detect_separator(lines[:10])

        if separator:
            # Табличный формат
            logger.info(f"Detected tabular format with separator: '{separator}'")
            async for record in self._parse_tabular(lines, separator):
                yield record
        else:
            # Свободный текст
            logger.info("Detected free-text format, using pattern extraction")
            async for record in self._parse_free_text(lines):
                yield record

    def _validate_and_normalize(self, extracted: Dict[str, Any]) -> Dict[str, Any]:
        """
        Валидирует и нормализует извлеченные данные

        Args:
            extracted: Данные извлеченные по шаблону

        Returns:
            Валидированные и нормализованные данные
        """
        person_data = {
            "first_name": None,
            "last_name": None,
            "middle_name": None,
            "age": None,
            "email": None,
            "gender": None,
            "phone": None,
            "snils": None,
            "ipn": None,
            "birthday": None,
            "address": None,
            "city": None,
            "license_plate": None,
            "vin": None,
        }
        additional_data = {}

        for field_name, value in extracted.items():
            if not value or not str(value).strip():
                continue

            # Валидируем через validators
            if field_name == "email":
                validated = self.validator.validate_email(value)
                if validated:
                    person_data["email"] = validated
            elif field_name == "phone":
                validated = self.validator.validate_phone(value)
                if validated:
                    person_data["phone"] = validated
            elif field_name == "snils":
                validated = self.validator.validate_snils(value)
                if validated:
                    person_data["snils"] = validated
            elif field_name in ["inn", "ipn"]:
                validated = self.validator.validate_ipn(value)
                if validated:
                    person_data["ipn"] = validated
            elif field_name in ["vin", "вин"]:
                validated = self.validator.validate_vin(value)
                if validated:
                    person_data["vin"] = validated
            elif field_name in ["license_plate", "гос_номер", "госномер", "grz"]:
                validated = self.validator.validate_license_plate(value)
                if validated:
                    person_data["license_plate"] = validated
            elif field_name == "birthday":
                validated = self.validator.validate_birthday(value)
                if validated:
                    person_data["birthday"] = validated
            elif field_name == "age":
                validated = self.validator.validate_age(value)
                if validated:
                    person_data["age"] = validated
            elif field_name == "gender":
                validated = self.validator.validate_gender(value)
                if validated:
                    person_data["gender"] = validated
            elif field_name in person_data:
                # Прямое сохранение для других полей
                person_data[field_name] = str(value).strip()
            else:
                # Неизвестное поле - в additional_data
                additional_data[field_name] = str(value).strip()

        if additional_data:
            person_data["additional_data"] = additional_data

        return person_data

    def _build_column_mapping(self, headers: List[str]) -> Dict[int, str]:
        """
        Строит маппинг индекс → тип колонки на основе заголовков.
        Используется для файлов с заголовком (аналогично CSVParser).
        """
        mapping = {}
        empty_series = pd.Series([], dtype=str)
        for idx, header in enumerate(headers):
            col_type = self.column_detector.detect_column_type(header, empty_series)
            mapping[idx] = col_type
            logger.debug(f"[TXT] Header '{header}' -> '{col_type}'")
        return mapping

    def _infer_column_schema(self, sample_lines: List[str], separator: str) -> Dict[int, str]:
        """
        Инферирует типы колонок по первым N строкам данных (без заголовка).

        Возвращает Dict[int, str] — тот же формат, что и column_mapping из _build_column_mapping,
        чтобы можно было передать напрямую в _extract_data_from_parts.

        Типы: 'phone', 'email', 'birthday', 'snils', 'ipn',
              'full_name', 'city', 'address', 'additional'.

        Ключевое отличие full_name от city: наличие многословных значений (пробел внутри).
        """
        col_values: Dict[int, List[str]] = {}

        for line in sample_lines[:30]:
            line = line.strip()
            if not line:
                continue
            parts = self._split_line(line, separator)
            for i, part in enumerate(parts):
                v = part.strip()
                if v:
                    col_values.setdefault(i, []).append(v)

        if not col_values:
            return {}

        mapping: Dict[int, str] = {}

        for col_idx, values in col_values.items():
            total = len(values)
            if total == 0:
                continue

            phone_hits = sum(1 for v in values if self.validator.validate_phone(v))
            email_hits = sum(1 for v in values if self.email_pattern.search(v))
            date_hits = sum(
                1 for v in values if any(p.search(v) for p in self.date_patterns)
            )
            snils_hits = sum(1 for v in values if self.snils_pattern.search(v))
            ipn_hits = sum(1 for v in values if v.isdigit() and len(v) in (10, 12))
            name_hits = sum(1 for v in values if self.single_name_pattern.match(v))
            multiword_hits = sum(1 for v in values if ' ' in v.strip())
            address_hits = sum(
                1 for v in values if ',' in v and re.search(r'\d', v)
            )

            if phone_hits >= total * 0.5:
                mapping[col_idx] = 'phone'
            elif email_hits >= total * 0.25:
                mapping[col_idx] = 'email'
            elif date_hits >= total * 0.5:
                mapping[col_idx] = 'birthday'
            elif snils_hits >= total * 0.5:
                mapping[col_idx] = 'snils'
            elif ipn_hits >= total * 0.5:
                mapping[col_idx] = 'ipn'
            elif address_hits >= total * 0.3:
                mapping[col_idx] = 'address'
            elif name_hits >= total * 0.4:
                # Многословные значения → полное ФИО; однословные → город
                mapping[col_idx] = 'full_name' if multiword_hits >= total * 0.25 else 'city'
            else:
                mapping[col_idx] = 'additional'

        logger.debug(f"[schema] Inferred column schema: {mapping}")
        return mapping

    def _detect_separator(self, sample_lines: list) -> str:
        """
        Определяет разделитель в табличных данных.
        Возвращает None, если это свободный текст.
        """
        separator_counts = {sep: 0 for sep in self.separators}

        for line in sample_lines:
            line = line.strip()
            if not line:
                continue

            for sep in self.separators:
                if sep == ' ':
                    # Для пробела: ищем паттерн "value" "value" (пробел между кавычками).
                    # Это отличает space-separated quoted CSV от обычного текста,
                    # в котором тоже много пробелов.
                    count = line.count('" "')
                    if count >= 1:
                        separator_counts[sep] += 1
                    continue

                count = line.count(sep)
                if count >= 1:  # Хотя бы 1 разделитель
                    separator_counts[sep] += 1

        # Проверяем, есть ли стабильный разделитель (встречается в 80%+ строк)
        total_lines = len([l for l in sample_lines if l.strip()])
        for sep, count in separator_counts.items():
            if count >= total_lines * 0.8:
                return sep

        return None

    def _split_line(self, line: str, separator: str) -> list:
        """
        Разбивает строку с учётом quoted values (через csv.reader).
        Корректно обрабатывает пробелы внутри кавычек: "2014-09-28 172311".
        """
        try:
            reader = csv.reader(io.StringIO(line), delimiter=separator, quotechar='"', skipinitialspace=True)
            return [part.strip() for part in next(reader)]
        except Exception:
            # Fallback: простое разбиение со снятием кавычек
            return [p.strip().strip('"') for p in line.split(separator)]

    async def _parse_tabular(self, lines: list, separator: str) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Парсит табличный формат (аналогично CSV).
        """
        logger.info(f"Parsing as tabular format with separator '{separator}'")

        # Определяем заголовки из первой непустой строки
        headers = None
        column_mapping = None
        start_idx = 0
        for i, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue
            detected = self._detect_header(stripped, separator)
            if detected:
                headers = detected
                start_idx = i + 1
                column_mapping = self._build_column_mapping(headers)
                logger.info(f"[TXT] Header detected: {headers[:5]}{'...' if len(headers) > 5 else ''}")
                logger.info(f"[TXT] Column mapping: {column_mapping}")
            break

        # Для файлов без заголовков — инферируем типы колонок по содержимому.
        # Использует тот же column_mapping механизм, что и header-guided путь.
        if column_mapping is None:
            sample_data = [l for l in lines[start_idx:start_idx + 30] if l.strip()]
            if sample_data:
                column_mapping = self._infer_column_schema(sample_data, separator)
                if column_mapping:
                    logger.info(f"[TXT] Inferred headerless column mapping: {column_mapping}")

        for line_num, line in enumerate(lines[start_idx:], start_idx + 1):
            line = line.strip()
            if not line:
                continue

            # Разбиваем строку по разделителю (с учётом quoted values)
            parts = self._split_line(line, separator)

            # Извлекаем данные из частей строки
            person_data = self._extract_data_from_parts(parts, headers=headers, column_mapping=column_mapping)

            if self._is_valid_person(person_data):
                yield person_data
            else:
                logger.debug(f"Line {line_num} skipped - no valid identifying fields")

    async def _parse_free_text(self, lines: list) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Парсит свободный текст, извлекая данные по паттернам из каждой строки.
        Строки-продолжения (без идентификаторов) объединяются с предыдущей записью.
        """
        logger.info("Parsing as free-text format (with continuation-line merging)")

        merged_lines = self._merge_continuation_lines(lines)
        logger.info(f"Merged {len(lines)} raw lines into {len(merged_lines)} logical records")

        for line_num, line in enumerate(merged_lines, 1):
            # Извлекаем данные из строки
            person_data = self._extract_data_from_text(line)

            if self._is_valid_person(person_data):
                yield person_data
            else:
                logger.debug(f"Record {line_num} skipped - no valid identifying fields")

    def _detect_header(self, first_line: str, separator: str) -> Optional[List[str]]:
        """
        Определяет, является ли первая строка заголовком.
        Возвращает список имён колонок если это заголовок, иначе None.
        """
        parts = self._split_line(first_line, separator)
        if not parts or len(parts) < 2:
            return None

        # Быстрая проверка: если любое поле является валидным телефоном или email — строка данных.
        # Использует строгую валидацию вместо regex, чтобы избежать ложных срабатываний
        # на датах формата 1995-07-31 (regex phone_pattern тоже их матчит).
        for p in parts:
            ps = p.strip()
            if not ps:
                continue
            if self.validator.validate_phone(ps) or self.validator.validate_email(ps):
                return None

        # Подсчёт уникальных полей с данными через set — одно поле не считается дважды
        # (ранее phone и numeric могли суммироваться для одного поля)
        data_field_indices: set = set()
        for i, p in enumerate(parts):
            ps = p.strip()
            if not ps:
                continue
            if self.email_pattern.search(ps):
                data_field_indices.add(i)
            elif self.phone_pattern.match(ps):
                data_field_indices.add(i)
            elif ps.lstrip('-').replace('.', '', 1).isdigit():
                data_field_indices.add(i)

        # Используем непустые поля как знаменатель — пустые колонки в заголовке норма
        non_empty = sum(1 for p in parts if p.strip())
        if non_empty == 0:
            return None

        # Если 40%+ непустых полей выглядят как данные (числа/email/phone) — строка данных
        identifier_count = len(data_field_indices)
        if identifier_count > non_empty * 0.4:
            return None

        # Если 60%+ непустых полей — чистый текст (не числа) — это заголовок
        text_count = sum(
            1 for p in parts
            if p.strip() and not p.strip().replace('.', '').replace(',', '').isdigit()
        )
        if text_count >= non_empty * 0.6:
            return [p.strip() for p in parts]

        return None

    def _extract_data_from_parts(
        self,
        parts: list,
        headers: Optional[List[str]] = None,
        column_mapping: Optional[Dict[int, str]] = None,
    ) -> Dict[str, Any]:
        """
        Извлекает структурированные данные из массива частей строки.

        Если передан column_mapping (построенный из заголовков через ColumnDetector),
        использует его для определения типа каждого поля — аналогично CSVParser.
        Иначе — определяет тип по содержимому (старое поведение).

        Args:
            parts: Значения строки
            headers: Имена колонок (если есть заголовок файла)
            column_mapping: Маппинг индекс → тип (опционально)
        """
        person_data = {}
        additional_data = {}
        name_parts = []
        doc_serial = None
        doc_number = None

        for idx, part in enumerate(parts):
            if not part or not part.strip():
                continue

            col_name = headers[idx] if headers and idx < len(headers) else f'field_{idx}'

            # ===== РЕЖИМ 1: Column mapping из заголовков (приоритетный) =====
            if column_mapping is not None:
                col_type = column_mapping.get(idx, 'additional')

                if col_type == 'email':
                    email = self.validator.validate_email(part)
                    if email:
                        person_data['email'] = email
                    else:
                        additional_data[col_name] = part
                elif col_type == 'phone':
                    phone = self.validator.validate_phone(part)
                    if phone:
                        person_data['phone'] = phone
                    else:
                        additional_data[col_name] = part
                elif col_type == 'snils':
                    snils = self.validator.validate_snils(part)
                    if snils:
                        person_data['snils'] = snils
                    else:
                        additional_data[col_name] = part
                elif col_type == 'ipn':
                    ipn = self.validator.validate_ipn(part)
                    if ipn:
                        person_data['ipn'] = ipn
                    else:
                        additional_data[col_name] = part
                elif col_type == 'birthday':
                    birthday = self.validator.validate_birthday(part)
                    if birthday:
                        person_data['birthday'] = birthday
                    else:
                        additional_data[col_name] = part
                elif col_type == 'age':
                    age = self.validator.validate_age(part)
                    if age:
                        person_data['age'] = age
                    else:
                        additional_data[col_name] = part
                elif col_type == 'gender':
                    gender = self.validator.validate_gender(part)
                    if gender:
                        person_data['gender'] = gender
                    else:
                        additional_data[col_name] = part
                elif col_type == 'address':
                    person_data['address'] = part
                elif col_type == 'city':
                    person_data['city'] = part
                elif col_type == 'full_name':
                    full_name_match = self.full_name_pattern.search(part)
                    if full_name_match:
                        name_components = full_name_match.group(0).split()
                        if len(name_components) >= 3:
                            person_data.setdefault('last_name', name_components[0].capitalize())
                            person_data.setdefault('first_name', name_components[1].capitalize())
                            person_data.setdefault('middle_name', name_components[2].capitalize())
                        elif len(name_components) == 2:
                            person_data.setdefault('last_name', name_components[0].capitalize())
                            person_data.setdefault('first_name', name_components[1].capitalize())
                    else:
                        person_data.setdefault('last_name', part.capitalize())
                elif col_type == 'last_name':
                    person_data.setdefault('last_name', part)
                elif col_type == 'first_name':
                    person_data.setdefault('first_name', part)
                elif col_type == 'middle_name':
                    person_data.setdefault('middle_name', part)
                elif col_type == 'company_name':
                    person_data['company_name'] = part
                elif col_type == 'registration_date':
                    additional_data[col_name] = part  # не birthday!
                elif col_type in ('ogrn', 'kpp', 'okved', 'legal_address',
                                  'actual_address', 'director', 'website'):
                    additional_data[col_name] = part
                elif col_type == 'document_serial':
                    doc_serial = re.sub(r'\D', '', part)
                elif col_type == 'document_number':
                    doc_number = re.sub(r'\D', '', part)
                elif col_type == 'passport':
                    passport = self.validator.validate_passport(part)
                    if passport:
                        person_data['passport'] = passport
                    else:
                        additional_data[col_name] = part
                elif col_type == 'id':
                    person_data.setdefault('linking_id', part)
                    # Сохраняем ВСЕ id колонки в linking_ids как "column_name:value"
                    if 'linking_ids' not in person_data:
                        person_data['linking_ids'] = []
                    person_data['linking_ids'].append(f"{col_name}:{part}")
                    additional_data[col_name] = part
                else:
                    # additional, timestamp, неизвестный
                    if part.strip() and part.strip() not in ('0', ''):
                        additional_data[col_name] = part
                continue

            # ===== РЕЖИМ 2: Определение по содержимому (без mapping) =====

            # Email
            if self.email_pattern.search(part):
                email = self.validator.validate_email(part)
                if email:
                    person_data['email'] = email
                    continue

            # SNILS (ВЫСОКИЙ ПРИОРИТЕТ - перед телефоном!)
            if self.snils_pattern.search(part):
                snils = self.validator.validate_snils(part)
                if snils:
                    person_data['snils'] = snils
                    continue

            # Голые 11-значные SNILS (без разделителей) — контрольное число
            if part.isdigit() and len(part) == 11:
                snils = self.validator.validate_snils(part, require_checksum=True)
                if snils:
                    person_data['snils'] = snils
                    continue

            # IPN (ПРИОРИТЕТ - перед телефоном!)
            if self.ipn_pattern.fullmatch(part):
                if part.isdigit() and len(part) in [10, 12]:
                    ipn = self.validator.validate_ipn(part)
                    if ipn:
                        person_data['ipn'] = ipn
                        continue

            # Проверяем на VIN (до телефона: 17 символов без +/-)
            if 'vin' not in person_data and len(part) == 17:
                vin = self.validator.validate_vin(part)
                if vin:
                    person_data['vin'] = vin
                    continue

            # Проверяем на гос. номер автомобиля
            if 'license_plate' not in person_data:
                plate_val = part.replace(' ', '').replace('-', '')
                if self.plate_pattern.fullmatch(plate_val):
                    plate = self.validator.validate_license_plate(part)
                    if plate:
                        person_data['license_plate'] = plate
                        continue

            # Телефон (ПОСЛЕ IPN!)
            if self.phone_pattern.match(part):
                phone = self.validator.validate_phone(part)
                if phone:
                    person_data['phone'] = phone
                    continue

            # Дата
            is_date = False
            for date_pattern in self.date_patterns:
                if date_pattern.search(part):
                    birthday = self.validator.validate_birthday(part)
                    if birthday:
                        person_data['birthday'] = birthday
                        is_date = True
                        break
            if is_date:
                continue

            # Имя (одно или несколько слов кириллицей/латиницей)
            if self.single_name_pattern.match(part):
                name_parts.append(part)
                if headers and idx < len(headers):
                    additional_data[headers[idx]] = part
            else:
                additional_data[col_name] = part

        # Объединяем серию и номер документа (режим 1)
        if 'passport' not in person_data and doc_serial and doc_number:
            combined = f"{doc_serial} {doc_number}"
            passport = self.validator.validate_passport(combined)
            if passport:
                person_data['passport'] = passport

        # Обрабатываем имена из режима 2 (с нормализацией регистра)
        if name_parts:
            if len(name_parts) >= 3:
                person_data.setdefault('last_name', name_parts[0].capitalize())
                person_data.setdefault('first_name', name_parts[1].capitalize())
                person_data.setdefault('middle_name', name_parts[2].capitalize())
            elif len(name_parts) == 2:
                person_data.setdefault('last_name', name_parts[0].capitalize())
                person_data.setdefault('first_name', name_parts[1].capitalize())
            elif len(name_parts) == 1:
                full_name_match = self.full_name_pattern.search(name_parts[0])
                if full_name_match:
                    name_components = full_name_match.group(0).split()
                    if len(name_components) >= 3:
                        person_data.setdefault('last_name', name_components[0].capitalize())
                        person_data.setdefault('first_name', name_components[1].capitalize())
                        person_data.setdefault('middle_name', name_components[2].capitalize())
                    elif len(name_components) == 2:
                        person_data.setdefault('last_name', name_components[0].capitalize())
                        person_data.setdefault('first_name', name_components[1].capitalize())
                else:
                    person_data.setdefault('last_name', name_parts[0].capitalize())

        if additional_data:
            person_data['additional_data'] = additional_data

        return person_data

    def _extract_data_from_text(self, text: str) -> Dict[str, Any]:
        """
        Извлекает структурированные данные из свободного текста.
        Использует регулярные выражения для поиска паттернов.
        """
        person_data = {}
        additional_parts = []

        remaining_text = text

        # 1. Извлекаем email
        email_match = self.email_pattern.search(remaining_text)
        if email_match:
            email = self.validator.validate_email(email_match.group(0))
            if email:
                person_data['email'] = email
                remaining_text = remaining_text.replace(email_match.group(0), '')

        # 2. Извлекаем SNILS (ПРИОРИТЕТ - перед телефоном!)
        snils_match = self.snils_pattern.search(remaining_text)
        if snils_match:
            snils = self.validator.validate_snils(snils_match.group(0))
            if snils:
                person_data['snils'] = snils
                remaining_text = remaining_text.replace(snils_match.group(0), '')

        # 2b. Голые 11-значные SNILS (без разделителей) — с проверкой контрольного числа
        if 'snils' not in person_data:
            raw_snils_match = re.search(r'\b(\d{11})\b', remaining_text)
            if raw_snils_match:
                snils = self.validator.validate_snils(raw_snils_match.group(1), require_checksum=True)
                if snils:
                    person_data['snils'] = snils
                    remaining_text = remaining_text.replace(raw_snils_match.group(0), '')

        # 2c. Извлекаем VIN
        vin_match = self.vin_pattern.search(remaining_text)
        if vin_match:
            vin = self.validator.validate_vin(vin_match.group(0))
            if vin:
                person_data['vin'] = vin
                remaining_text = remaining_text.replace(vin_match.group(0), '')

        # 2d. Извлекаем гос. номер автомобиля
        plate_match = self.plate_pattern.search(remaining_text)
        if plate_match:
            plate = self.validator.validate_license_plate(plate_match.group(0))
            if plate:
                person_data['license_plate'] = plate
                remaining_text = remaining_text.replace(plate_match.group(0), '')

        # 3. Извлекаем телефон
        phone_match = self.phone_pattern.search(remaining_text)
        if phone_match:
            phone = self.validator.validate_phone(phone_match.group(0))
            if phone:
                person_data['phone'] = phone
                remaining_text = remaining_text.replace(phone_match.group(0), '')

        # 4. Извлекаем дату рождения
        for date_pattern in self.date_patterns:
            date_match = date_pattern.search(remaining_text)
            if date_match:
                birthday = self.validator.validate_birthday(date_match.group(0))
                if birthday:
                    person_data['birthday'] = birthday
                    remaining_text = remaining_text.replace(date_match.group(0), '')
                    break

        # 5. Извлекаем ФИО (после того, как убрали контакты) — с нормализацией регистра
        full_name_match = self.full_name_pattern.search(remaining_text)
        if full_name_match:
            full_name = full_name_match.group(0)
            name_parts = full_name.split()

            if len(name_parts) >= 3:
                person_data['last_name'] = name_parts[0].capitalize()
                person_data['first_name'] = name_parts[1].capitalize()
                person_data['middle_name'] = name_parts[2].capitalize()
            elif len(name_parts) == 2:
                person_data['last_name'] = name_parts[0].capitalize()
                person_data['first_name'] = name_parts[1].capitalize()

            remaining_text = remaining_text.replace(full_name, '')

        # 6. Извлекаем IPN (только после удаления дат, чтобы не спутать)
        ipn_match = self.ipn_pattern.search(remaining_text)
        if ipn_match:
            ipn = self.validator.validate_ipn(ipn_match.group(0))
            if ipn:
                person_data['ipn'] = ipn
                remaining_text = remaining_text.replace(ipn_match.group(0), '')

        # 7. Остаток текста - в additional_data
        remaining_text = remaining_text.strip()
        if remaining_text:
            # Разбиваем по пробелам/запятым
            parts = re.split(r'[\s,]+', remaining_text)
            additional_data = {}
            for idx, part in enumerate(parts):
                if part.strip():
                    additional_data[f'field_{idx}'] = part.strip()

            if additional_data:
                person_data['additional_data'] = additional_data

        return person_data

    # ==================== STREAMING METHODS ====================

    async def _stream_parse_tabular(
        self,
        file_path: Path,
        encoding: str,
        separator: str,
        skip_rows: int = 0,
        column_mapping: Optional[Dict[int, str]] = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Потоковый парсинг табличного файла — строка за строкой."""
        line_num = 0
        valid_count = 0
        headers = None
        active_mapping = dict(column_mapping) if column_mapping else None
        header_checked = False

        # Определяем количество колонок из заголовка для склеивания multiline
        expected_col_count = None
        pending_line = ""

        with open(file_path, 'r', encoding=encoding, errors='replace') as f:
            for raw_line in f:
                line_num += 1
                if line_num <= skip_rows:
                    continue
                # Убираем SUB-символы (\x1a) — маркеры multivalue в базах типа Меридиан
                line = raw_line.replace('\x1a', ' ').strip()
                if not line:
                    continue

                # Детектируем заголовок в первой непустой строке после preamble
                if not header_checked:
                    header_checked = True
                    detected = self._detect_header(line, separator)
                    if detected:
                        headers = detected
                        active_mapping = self._build_column_mapping(headers)
                        expected_col_count = len(detected)
                        logger.info(f"[TXT stream] Header detected: {headers[:5]}{'...' if len(headers) > 5 else ''}")
                        logger.info(f"[TXT stream] Column mapping: {active_mapping}")
                        continue  # пропускаем строку-заголовок

                # Склеиваем multiline-значения: если строка содержит меньше колонок
                # чем заголовок, она являе��ся продолжением предыдущей строки
                if expected_col_count and separator:
                    col_count = line.count(separator) + 1
                    if col_count < expected_col_count * 0.7:
                        # Продолжение предыдущей строки
                        pending_line = pending_line + ' ' + line if pending_line else line
                        continue
                    elif pending_line:
                        # Предыдущая склеенная строка — парсим её
                        full_line = pending_line + ' ' + line
                        pending_line = ""
                        # Если склейка дала правильное число колонок — используем
                        if full_line.count(separator) + 1 >= expected_col_count * 0.7:
                            line = full_line
                        else:
                            pending_line = ""  # отбрасываем мусор

                parts = self._split_line(line, separator)
                person_data = self._extract_data_from_parts(parts, headers=headers, column_mapping=active_mapping)
                if self._is_valid_person(person_data):
                    valid_count += 1
                    yield person_data
                if line_num % 100000 == 0:
                    logger.info(f"Streaming tabular: processed {line_num} lines, valid: {valid_count}")
        logger.info(f"Streaming tabular complete: {valid_count} valid records from {line_num} lines")

    async def _stream_parse_free_text(
        self, file_path: Path, encoding: str, skip_rows: int = 0
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Потоковый парсинг свободного текста — строка за строкой с поддержкой объединения."""
        line_num = 0
        valid_count = 0
        pending_lines: List[str] = []

        with open(file_path, 'r', encoding=encoding, errors='replace') as f:
            for raw_line in f:
                line_num += 1
                if line_num <= skip_rows:
                    continue
                line = raw_line.strip()
                if not line:
                    # Пустая строка — сбрасываем накопленное
                    if pending_lines:
                        merged = ' '.join(pending_lines)
                        person_data = self._extract_data_from_text(merged)
                        if self._is_valid_person(person_data):
                            valid_count += 1
                            yield person_data
                        pending_lines = []
                    continue

                if re.match(r'(?i)^\s*(SELECT|INSERT|UPDATE|DELETE|CREATE)\b', line):
                    continue

                if self._line_has_identifier(line) or not pending_lines:
                    # Новая запись — сначала отдаём накопленную
                    if pending_lines:
                        merged = ' '.join(pending_lines)
                        person_data = self._extract_data_from_text(merged)
                        if self._is_valid_person(person_data):
                            valid_count += 1
                            yield person_data
                    pending_lines = [line]
                elif len(pending_lines) < 5:
                    pending_lines.append(line)

                if line_num % 100000 == 0:
                    logger.info(f"Streaming free-text: processed {line_num} lines, valid: {valid_count}")

        # Последняя запись
        if pending_lines:
            merged = ' '.join(pending_lines)
            person_data = self._extract_data_from_text(merged)
            if self._is_valid_person(person_data):
                valid_count += 1
                yield person_data

        logger.info(f"Streaming free-text complete: {valid_count} valid records from {line_num} lines")

    # ==================== MULTI-LINE MERGING ====================

    def _line_has_identifier(self, line: str) -> bool:
        """Проверяет, содержит ли строка идентифицирующий паттерн."""
        if self.email_pattern.search(line):
            return True
        if self.phone_pattern.search(line):
            return True
        if self.snils_pattern.search(line):
            return True
        if self.ipn_pattern.search(line):
            return True
        if self.vin_pattern.search(line.upper()):
            return True
        if self.plate_pattern.search(line):
            return True
        for dp in self.date_patterns:
            if dp.search(line):
                return True
        return False

    def _merge_continuation_lines(self, lines: List[str]) -> List[str]:
        """
        Объединяет строки-продолжения (без идентификаторов) с предыдущей записью.
        Применяется только к free-text режиму.
        Максимум 5 строк подряд объединяются, чтобы не было бесконечного слияния.
        SQL-подобные строки пропускаются.
        """
        merged: List[str] = []
        merge_count = 0

        for line in lines:
            stripped = line.strip()
            if not stripped:
                merge_count = 0
                continue

            # Пропускаем SQL
            if re.match(r'(?i)^\s*(SELECT|INSERT|UPDATE|DELETE|CREATE)\b', stripped):
                merge_count = 0
                continue

            if not merged:
                merged.append(stripped)
                merge_count = 0
                continue

            has_id = self._line_has_identifier(stripped)

            if has_id or merge_count >= 5:
                # Новая запись
                merged.append(stripped)
                merge_count = 0
            else:
                # Продолжение предыдущей
                merged[-1] = merged[-1] + ' ' + stripped
                merge_count += 1

        return merged

    def _is_valid_person(self, person_data: Dict[str, Any]) -> bool:
        """
        Проверяет, является ли запись валидной.

        Критерии:
        - Есть хотя бы 1 ключевое поле (first_name, last_name, email, phone, snils, ipn, company_name)
        - ИЛИ есть хотя бы 2 любых заполненных поля
        """
        key_fields = ['first_name', 'last_name', 'email', 'phone', 'snils', 'ipn', 'company_name', 'license_plate', 'vin']
        has_key_field = any(person_data.get(k) for k in key_fields)

        all_fields = [
            'first_name', 'last_name', 'middle_name',
            'email', 'phone', 'birthday',
            'address', 'city', 'age', 'gender',
            'snils', 'ipn', 'company_name', 'license_plate', 'vin'
        ]
        filled_fields = sum(1 for k in all_fields if person_data.get(k))

        # Записи с linking_ids также валидны (для связывания в датасетах)
        has_linking_ids = bool(person_data.get("linking_ids"))

        return has_key_field or filled_fields >= 2 or has_linking_ids

    def _is_csv_like(self, sample_lines: List[str]) -> bool:
        """
        Определяет, является ли TXT файл CSV-подобным.

        Критерии:
        - Наличие quoted values ('value' или "value")
        - Регулярный разделитель (пробел, запятая, точка с запятой, табуляция)
        - Одинаковое количество колонок в строках

        Args:
            sample_lines: Первые N строк файла для анализа

        Returns:
            True если файл CSV-подобный, False если обычный текст
        """
        if not sample_lines:
            return False

        # Фильтруем пустые строки и комментарии
        data_lines = [
            line.strip() for line in sample_lines
            if line.strip() and not line.strip().startswith('#')
        ]

        if len(data_lines) < 3:
            return False

        # Проверка 1: Наличие quoted values
        quoted_pattern = re.compile(r"['\"][^'\"]+['\"]")
        lines_with_quotes = sum(1 for line in data_lines if quoted_pattern.search(line))

        if lines_with_quotes < len(data_lines) * 0.8:  # 80% строк должны иметь кавычки
            return False

        # Проверка 2: Определение разделителя и постоянства колонок
        separators = [' ', ',', ';', '\t', '|']

        for sep in separators:
            # Подсчитываем количество разделителей в каждой строке
            counts = []
            for line in data_lines[:10]:  # Первые 10 строк
                # Убираем quoted части, чтобы не считать разделители внутри
                cleaned = quoted_pattern.sub('X', line)
                count = cleaned.count(sep)
                if count > 0:
                    counts.append(count)

            # Если 80%+ строк имеют одинаковое количество разделителей
            if len(counts) >= 3:
                from collections import Counter
                most_common_count = Counter(counts).most_common(1)[0][1]
                if most_common_count >= len(counts) * 0.8:
                    logger.info(f"✅ CSV-like detected: separator='{sep}', columns={counts[0]+1}")
                    return True

        return False
