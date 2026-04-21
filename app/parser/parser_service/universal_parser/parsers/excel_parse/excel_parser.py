import asyncio
import pandas as pd
from typing import Dict, List, Any, Optional, Literal, AsyncGenerator
from pathlib import Path
import logging
import re

# Try relative imports first, fall back to absolute
try:
    from .column_detector import ColumnDetector
    from ....utils.validators import DataValidator
    from ..column_detection_hybrid import HybridColumnDetector
    from ..header_detection import detect_has_header
    from ..llm_header_generator import create_llm_header_generator
except ImportError:
    # Fallback for direct execution
    import sys
    import os
    current_dir = os.path.dirname(os.path.abspath(__file__))
    parent_dir = os.path.abspath(os.path.join(current_dir, '..'))
    utils_dir = os.path.abspath(os.path.join(current_dir, '..', '..', '..', 'utils'))
    if parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)
    if utils_dir not in sys.path:
        sys.path.insert(0, utils_dir)

    from column_detector import ColumnDetector
    from validators import DataValidator
    from column_detection_hybrid import HybridColumnDetector
    from header_detection import detect_has_header
    from llm_header_generator import create_llm_header_generator

logger = logging.getLogger(__name__)

ExcelEngine = Literal['openpyxl', 'xlrd','pyxlsb', 'odf']


