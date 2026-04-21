import re
from pathlib import Path
from typing import AsyncGenerator, Dict, Any, Optional, List, Tuple
import logging

from ...core.base_parser import BaseParser
from ....utils.validators import DataValidator

logger = logging.getLogger(__name__)


class SQLParser(BaseParser):
    """
    Парсер для SQL файлов (.sql).

    Извлекает данные из SQL скриптов, особенно из INSERT INTO запросов.
    Поддерживает различные форматы SQL INSERT:
    - INSERT INTO table VALUES (...)
    - INSERT INTO table (col1, col2) VALUES (...)
    - Множественные VALUES в одном INSERT
    - Многострочные INSERT запросы
    """

    def __init__(self):
        self.validator = DataValidator()

        # Регулярные выражения для извлечения данных
        # Паттерн для INSERT INTO ... VALUES
        self.insert_pattern = re.compile(
            r'INSERT\s+INTO\s+([`"\']?\w+[`"\']?)\s*'
            r'(?:\((.*?)\))?\s*'
            r'VALUES\s*'
            r'(.*?)(?:;|\n\s*INSERT|\n\s*$)',
            re.IGNORECASE | re.DOTALL
        )

        # Паттерн для извлечения значений из VALUES (...), (...), ...
        self.values_pattern = re.compile(r'\((.*?)\)', re.DOTALL)

        # Паттерны для извлечения различных типов данных
        self.email_pattern = re.compile(
            r'["\']?([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})["\']?',
            re.IGNORECASE
        )
        self.phone_pattern = re.compile(
            r'["\']?([\+]?[78][\d\s\-\(\)\u2010-\u2015\u2212]{9,})["\']?'
        )
        # Паттерн для русских имен (ФИО)
        self.name_pattern = re.compile(
            r'["\']([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){0,2})["\']',
            re.UNICODE
        )
        self.age_pattern = re.compile(r'\b(\d{1,3})\b')
        self.gender_pattern = re.compile(
            r'["\']?(м|ж|муж|жен|мужской|женский|male|female|m|f)["\']?',
            re.IGNORECASE
        )
        self.vin_pattern = re.compile(r'\b[A-HJ-NPR-Z0-9]{17}\b')
        self.plate_pattern = re.compile(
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
        """Проверяет, что файл имеет расширение .sql"""
        return filename.lower().endswith(".sql")

    async def parse_file(self, file_path: Path) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Асинхронно читает SQL файл и извлекает данные о людях.

        Args:
            file_path: Путь к SQL файлу

        Yields:
            Dict с данными о человеке в формате OpenSearch
        """
        try:
            # Читаем файл с разными кодировками
            content = await self._read_file(file_path)

            # Извлекаем все INSERT запросы
            found_inserts = False
            insert_statements = self.insert_pattern.finditer(content)

            for match in insert_statements:
                found_inserts = True
                table_name = match.group(1).strip('`"\' ')
                columns_str = match.group(2)  # Может быть None если нет явного указания колонок
                values_section = match.group(3)

                # Парсим колонки если они есть
                columns = self._parse_columns(columns_str) if columns_str else None

                # Извлекаем все строки VALUES
                values_matches = self.values_pattern.finditer(values_section)

                for value_match in values_matches:
                    values_str = value_match.group(1)

                    # Парсим значения
                    values = self._parse_values(values_str)

                    # Создаем запись
                    if columns and len(columns) == len(values):
                        # Если есть колонки, создаем словарь
                        row_data = dict(zip(columns, values))
                    else:
                        # Если нет колонок, просто извлекаем данные из значений
                        row_data = {"raw_values": values}

                    # Извлекаем структурированные данные
                    person_data = self._extract_person_data(row_data, values_str, table_name)

                    if self._is_valid_person(person_data):
                        yield person_data

            # Fallback: если INSERT не найден, пробуем парсить как голые строки данных
            if not found_inserts:
                logger.info(f"INSERT запросы не найдены в {file_path}, пробуем парсить как голые строки данных")
                async for person_data in self._parse_bare_rows(content, file_path):
                    yield person_data

        except Exception as e:
            logger.error(f"Ошибка парсинга SQL файла {file_path}: {e}", exc_info=True)
            raise

    async def _read_file(self, file_path: Path) -> str:
        """Читает файл с поддержкой различных кодировок"""
        encodings = ['utf-8', 'windows-1251', 'cp1251', 'latin-1']

        for encoding in encodings:
            try:
                with open(file_path, 'r', encoding=encoding, errors='replace') as f:
                    content = f.read()
                logger.info(f"Успешно прочитан файл с кодировкой {encoding}")
                return content
            except Exception as e:
                logger.debug(f"Не удалось прочитать с кодировкой {encoding}: {e}")
                continue

        # Последняя попытка с игнорированием ошибок
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            return f.read()

    async def _parse_bare_rows(self, content: str, file_path: Path) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Парсит файл с голыми строками данных без INSERT INTO.
        Формат строк:
          id4000020, 'Юличка', '', 'Дьяченко', 'Слесаренко', 'email@mail.ru', 123, 'Моздок', ...);
          или без скобок/точки с запятой
        """
        table_name = Path(file_path).stem  # имя файла как имя таблицы
        row_count = 0

        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue

            # Убираем завершающие );  или )  или ;
            cleaned = line.rstrip()
            if cleaned.endswith(');'):
                cleaned = cleaned[:-2].rstrip()
            elif cleaned.endswith(')'):
                cleaned = cleaned[:-1].rstrip()
            elif cleaned.endswith(';'):
                cleaned = cleaned[:-1].rstrip()

            # Пропускаем строки SQL-команд и комментарии
            upper = cleaned.upper().lstrip()
            if upper.startswith(('INSERT', 'CREATE', 'DROP', 'ALTER', 'UPDATE', 'DELETE', 'SELECT', '--', '/*', 'SET ', 'USE ')):
                continue

            # Строка должна содержать хотя бы 2 запятые (минимум 3 поля)
            if cleaned.count(',') < 2:
                continue

            # Парсим значения
            values = self._parse_values(cleaned)

            if len(values) < 3:
                continue

            row_data = {"raw_values": values}
            person_data = self._extract_person_data(row_data, cleaned, table_name)

            if self._is_valid_person(person_data):
                row_count += 1
                yield person_data

        if row_count > 0:
            logger.info(f"Извлечено {row_count} записей из голых строк данных в {file_path}")
        else:
            logger.warning(f"Не удалось извлечь записи из {file_path}")

    def _parse_columns(self, columns_str: str) -> List[str]:
        """Парсит список колонок из INSERT INTO table (col1, col2, ...)"""
        if not columns_str:
            return []

        # Удаляем кавычки и разбиваем по запятым
        columns = [
            col.strip().strip('`"\' ').lower()
            for col in columns_str.split(',')
        ]
        return columns

    def _parse_values(self, values_str: str) -> List[str]:
        """
        Парсит значения из строки VALUES.
        Учитывает строки в кавычках, числа, NULL и т.д.
        """
        values = []
        current_value = ""
        in_quotes = False
        quote_char = None
        escaped = False

        for char in values_str:
            if escaped:
                current_value += char
                escaped = False
                continue

            if char == '\\':
                escaped = True
                continue

            if char in ('"', "'") and not in_quotes:
                in_quotes = True
                quote_char = char
                continue
            elif char == quote_char and in_quotes:
                in_quotes = False
                quote_char = None
                continue

            if char == ',' and not in_quotes:
                values.append(current_value.strip())
                current_value = ""
                continue

            current_value += char

        # Добавляем последнее значение
        if current_value.strip():
            values.append(current_value.strip())

        # Нормализуем значения
        normalized_values = []
        for val in values:
            val = val.strip()
            if val.upper() == 'NULL':
                normalized_values.append(None)
            else:
                normalized_values.append(val)

        return normalized_values

    def _extract_person_data(
        self,
        row_data: Dict[str, Any],
        raw_values: str,
        table_name: str
    ) -> Dict[str, Any]:
        """
        Извлекает данные о человеке из строки SQL.

        Пытается найти:
        - Email
        - Телефон
        - ФИО (имя, фамилия, отчество)
        - Возраст
        - Пол
        - Дополнительные данные
        """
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
        additional_data: Dict[str, Any] = {}

        # Сначала пытаемся извлечь из структурированных данных (если есть колонки)
        for key, value in row_data.items():
            if value is None or (isinstance(value, str) and not value.strip()):
                continue

            key_lower = key.lower()

            # Определяем тип данных по имени колонки
            if key_lower in ['email', 'e-mail', 'mail', 'эл.почта', 'почта']:
                person_data['email'] = self.validator.validate_email(value)
            elif key_lower in ['phone', 'tel', 'telephone', 'телефон', 'тел']:
                person_data['phone'] = self.validator.validate_phone(value)
            elif key_lower in ['first_name', 'firstname', 'имя', 'name']:
                person_data['first_name'] = self._clean_string(value)
            elif key_lower in ['last_name', 'lastname', 'surname', 'фамилия']:
                person_data['last_name'] = self._clean_string(value)
            elif key_lower in ['middle_name', 'middlename', 'patronymic', 'отчество', 'fathername']:
                person_data['middle_name'] = self._clean_string(value)
            elif key_lower in ['age', 'возраст']:
                person_data['age'] = self.validator.validate_age(value)
            elif key_lower in ['gender', 'sex', 'пол']:
                person_data['gender'] = self.validator.validate_gender(value)
            elif key_lower in ['snils', 'снилс']:
                person_data['snils'] = self.validator.validate_snils(value)
            elif key_lower in ['ipn', 'inn', 'ипн', 'инн']:
                person_data['ipn'] = self.validator.validate_ipn(value)
            elif key_lower in ['birthday', 'birth_date', 'дата_рождения', 'рождения', 'birthdate']:
                person_data['birthday'] = self.validator.validate_birthday(value)
            elif key_lower in ['address', 'адрес', 'местожительство']:
                person_data['address'] = self._clean_string(value)
            elif key_lower in ['license_plate', 'grz', 'госномер', 'гос_номер', 'рег_номер',
                                'regnum', 'plate', 'номер_авто', 'номер_тс']:
                person_data['license_plate'] = self.validator.validate_license_plate(value)
            elif key_lower in ['vin', 'вин', 'vin_код', 'вин_код']:
                person_data['vin'] = self.validator.validate_vin(value)
            elif key_lower in ['full_name', 'fullname', 'фио', 'полное_имя', 'pib']:
                # Разбираем полное имя
                parsed_name = self._parse_full_name(value)
                for name_key in ['last_name', 'first_name', 'middle_name']:
                    if person_data[name_key] is None:
                        person_data[name_key] = parsed_name.get(name_key)
            else:
                # Дополнительные данные
                additional_data[key] = str(value)

        # Теперь пытаемся извлечь из raw значений (если что-то не нашлось)
        self._extract_from_raw_text(raw_values, person_data, additional_data)

        # Извлекаем email из дополнительных полей, если основное поле пусто
        if person_data.get("email") is None and additional_data:
            extracted_email = self.validator.extract_email_from_dict(additional_data)
            if extracted_email:
                person_data["email"] = extracted_email
                logger.debug(f"Extracted email from additional_data: {extracted_email}")

        # Добавляем дополнительные данные
        if additional_data:
            person_data['additional_data'] = additional_data

        # Добавляем информацию об источнике
        if 'additional_data' not in person_data:
            person_data['additional_data'] = {}
        person_data['additional_data']['source_table'] = table_name
        person_data['additional_data']['source_type'] = 'sql_import'

        return person_data

    def _extract_from_raw_text(
        self,
        text: str,
        person_data: Dict[str, Any],
        additional_data: Dict[str, Any]
    ) -> None:
        """Извлекает данные из сырого текста используя регулярные выражения"""

        # Email
        if not person_data.get('email'):
            email_match = self.email_pattern.search(text)
            if email_match:
                person_data['email'] = self.validator.validate_email(email_match.group(1))

        # Телефон
        if not person_data.get('phone'):
            phone_match = self.phone_pattern.search(text)
            if phone_match:
                person_data['phone'] = self.validator.validate_phone(phone_match.group(1))

        # ФИО (русские имена)
        if not all([person_data.get('first_name'), person_data.get('last_name')]):
            name_matches = self.name_pattern.findall(text)
            if name_matches:
                for name_match in name_matches:
                    parsed = self._parse_full_name(name_match)
                    if not person_data.get('last_name'):
                        person_data['last_name'] = parsed.get('last_name')
                    if not person_data.get('first_name'):
                        person_data['first_name'] = parsed.get('first_name')
                    if not person_data.get('middle_name'):
                        person_data['middle_name'] = parsed.get('middle_name')
                    if person_data.get('last_name') and person_data.get('first_name'):
                        break

        # Возраст
        if not person_data.get('age'):
            age_match = self.age_pattern.search(text)
            if age_match:
                person_data['age'] = self.validator.validate_age(age_match.group(1))

        # Пол
        if not person_data.get('gender'):
            gender_match = self.gender_pattern.search(text)
            if gender_match:
                person_data['gender'] = self.validator.validate_gender(gender_match.group(1))

        # VIN
        if not person_data.get('vin'):
            vin_match = self.vin_pattern.search(text.upper())
            if vin_match:
                vin = self.validator.validate_vin(vin_match.group(0))
                if vin:
                    person_data['vin'] = vin

        # Гос. номер автомобиля
        if not person_data.get('license_plate'):
            plate_match = self.plate_pattern.search(text)
            if plate_match:
                plate = self.validator.validate_license_plate(plate_match.group(0))
                if plate:
                    person_data['license_plate'] = plate

    def _parse_full_name(self, full_name: str) -> Dict[str, Optional[str]]:
        """
        Парсит полное имя (ФИО) на составляющие.
        Формат: Фамилия Имя Отчество
        """
        if not full_name:
            return {"last_name": None, "first_name": None, "middle_name": None}

        # Очищаем строку
        cleaned = self._clean_string(full_name)
        # Убираем лишние знаки препинания
        cleaned = re.sub(r"[,.;]", " ", cleaned).strip()
        # Разбиваем по пробелам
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

    def _clean_string(self, value: Any) -> Optional[str]:
        """Очищает строку от кавычек и лишних пробелов"""
        if value is None:
            return None

        value_str = str(value).strip().strip('"\'')
        return value_str if value_str else None

    def _is_valid_person(self, person_data: Dict[str, Optional[Any]]) -> bool:
        """
        Проверяет, является ли запись валидной для сохранения.
        Требуется хотя бы одно идентифицирующее поле.
        """
        key_fields = ["first_name", "last_name", "email", "phone", "snils", "ipn", "license_plate", "vin"]
        return any(
            person_data.get(k) is not None
            for k in key_fields
        )
