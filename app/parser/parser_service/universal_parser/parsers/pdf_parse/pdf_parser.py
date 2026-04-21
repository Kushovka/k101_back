from pathlib import Path
from typing import AsyncGenerator, Dict, Any, Optional, List
import asyncio
import logging
import re
import pdfplumber
import pandas as pd

from ...core.base_parser import BaseParser
from .column_detector import ColumnDetector
from ....utils.validators import DataValidator

logger = logging.getLogger(__name__)


class PDFParser(BaseParser):
    """
    PDF парсер, который извлекает структурированные данные из PDF файлов.
    Поддерживает:
    - Извлечение таблиц
    - Извлечение текста с применением regex для поиска email, телефонов, имен
    - Валидацию данных
    """

    def __init__(self):
        self.detector = ColumnDetector()
        self.validator = DataValidator()

        # Регулярные выражения для извлечения данных
        self.email_regex = re.compile(r'\b[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+\b')
        # Поддержка разных форматов телефонов (RU, KZ, BY, UA)
        self.phone_regex = re.compile(r'[\+]?[(]?[0-9]{1,4}[)]?[-\s\.]?[(]?[0-9]{1,4}[)]?[-\s\.]?[0-9]{1,4}[-\s\.]?[0-9]{1,9}')
        # Имена (русские и латинские)
        self.name_regex = re.compile(r'\b[А-ЯЁA-Z][а-яёa-z]+(?:\s+[А-ЯЁA-Z][а-яёa-z]+){1,2}\b')
        # Возраст
        self.age_regex = re.compile(r'\b(?:возраст|age|лет)[\s:]+(\d{1,3})\b', re.IGNORECASE)
        # VIN и гос. номера (СНГ форматы)
        self.vin_regex = re.compile(r'\b[A-HJ-NPR-Z0-9]{17}\b')
        self.plate_regex = re.compile(
            r'(?:'
            r'[А-ЯA-Z]\d{3}[А-ЯA-Z]{2}\d{2,3}'
            r'|[А-ЯA-Z]{2}\d{4}[А-ЯA-Z]{2}'
            r'|\d{3}[A-Z]{2,3}\d{2}'
            r'|\d{4}[А-ЯA-Z]{2}\d'
            r'|\d{2}[А-ЯA-Z]{2}\d{3}'
            r'|[А-ЯA-Z]{2}\d{3}[А-ЯA-Z]{2}'
            r'|\d{2}[A-Z]{2}\d{3}'
            r'|\d{2}[A-Z]\d{3}[A-Z]{2}'
            r')'
        )

    def can_parse(self, filename: str) -> bool:
        return filename.lower().endswith(".pdf")

    async def parse_file(self, file_path: Path) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Асинхронно парсит PDF файл.
        Сначала пытается извлечь таблицы, затем извлекает данные из текста.
        """
        try:
            # Пробуем извлечь таблицы
            logger.info(f"Начинаю парсинг PDF файла: {file_path}")
            table_records = await self._extract_tables(file_path)

            if table_records:
                logger.info(f"Извлечено {len(table_records)} записей из таблиц")
                for record in table_records:
                    yield record

            # Извлекаем данные из текста
            text_records = await self._extract_from_text(file_path)
            if text_records:
                logger.info(f"Извлечено {len(text_records)} записей из текста")
                for record in text_records:
                    yield record

        except Exception as e:
            logger.error(f"Ошибка при парсинге PDF файла {file_path}: {e}", exc_info=True)
            raise

    async def _extract_tables(self, file_path: Path) -> List[Dict[str, Any]]:
        """
        Извлекает таблицы из PDF и обрабатывает их как CSV/Excel
        """
        records = []

        try:
            tables = await asyncio.to_thread(self._read_pdf_tables, file_path)

            for table_df in tables:
                if table_df is None or table_df.empty:
                    continue

                # Используем column detector для определения типов колонок
                column_mapping = self.detector.map_columns(table_df)

                if not column_mapping:
                    logger.warning("Не удалось определить маппинг колонок для таблицы")
                    continue

                # Обрабатываем DataFrame
                table_records = await asyncio.to_thread(
                    self._process_dataframe, table_df, column_mapping
                )
                records.extend(table_records)

        except Exception as e:
            logger.warning(f"Не удалось извлечь таблицы из PDF: {e}")

        return records

    def _read_pdf_tables(self, file_path: Path) -> List[pd.DataFrame]:
        """
        Синхронное чтение таблиц из PDF
        """
        tables = []

        try:
            with pdfplumber.open(file_path) as pdf:
                for page_num, page in enumerate(pdf.pages, 1):
                    logger.info(f"Обработка страницы {page_num}/{len(pdf.pages)}")

                    # Извлекаем таблицы со страницы
                    page_tables = page.extract_tables()

                    if page_tables:
                        for table in page_tables:
                            if table and len(table) > 1:  # Есть заголовок и данные
                                # Преобразуем в DataFrame
                                df = pd.DataFrame(table[1:], columns=table[0])
                                # Очищаем пустые строки
                                df = df.dropna(how='all')
                                if not df.empty:
                                    tables.append(df)

        except Exception as e:
            logger.error(f"Ошибка при чтении таблиц из PDF: {e}")

        return tables

    async def _extract_from_text(self, file_path: Path) -> List[Dict[str, Any]]:
        """
        Извлекает данные из неструктурированного текста PDF
        """
        records = []

        try:
            # Извлекаем текст из всех страниц
            full_text = await asyncio.to_thread(self._read_pdf_text, file_path)

            # Извлекаем все emails
            emails = list(set(self.email_regex.findall(full_text)))

            # Извлекаем все телефоны
            phones_raw = self.phone_regex.findall(full_text)
            phones = [self.validator.validate_phone(p) for p in phones_raw]
            phones = [p for p in phones if p is not None]  # Фильтруем невалидные

            # Извлекаем имена
            names_raw = self.name_regex.findall(full_text)

            # Создаем записи для каждой комбинации найденных данных
            # Если найдено несколько типов данных, создаем по записи на каждый email/phone
            # Извлекаем VIN и гос. номера из текста
            vins_raw = self.vin_regex.findall(full_text.upper())
            vins = [self.validator.validate_vin(v) for v in vins_raw]
            vins = [v for v in vins if v is not None]

            plates_raw = self.plate_regex.findall(full_text)
            plates = [self.validator.validate_license_plate(p) for p in plates_raw]
            plates = [p for p in plates if p is not None]

            if emails or phones or vins or plates:
                max_records = max(len(emails), len(phones), len(vins), len(plates))

                for i in range(max_records):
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
                        "birthday": None,
                        "address": None,
                        "city": None,
                        "license_plate": None,
                        "vin": None,
                    }

                    # Присваиваем email
                    if i < len(emails):
                        validated_email = self.validator.validate_email(emails[i])
                        if validated_email:
                            person_data["email"] = validated_email

                    # Присваиваем телефон
                    if i < len(phones):
                        person_data["phone"] = phones[i]

                    # Присваиваем VIN
                    if i < len(vins):
                        person_data["vin"] = vins[i]

                    # Присваиваем гос. номер
                    if i < len(plates):
                        person_data["license_plate"] = plates[i]

                    # Пытаемся присвоить имя из найденных
                    if i < len(names_raw):
                        name_parts = self._parse_full_name(names_raw[i])
                        person_data.update(name_parts)

                    # Пытаемся извлечь возраст
                    age_match = self.age_regex.search(full_text)
                    if age_match:
                        validated_age = self.validator.validate_age(age_match.group(1))
                        if validated_age:
                            person_data["age"] = validated_age

                    if self._is_valid_person(person_data):
                        records.append(person_data)

        except Exception as e:
            logger.error(f"Ошибка при извлечении данных из текста PDF: {e}")

        return records

    def _read_pdf_text(self, file_path: Path) -> str:
        """
        Синхронное чтение текста из всех страниц PDF
        """
        full_text = ""

        try:
            with pdfplumber.open(file_path) as pdf:
                for page_num, page in enumerate(pdf.pages, 1):
                    text = page.extract_text()
                    if text:
                        full_text += text + "\n"

        except Exception as e:
            logger.error(f"Ошибка при чтении текста из PDF: {e}")

        return full_text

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

        # Убираем .0 из строковых представлений чисел
        if str_value.endswith('.0'):
            try:
                float_val = float(str_value)
                if float_val.is_integer():
                    return str(int(float_val))
            except ValueError:
                pass

        return str_value

    def _process_dataframe(self, df: pd.DataFrame, column_mapping: Dict[str, str]) -> List[Dict[str, Any]]:
        """
        Обрабатывает DataFrame из таблицы PDF аналогично CSV/Excel парсерам
        """
        processed_records = []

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
                "birthday": None,
                "address": None,
                "city": None,
                "license_plate": None,
                "vin": None,
            }
            person_additional: Dict[str, str] = {}

            for column, value in row.items():
                if pd.isna(value) or str(value).strip() == "":
                    continue

                col_type = column_mapping.get(str(column), "additional")
                str_value = self._clean_value(value)

                if col_type == "full_name":
                    parsed_name = self._parse_full_name(str_value)
                    for key in ["last_name", "first_name", "middle_name"]:
                        if person_data[key] is None:
                            person_data[key] = parsed_name.get(key)
                elif col_type in person_data:
                    if person_data[col_type] is not None:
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
                    elif col_type == "birthday":
                        person_data["birthday"] = self.validator.validate_birthday(value)
                    elif col_type == "address":
                        person_data["address"] = str_value
                    elif col_type == "license_plate":
                        person_data["license_plate"] = self.validator.validate_license_plate(value)
                    elif col_type == "vin":
                        person_data["vin"] = self.validator.validate_vin(value)
                    else:
                        person_data[col_type] = str_value
                else:
                    person_additional[str(column)] = str_value

            # Извлекаем email из дополнительных полей, если основное поле пусто
            if person_data.get("email") is None and person_additional:
                extracted_email = self.validator.extract_email_from_dict(person_additional)
                if extracted_email:
                    person_data["email"] = extracted_email
                    logger.debug(f"Extracted email from additional_data: {extracted_email}")

            if self._is_valid_person(person_data):
                if person_additional:
                    person_data["additional_data"] = person_additional
                processed_records.append(person_data)

        return processed_records

    def _parse_full_name(self, full_name: str) -> Dict[str, Optional[str]]:
        """
        Парсит полное имя в компоненты (фамилия, имя, отчество)
        """
        if not full_name or pd.isna(full_name):
            return {"last_name": None, "first_name": None, "middle_name": None}

        cleaned = re.sub(r"[,.;]", " ", str(full_name)).strip()
        parts = re.split(r"\s+", cleaned)

        if len(parts) >= 3:
            return {
                "last_name": parts[0],
                "first_name": parts[1],
                "middle_name": " ".join(parts[2:])
            }
        elif len(parts) == 2:
            return {
                "last_name": parts[0],
                "first_name": parts[1],
                "middle_name": None
            }
        elif len(parts) == 1:
            return {
                "last_name": parts[0],
                "first_name": None,
                "middle_name": None
            }

        return {"last_name": None, "first_name": None, "middle_name": None}

    def _is_valid_person(self, person_data: Dict[str, Any]) -> bool:
        """
        Проверяет, содержит ли запись хотя бы одно из ключевых полей
        """
        key_fields = ["first_name", "last_name", "email", "phone", "snils", "ipn", "license_plate", "vin"]
        return any(
            person_data.get(k) is not None
            for k in key_fields
        )