class ExcelParser:
    # ОПТИМИЗАЦИЯ: Предкомпилированные regex паттерны (вынесены из цикла!)
    EMAIL_PATTERN = re.compile(r'[\w\.-]+@[\w\.-]+\.\w+')
    PHONE_PATTERN = re.compile(r'[\+\d][\d\(\)\-\s\u2010-\u2015\u2212]{6,}')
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
        # Rule-based детектор (fallback)
        self.detector = ColumnDetector()
        # Гибридный детектор (правила + ML)
        self.hybrid_detector = HybridColumnDetector(use_ml=use_ml_detection, ml_threshold=0.65)
        self.validator = DataValidator()
        self.use_ml_detection = use_ml_detection
        # Генератор заголовков через LLM для файлов без заголовков
        self.llm_header_gen = create_llm_header_generator()

    async def parse_file(
        self,
        file_path: Path,
        chunk_size: int = 5000  # ОПТИМИЗИРОВАНО v2: уменьшено для экономии памяти
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Асинхронно читает Excel-файл, пробует разные движки и отдаёт записи по одной.
        """
        try:
            # Асинхронно читаем Excel без блокировки event loop
            dfs: dict[str, pd.DataFrame] = await asyncio.to_thread(self._read_excel, file_path)
        except Exception as e:
            logger.error(f"Не удалось прочитать файл {file_path}: {e}")
            return

        # === Цикл по листам Excel ===
        for sheet_name, df in dfs.items():
            if df.empty:
                logger.info(f"Лист '{sheet_name}' пустой, пропускаем.")
                continue

            # Разбиваем лист на независимые таблицы (если несколько таблиц на одном листе)
            segments = self._split_multi_table_sheet(df)

            for seg_idx, segment_df in enumerate(segments):
                if segment_df.empty or len(segment_df) < 2:
                    continue

                seg_label = f"sheet='{sheet_name}'" + (
                    f", table {seg_idx + 1}/{len(segments)}" if len(segments) > 1 else ""
                )

                # Для вложенных таблиц сбрасываем унаследованные имена колонок
                if seg_idx > 0:
                    segment_df = segment_df.reset_index(drop=True)
                    segment_df.columns = range(len(segment_df.columns))

                # Разворачиваем многоуровневые шапки (2, 3, N уровней) итеративно
                segment_df = self._flatten_all_header_rows(segment_df)

                # Определяем наличие заголовков
                has_header = detect_has_header(segment_df)

                if not has_header:
                    logger.info(f"{seg_label}: no headers, renaming columns to numeric")
                    segment_df.columns = range(len(segment_df.columns))

                # Получаем маппинг колонок
                if has_header:
                    if self.use_ml_detection:
                        column_mapping: dict[str, str] = self.hybrid_detector.detect(segment_df)
                    else:
                        column_mapping: dict[str, str] = self.detector.map_columns(segment_df)
                else:
                    # Файл БЕЗ заголовков - пытаемся сгенерировать через LLM
                    logger.info(f"{seg_label}: attempting LLM header generation")
                    llm_headers = None
                    if self.llm_header_gen.enabled:
                        try:
                            llm_headers = self.llm_header_gen.generate_headers(segment_df)
                            if llm_headers:
                                logger.info(f"✅ LLM generated headers for {seg_label}: {llm_headers}")
                                segment_df.columns = llm_headers
                                column_mapping: dict[str, str] = self.detector.map_columns(segment_df)
                            else:
                                logger.warning("LLM header generation returned None, fallback to content detection")
                        except Exception as e:
                            logger.error(f"LLM header generation failed: {e}", exc_info=True)

                    if llm_headers is None:
                        logger.info("Using content-based detection (no LLM headers)")
                        if self.use_ml_detection:
                            column_mapping: dict[str, str] = self.hybrid_detector.detect(segment_df, prefer_ml=True)
                        else:
                            column_mapping: dict[str, str] = self.detector.map_columns(segment_df)

                    non_additional = sum(1 for v in column_mapping.values() if v != 'additional')
                    if non_additional == 0:
                        logger.warning("No columns detected, trying smart column order detection")
                        from ..csv_parse.csv_parser import CSVParser
                        temp_parser = CSVParser()
                        column_mapping: dict[str, str] = temp_parser._detect_columns_by_order_and_content(segment_df)

                if not column_mapping:
                    logger.warning(f"Не удалось определить маппинг колонок для {seg_label} файла {file_path}.")
                    column_mapping = {str(col): "additional" for col in segment_df.columns}

                logger.info(f"{seg_label} column mapping: {column_mapping}")

                total_rows = len(segment_df)
                for start in range(0, total_rows, chunk_size):
                    chunk_df: pd.DataFrame = segment_df.iloc[start:start + chunk_size]
                    records: list[Dict[str, Any]] = await asyncio.to_thread(
                        self._process_dataframe, chunk_df, column_mapping
                    )
                    for rec in records:
                        yield rec


    def _read_excel(self, file_path: Path) -> dict[str, pd.DataFrame]:
        """
        Универсальный метод чтения Excel/HTML файлов.
        Всегда возвращает словарь {sheet_name: DataFrame}.
        """
        file_ext = str(file_path).lower()

        # Пробуем openpyxl (.xlsx)
        if file_ext.endswith('.xlsx'):
            try:
                df = pd.read_excel(file_path, engine='openpyxl', dtype=str, keep_default_na=False,
                                na_values=['', ' ', r'\N', 'NULL', 'null', 'NaN', 'nan', 'None', 'N/A', 'n/a'])
                logger.info(f"Файл прочитан с помощью движка 'openpyxl'")
                return {"Sheet1": df}
            except Exception as e:
                logger.warning(f"openpyxl не сработал: {e}")

        # Пробуем xlrd (.xls) - старый формат Excel
        if file_ext.endswith('.xls') and not file_ext.endswith('.xlsx'):
            try:
                df = pd.read_excel(file_path, engine='xlrd', dtype=str, keep_default_na=False,
                                na_values=['', ' ', r'\N', 'NULL', 'null', 'NaN', 'nan', 'None', 'N/A', 'n/a'])
                logger.info(f"Файл прочитан с помощью движка 'xlrd'")
                return {"Sheet1": df}
            except Exception as e:
                logger.warning(f"xlrd не сработал: {e}")

            # Если xlrd не сработал, пробуем pyxlsb для .xlsb файлов
            try:
                df = pd.read_excel(file_path, engine='pyxlsb', dtype=str, keep_default_na=False,
                                na_values=['', ' ', r'\N', 'NULL', 'null', 'NaN', 'nan', 'None', 'N/A', 'n/a'])
                logger.info(f"Файл прочитан с помощью движка 'pyxlsb'")
                return {"Sheet1": df}
            except Exception as e:
                logger.warning(f"pyxlsb не сработал: {e}")

        # Пробуем HTML
        try:
            df_list = pd.read_html(file_path, encoding='utf-8', encoding_errors='replace')
            if df_list:
                logger.info(f"Файл прочитан как HTML-таблица")
                return {f"Sheet{i+1}": df for i, df in enumerate(df_list)}
        except Exception as e:
            logger.warning(f"HTML чтение не удалось: {e}")

        raise ValueError("Не удалось прочитать файл ни одним из доступных способов.")
    

    def _split_multi_table_sheet(self, df: pd.DataFrame) -> list[pd.DataFrame]:
        """
        Разбивает лист на независимые таблицы по строкам-разделителям (полностью пустым строкам).

        Типичный паттерн:
          Таблица 1 (строки 0–49)
          [пустая строка]
          Таблица 2 (строки 51–100, со своей шапкой)

        Каждый сегмент обрабатывается независимо — у него могут быть свои заголовки.
        """
        if df.empty:
            return [df]

        # Строка считается разделителем если все значения NaN
        is_empty = df.isnull().all(axis=1)

        if not is_empty.any():
            return [df]  # Пустых строк нет — одна таблица

        segments: list[pd.DataFrame] = []
        start = 0
        i = 0

        while i < len(df):
            if is_empty.iloc[i]:
                # Нашли пустую строку — закрываем текущий сегмент
                if i > start:
                    seg = df.iloc[start:i].copy().reset_index(drop=True)
                    if len(seg) >= 2:
                        segments.append(seg)
                # Пропускаем все подряд идущие пустые строки
                while i < len(df) and is_empty.iloc[i]:
                    i += 1
                start = i
            else:
                i += 1

        # Последний сегмент
        if start < len(df):
            seg = df.iloc[start:].copy().reset_index(drop=True)
            if len(seg) >= 2:
                segments.append(seg)

        if not segments:
            return [df]

        if len(segments) > 1:
            logger.info(f"Sheet contains {len(segments)} separate tables, processing each independently")

        return segments

    def _flatten_all_header_rows(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Итеративно разворачивает многоуровневые шапки (2, 3, N уровней).
        Вызывает _maybe_flatten_multi_row_header до тех пор, пока строк не перестаёт убывать.

        Пример 3-уровневой шапки:
          Row 0 (cols): Отдел | Продажи |          |
          Row 1 (data): Период | Январь  | Февраль  |
          Row 2 (data): Показ. | Факт    | Факт     |
          → flatten 1: Отдел | Продажи_Январь | Продажи_Февраль
          → flatten 2: Отдел | Продажи_Январь_Факт | Продажи_Февраль_Факт
        """
        for _ in range(5):  # max 5 уровней заголовков
            prev_len = len(df)
            df = self._maybe_flatten_multi_row_header(df)
            if len(df) == prev_len:
                break  # Ничего не изменилось — больше уровней нет
        return df

    def _maybe_flatten_multi_row_header(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Обнаруживает и разворачивает 2-уровневые шапки с merged-ячейками.

        Паттерн:
          Row 0 (→ column names): Филиал | Сотрудник | (empty) | Клиент | (empty) | (empty) | Услуги | ...
          Row 1 (→ первая строка данных): (empty) | Имя | Специализация | Имя | Телефон | Email | Категория | ...

        После flatten:
          Филиал | Сотрудник_Имя | Специализация | Клиент_Имя | Телефон | Email | Услуги_Категория | ...
        """
        if df.empty or len(df) < 2:
            return df

        row1 = df.iloc[0]

        sub_header_keywords = [
            'имя', 'name', 'фамилия', 'отчество', 'телефон', 'phone',
            'email', 'почта', 'дата', 'date', 'статус', 'status',
            'категория', 'category', 'стоимость', 'название', 'специализация',
            'специальность', 'должность', 'position',
        ]

        str_vals = [str(v).strip() for v in row1.values if pd.notna(v) and str(v).strip() not in ('', 'nan')]
        keyword_hits = sum(
            1 for v in str_vals
            if any(kw in v.lower() for kw in sub_header_keywords)
        )

        # Если в первой строке есть реальные данные (email, длинные числа) — это не sub-header
        has_data = any(
            '@' in v or (v.replace('+', '').replace('-', '').replace(' ', '').isdigit() and len(v) >= 10)
            for v in str_vals
        )

        if keyword_hits < 3 or has_data:
            return df

        logger.info(f"Multi-row header detected (keyword hits: {keyword_hits}), flattening...")

        from collections import Counter

        sub_vals = [
            str(v).strip() if pd.notna(v) and str(v).strip() not in ('', 'nan', 'None') else ''
            for v in row1.values
        ]

        # Считаем, сколько раз каждое sub-значение встречается (для обнаружения дубликатов)
        sub_counts = Counter(v for v in sub_vals if v)

        new_cols = []
        last_group = ''
        for col, sub in zip(df.columns, sub_vals):
            group = str(col).strip()
            if group.lower().startswith('unnamed'):
                # Unnamed = продолжение предыдущей merged-группы
                group = last_group
            else:
                last_group = group

            if sub:
                if sub_counts[sub] > 1 and group:
                    # Дублирующийся sub-header: добавляем группу как префикс (Клиент_Имя, Сотрудник_Имя)
                    new_cols.append(f"{group}_{sub}")
                else:
                    # Уникальный sub-header: используем как есть (Телефон, Email, Специализация)
                    new_cols.append(sub)
            else:
                new_cols.append(group if group else str(col))

        # Дедупликация оставшихся дубликатов (напр. 3 x "Услуги_Категория")
        seen: dict[str, int] = {}
        deduped = []
        for col in new_cols:
            if col in seen:
                seen[col] += 1
                deduped.append(f"{col}_{seen[col]}")
            else:
                seen[col] = 0
                deduped.append(col)

        result = df.iloc[1:].copy()
        result.columns = deduped
        result = result.reset_index(drop=True)
        logger.info(f"Flattened columns: {deduped}")
        return result

    def _parse_full_name(self, full_name: str) -> Dict[str, Optional[str]]:
        """
        Улучшенный парсинг ФИО с поддержкой разных форматов:
        - "Фамилия Имя Отчество" (русский формат)
        - "Имя Фамилия" (западный формат)
        - "Фамилия Имя" (без отчества)
        """
        if not full_name or pd.isna(full_name):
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

    def _process_dataframe(self, df: pd.DataFrame, column_mapping: Dict[str, str]) -> list[Dict[str, Any]]:
        processed_records: list[Dict[str, Any]] = []
        skipped_count = 0

        # OPTIMIZATION: to_dict('records') is 2-5x faster than iterrows()
        for row_idx, row in enumerate(df.to_dict('records')):
            person_data: Dict[str, Optional[Any]] = {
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
                "telegram_username": None,
                # Vehicle fields
                "license_plate": None,
                "vin": None,
                "brand": None,
                "model": None,
                "year": None,
                "color": None,
                # Company fields
                "company_name": None,
                "ogrn": None,
                "kpp": None,
                "okved": None,
                "legal_address": None,
                "actual_address": None,
                "director": None,
                "website": None,
                "registration_date": None,
            }
            person_additional: Dict[str, str] = {}
            doc_serial: Optional[str] = None
            doc_number: Optional[str] = None

            for column, value in row.items():
                if pd.isna(value) or str(value).strip() == "":
                    continue

                column_str = str(column)
                col_type = column_mapping.get(column_str, "additional")
                str_value = self._clean_value(value)

                if col_type == "id":
                    # Сохраняем ВСЕ id колонки в linking_ids как "column_name:value"
                    person_data["linking_ids"].append(f"{column}:{str_value}")
                    # Первый id также в linking_id (обратная совместимость)
                    if person_data["linking_id"] is None:
                        person_data["linking_id"] = str_value
                    # Все id-колонки также в additional для доступа по имени
                    person_additional[column_str] = str_value
                elif col_type == "full_name":
                    parsed_name = self._parse_full_name(str_value)
                    for key in ["last_name", "first_name", "middle_name"]:
                        if person_data[key] is None:
                            person_data[key] = parsed_name.get(key)
                elif col_type in person_data:
                    # Если основное поле уже заполнено, добавляем в additional с оригинальным именем колонки
                    if person_data[col_type] is not None:
                        person_additional[column_str] = str_value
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
                        person_data["address"] = str_value
                    elif col_type == "city":
                        person_data["city"] = str_value
                    elif col_type == "telegram_username":
                        tg = str_value.lstrip('@').lower().strip() if str_value else None
                        person_data["telegram_username"] = tg if tg else None
                    else:
                        person_data[col_type] = str_value
                elif col_type == "document_serial":
                    doc_serial = re.sub(r'\D', '', str_value)
                elif col_type == "document_number":
                    doc_number = re.sub(r'\D', '', str_value)
                elif col_type == "license_plate":
                    person_data["license_plate"] = self.validator.validate_license_plate(value)
                elif col_type == "vin":
                    person_data["vin"] = self.validator.validate_vin(value)
                elif col_type == "brand":
                    person_data["brand"] = str_value if str_value else None
                elif col_type == "model":
                    person_data["model"] = str_value if str_value else None
                elif col_type == "year":
                    try:
                        y = int(float(str_value))
                        person_data["year"] = y if 1886 <= y <= 2100 else None
                    except (ValueError, TypeError):
                        person_data["year"] = None
                elif col_type == "color":
                    person_data["color"] = str_value.lower() if str_value else None
                elif col_type == "company_name":
                    person_data["company_name"] = str_value if str_value else None
                elif col_type == "ogrn":
                    person_data["ogrn"] = self.validator.validate_ogrn(value)
                elif col_type == "kpp":
                    person_data["kpp"] = self.validator.validate_kpp(value)
                elif col_type == "okved":
                    person_data["okved"] = str_value if str_value else None
                elif col_type == "legal_address":
                    person_data["legal_address"] = str_value if str_value else None
                elif col_type == "actual_address":
                    person_data["actual_address"] = str_value if str_value else None
                elif col_type == "director":
                    person_data["director"] = str_value if str_value else None
                elif col_type == "website":
                    person_data["website"] = str_value if str_value else None
                elif col_type == "registration_date":
                    person_data["registration_date"] = str_value if str_value else None
                else:
                    person_additional[column_str] = str_value

            # Объединяем серию и номер паспорта если оба присутствуют и passport не заполнен
            if person_data["passport"] is None and doc_serial and doc_number:
                combined = f"{doc_serial} {doc_number}"
                person_data["passport"] = self.validator.validate_passport(combined)

            # ========== CRITICAL: Извлечение идентификаторов из строки ==========
            # Даже если колонки не определены, ищем email/phone во ВСЕХ значениях строки

            # 1. Извлекаем email
            if person_data.get("email") is None:
                # Сначала пробуем валидатор (он ищет по ключевым словам)
                if person_additional:
                    extracted_email = self.validator.extract_email_from_dict(person_additional)
                    if extracted_email:
                        person_data["email"] = extracted_email
                        logger.debug(f"Extracted email from additional_data: {extracted_email}")

                # Если не нашли - ищем по паттерну во ВСЕХ значениях строки
                if person_data.get("email") is None:
                    for column, value in row.items():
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
                                logger.info(f"Found email in row by pattern: {validated}")
                                break  # EARLY EXIT

            # 2. Извлекаем phone
            if person_data.get("phone") is None:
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
                            logger.info(f"Found phone in row by pattern: {validated}")
                            break  # EARLY EXIT

            # 3. Извлекаем VIN и гос. номер из строк по паттерну
            if person_data.get("vin") is None:
                for column, value in row.items():
                    if pd.isna(value):
                        continue
                    m = self.VIN_PATTERN.search(str(value).upper())
                    if m:
                        validated = self.validator.validate_vin(m.group(0))
                        if validated:
                            person_data["vin"] = validated
                            logger.debug(f"Found VIN in row by pattern: {validated}")
                            break

            if person_data.get("license_plate") is None:
                for column, value in row.items():
                    if pd.isna(value):
                        continue
                    m = self.PLATE_PATTERN.search(str(value).upper())
                    if m:
                        validated = self.validator.validate_license_plate(m.group(0))
                        if validated:
                            person_data["license_plate"] = validated
                            logger.debug(f"Found license_plate in row by pattern: {validated}")
                            break

            # 4. НЕ извлекаем имя автоматически из строк!
            # Причина: несколько слов могут быть НЕ ФИО (адрес, описание, etc)
            # Только если колонка определена как full_name - тогда парсим

            if self._is_valid_person(person_data, person_additional):
                if person_additional:
                    person_additional = self._group_repeated_columns(person_additional)
                    person_data["additional_data"] = person_additional
                # Убираем пустой linking_ids чтобы не засорять данные
                if not person_data.get("linking_ids"):
                    person_data.pop("linking_ids", None)
                processed_records.append(person_data)
            else:
                skipped_count += 1
                logger.warning(
                    f"Row {row_idx} SKIPPED - no valid identifying fields. "
                    f"first_name={person_data.get('first_name')}, "
                    f"last_name={person_data.get('last_name')}, "
                    f"email={person_data.get('email')}, "
                    f"phone={person_data.get('phone')}, "
                    f"snils={person_data.get('snils')}, "
                    f"ipn={person_data.get('ipn')}"
                )

        if skipped_count > 0:
            logger.warning(f"Total rows skipped: {skipped_count} out of {len(df)}")

        if processed_records:
            logger.info(f"Processed {len(processed_records)} valid records from dataframe")
        else:
            logger.warning(f"No valid records found in dataframe of {len(df)} rows")

        return processed_records

    def _group_repeated_columns(self, additional: Dict[str, str]) -> Dict[str, Any]:
        """
        Схлопывает повторяющиеся колонки с числовым суффиксом в массивы объектов.

        Пример:
          {'Услуги_Категория': 'A', 'Услуги_Название': 'X', 'Услуги_Стоимость, ₽': '100',
           'Услуги_Категория_1': 'B', 'Услуги_Название_1': 'Y', 'Услуги_Стоимость, ₽_1': '200'}
          →
          {'Услуги': [
              {'Категория': 'A', 'Название': 'X', 'Стоимость, ₽': '100'},
              {'Категория': 'B', 'Название': 'Y', 'Стоимость, ₽': '200'},
          ]}
        """
        import re

        # Находим ключи вида "Группа_Поле" и "Группа_Поле_N"
        group_pattern = re.compile(r'^(.+?)_([^_].+?)(?:_(\d+))?$')

        groups: Dict[str, Dict[int, Dict[str, str]]] = {}
        plain: Dict[str, Any] = {}

        for key, val in additional.items():
            m = group_pattern.match(key)
            if m:
                group_name = m.group(1)
                field_name = m.group(2)
                slot_idx = int(m.group(3)) if m.group(3) else 0
                if group_name not in groups:
                    groups[group_name] = {}
                if slot_idx not in groups[group_name]:
                    groups[group_name][slot_idx] = {}
                groups[group_name][slot_idx][field_name] = val
            else:
                plain[key] = val

        result: Dict[str, Any] = plain.copy()
        for group_name, slots in groups.items():
            if len(slots) == 1 and 0 in slots:
                # Только один слот — не оборачиваем в массив, раскрываем обратно
                for field, val in slots[0].items():
                    result[f"{group_name}_{field}"] = val
            else:
                # Несколько слотов — массив объектов
                result[group_name] = [slots[i] for i in sorted(slots.keys()) if any(slots[i].values())]

        return result

    def _is_valid_person(self, person_data: Dict[str, Optional[Any]], person_additional: Optional[Dict[str, str]] = None) -> bool:
        """
        Проверяет, является ли запись валидной.
        Сохраняем строку если:
        - есть хотя бы одно ключевое поле (имя/email/phone/snils/ipn)
        - ИЛИ 2+ заполненных person_data поля
        - ИЛИ 3+ заполненных additional_data поля (строки визитов без данных клиента, но с метаданными)
        """
        key_fields = ["first_name", "last_name", "email", "phone", "snils", "ipn", "driver_license",
                      "vin", "license_plate", "company_name", "ogrn"]
        has_key_field = any(person_data.get(k) is not None and str(person_data.get(k)).strip() for k in key_fields)

        all_fields = ["first_name", "last_name", "middle_name", "email", "phone",
                      "age", "gender", "snils", "ipn", "driver_license", "birthday", "address", "city",
                      "vin", "license_plate", "brand", "model", "company_name", "ogrn"]
        filled_fields = sum(1 for k in all_fields if person_data.get(k) is not None and str(person_data.get(k)).strip())

        # Строка с богатыми additional_data (напр. запись о визите без данных клиента) тоже ценна
        has_rich_additional = bool(person_additional) and len(person_additional) >= 3

        # Записи с linking_ids также валидны (для связывания в датасетах)
        has_linking_ids = bool(person_data.get("linking_ids"))

        return has_key_field or filled_fields >= 2 or has_rich_additional or has_linking_ids