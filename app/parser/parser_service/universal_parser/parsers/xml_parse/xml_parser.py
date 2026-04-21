import re
import logging
import asyncio
from pathlib import Path
from typing import AsyncGenerator, Dict, Any, Optional, List, Tuple
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

EMAIL_PATTERN = re.compile(r'[\w\.-]+@[\w\.-]+\.\w+')
PHONE_PATTERN = re.compile(r'[\+\d][\d\(\)\-\s\u2010-\u2015\u2212]{6,}')
SNILS_PATTERN = re.compile(r'\d{3}[-\s]\d{3}[-\s]\d{3}[-\s]\d{2}')
VIN_PATTERN = re.compile(r'\b[A-HJ-NPR-Z0-9]{17}\b')
PLATE_PATTERN = re.compile(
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

# Маппинг имён тегов/атрибутов → тип поля (аналогично column_detector.py)
FIELD_MAP: Dict[str, str] = {
    # Email
    'email': 'email', 'mail': 'email', 'e_mail': 'email', 'e-mail': 'email',
    'почта': 'email', 'мейл': 'email',
    # Phone
    'phone': 'phone', 'tel': 'phone', 'telephone': 'phone', 'mob': 'phone',
    'телефон': 'phone', 'mobile': 'phone', 'мобильный': 'phone', 'моб': 'phone', 'тел': 'phone',
    # Full name
    'fio': 'full_name', 'фио': 'full_name', 'fullname': 'full_name',
    'full_name': 'full_name', 'pib': 'full_name', 'пиб': 'full_name',
    # First name
    'first_name': 'first_name', 'firstname': 'first_name',
    'имя': 'first_name', 'first': 'first_name',
    # 'name' → full_name: чаще содержит "Фамилия Имя", а не только имя
    'name': 'full_name',
    # Last name
    'last_name': 'last_name', 'lastname': 'last_name', 'surname': 'last_name',
    'фамилия': 'last_name', 'last': 'last_name',
    # Middle name
    'middle_name': 'middle_name', 'middlename': 'middle_name',
    'patronymic': 'middle_name', 'patronym': 'middle_name',
    'отчество': 'middle_name', 'middle': 'middle_name',
    # Birthday
    'birthday': 'birthday', 'birthdate': 'birthday', 'birth_date': 'birthday',
    'birth': 'birthday', 'date_of_birth': 'birthday',
    'дата_рождения': 'birthday', 'дата-рождения': 'birthday',
    'датарождения': 'birthday', 'дата_рожд': 'birthday', 'дн_рожд': 'birthday',
    # Address
    'address': 'address', 'addr': 'address', 'адрес': 'address',
    # City
    'city': 'city', 'город': 'city', 'town': 'city',
    # Gender
    'gender': 'gender', 'sex': 'gender', 'пол': 'gender',
    # Age
    'age': 'age', 'возраст': 'age', 'лет': 'age',
    # SNILS
    'snils': 'snils', 'снилс': 'snils',
    # IPN / INN
    'inn': 'ipn', 'инн': 'ipn', 'ipn': 'ipn', 'ипн': 'ipn',
    'tax_id': 'ipn', 'taxid': 'ipn',
    # License plate / гос. номер
    'license_plate': 'license_plate', 'grz': 'license_plate',
    'госномер': 'license_plate', 'гос_номер': 'license_plate',
    'рег_номер': 'license_plate', 'regnum': 'license_plate',
    'plate': 'license_plate', 'номер_авто': 'license_plate',
    'номер_тс': 'license_plate', 'car_number': 'license_plate',
    # VIN
    'vin': 'vin', 'вин': 'vin', 'vin_kod': 'vin', 'vinkod': 'vin',
}


class XMLParser:
    """
    Потоковый парсер XML файлов с персональными данными.

    Поддерживает структуры:
    - Плоские: <root><record><field>val</field></record></root>
    - Атрибуты: <record email="..." phone="..."/>
    - Смешанные: атрибуты + дочерние элементы
    - С namespace: <ns:persons xmlns:ns="..."><ns:person>...</ns:person></ns:persons>
    - Глубоко вложенные (данные рекурсивно разворачиваются в плоский dict)

    Алгоритм:
    1. Сканирует первые 2000 событий iterparse → находит самый частый тег на глубине ≥2
    2. Потоково извлекает все вхождения record-элемента
    3. Разворачивает каждую запись в плоский dict (атрибуты + текст листовых узлов)
    4. Маппит поля на схему person_data по FIELD_MAP
    5. КРИТИЧНО: ищет email/phone/snils по regex во ВСЕХ значениях (fallback)
    6. Валидирует запись (аналогично CSV/Excel парсеру)
    """

    def can_parse(self, filename: str) -> bool:
        return filename.lower().endswith(('.xml', '.xlm'))

    async def parse_file(self, file_path: Path) -> AsyncGenerator[Dict[str, Any], None]:
        """Парсит XML файл, yield-ит записи о персонах"""
        try:
            record_tag = await asyncio.to_thread(self._detect_record_tag, file_path)
            if not record_tag:
                logger.warning(f"XML: не удалось определить record-элемент в {file_path.name}")
                return

            logger.info(f"XML: {file_path.name}, record_tag='{record_tag}'")

            raw_records = await asyncio.to_thread(
                self._stream_records, file_path, record_tag
            )

            total = skipped = 0
            for raw in raw_records:
                total += 1
                person = self._map_to_person(raw)
                self._extract_by_pattern(person, raw)
                if self._is_valid(person):
                    yield person
                else:
                    skipped += 1

            logger.info(
                f"XML: {file_path.name} → {total} записей, пропущено {skipped}, "
                f"отдано {total - skipped}"
            )

        except Exception as exc:
            logger.error(f"XML: ошибка при парсинге {file_path.name}: {exc}", exc_info=True)

    # ──────────────────────────────────────────────────────────────
    # Определение record-элемента
    # ──────────────────────────────────────────────────────────────

    def _detect_record_tag(self, file_path: Path) -> Optional[str]:
        """
        Определяет тег записи (record element).
        Сканирует первые 2000 событий iterparse, находит тег,
        встречающийся чаще всего на глубине ≥2 от корня.
        Глубина 1 = root, глубина 2 = типичный record element.
        """
        depth_counts: Dict[Tuple[str, int], int] = {}
        depth = 0
        MAX_EVENTS = 2000

        try:
            context = ET.iterparse(str(file_path), events=('start', 'end'))
            for i, (event, elem) in enumerate(context):
                if i >= MAX_EVENTS:
                    break
                tag = self._strip_ns(elem.tag)
                if event == 'start':
                    depth += 1
                    key = (tag, depth)
                    depth_counts[key] = depth_counts.get(key, 0) + 1
                else:
                    depth -= 1
                    elem.clear()
        except ET.ParseError:
            pass

        # Ищем наиболее частый тег на глубине ≥2 (хватит и 1 вхождения)
        candidates = {
            (tag, d): cnt
            for (tag, d), cnt in depth_counts.items()
            if d >= 2
        }

        if not candidates:
            return None

        best = max(candidates, key=lambda k: candidates[k])
        return best[0]

    # ──────────────────────────────────────────────────────────────
    # Потоковое извлечение записей
    # ──────────────────────────────────────────────────────────────

    def _stream_records(
        self, file_path: Path, record_tag: str
    ) -> List[Dict[str, str]]:
        """
        Потоково извлекает все record-элементы через iterparse.
        Освобождает память elem.clear() после каждой записи.
        """
        records: List[Dict[str, str]] = []
        try:
            context = ET.iterparse(str(file_path), events=('end',))
            for _event, elem in context:
                if self._strip_ns(elem.tag) == record_tag:
                    flat = self._flatten(elem)
                    if flat:
                        records.append(flat)
                    elem.clear()
        except ET.ParseError as exc:
            logger.warning(f"XML: iterparse ошибка (частичное чтение): {exc}")

        return records

    # ──────────────────────────────────────────────────────────────
    # Разворачивание XML-элемента в плоский dict
    # ──────────────────────────────────────────────────────────────

    def _flatten(self, elem: ET.Element) -> Dict[str, str]:
        """
        Разворачивает record-элемент в плоский dict {field_name: value}.
        Обрабатывает: атрибуты самого элемента + рекурсивно дочерние элементы.
        При коллизии ключей добавляет суффикс _2, _3 и т.д.
        """
        result: Dict[str, str] = {}

        # Атрибуты record-элемента
        for attr, val in elem.attrib.items():
            key = self._strip_ns(attr).lower()
            val = val.strip()
            if val:
                result[self._unique_key(key, result)] = val

        # Рекурсивный обход дочерних элементов
        self._walk(elem, result)
        return result

    def _walk(self, parent: ET.Element, result: Dict[str, str]) -> None:
        """Рекурсивно собирает данные из дочерних элементов"""
        for child in parent:
            tag = self._strip_ns(child.tag).lower()
            children = list(child)

            # Атрибуты дочернего элемента
            for attr, val in child.attrib.items():
                attr_key = self._strip_ns(attr).lower()
                val = val.strip()
                if val:
                    result[self._unique_key(attr_key, result)] = val

            if not children:
                # Листовой узел — берём текст
                text = child.text
                if text and text.strip():
                    result[self._unique_key(tag, result)] = text.strip()
            else:
                # Контейнер — рекурсивно обрабатываем детей
                self._walk(child, result)

    @staticmethod
    def _unique_key(key: str, result: Dict[str, str]) -> str:
        """Возвращает уникальный ключ (добавляет суффикс _2, _3... при коллизии)"""
        if key not in result:
            return key
        i = 2
        while f"{key}_{i}" in result:
            i += 1
        return f"{key}_{i}"

    # ──────────────────────────────────────────────────────────────
    # Маппинг в схему person_data
    # ──────────────────────────────────────────────────────────────

    def _map_to_person(self, raw: Dict[str, str]) -> Dict[str, Any]:
        """Маппинг плоского dict в стандартную схему person_data"""
        person: Dict[str, Any] = {
            "first_name": None, "last_name": None, "middle_name": None,
            "email": None, "phone": None, "snils": None, "ipn": None,
            "birthday": None, "age": None, "gender": None,
            "address": None, "city": None,
            "license_plate": None, "vin": None,
            "additional_data": {},
        }

        for key, value in raw.items():
            if not value:
                continue
            # Убираем числовые суффиксы для детекции: name_2 → name
            base_key = re.sub(r'_\d+$', '', key)
            ftype = self._field_type(base_key)

            if ftype == 'full_name':
                parts = self._split_fio(value)
                person["last_name"] = person["last_name"] or parts.get("last_name")
                person["first_name"] = person["first_name"] or parts.get("first_name")
                person["middle_name"] = person["middle_name"] or parts.get("middle_name")
            elif ftype == 'email':
                person["email"] = person["email"] or self._clean_email(value)
            elif ftype == 'phone':
                person["phone"] = person["phone"] or self._clean_phone(value)
            elif ftype == 'license_plate':
                person["license_plate"] = person["license_plate"] or value
            elif ftype == 'vin':
                person["vin"] = person["vin"] or value
            elif ftype in (
                'first_name', 'last_name', 'middle_name',
                'birthday', 'address', 'city', 'gender', 'snils', 'ipn',
            ):
                person[ftype] = person[ftype] or value
            elif ftype == 'age':
                if person["age"] is None:
                    try:
                        person["age"] = int(value)
                    except ValueError:
                        person["additional_data"][key] = value
            else:
                person["additional_data"][key] = value

        if not person["additional_data"]:
            person["additional_data"] = None

        return person

    # ──────────────────────────────────────────────────────────────
    # Критичный поиск идентификаторов по паттернам (fallback)
    # ──────────────────────────────────────────────────────────────

    def _extract_by_pattern(self, person: Dict[str, Any], raw: Dict[str, str]) -> None:
        """
        КРИТИЧНО: ищем email/phone/snils по regex во ВСЕХ значениях записи.
        Гарантирует создание entity даже если field mapping не сработал
        (аналогично csv_parser.py и excel_parser.py).
        """
        for key, value in raw.items():
            if not value:
                continue
            s = str(value).strip()

            if not person.get("email"):
                m = EMAIL_PATTERN.search(s)
                if m:
                    cleaned = self._clean_email(m.group(0))
                    if cleaned:
                        person["email"] = cleaned
                        logger.debug(f"XML: найден email в поле '{key}' по паттерну")

            if not person.get("phone"):
                m = PHONE_PATTERN.search(s)
                if m:
                    candidate = m.group(0).strip()
                    if len(re.sub(r'\D', '', candidate)) >= 7:
                        person["phone"] = candidate
                        logger.debug(f"XML: найден phone в поле '{key}' по паттерну")

            if not person.get("snils"):
                m = SNILS_PATTERN.search(s)
                if m:
                    person["snils"] = m.group(0)
                    logger.debug(f"XML: найден snils в поле '{key}' по паттерну")

            if not person.get("vin"):
                m = VIN_PATTERN.search(s.upper())
                if m:
                    person["vin"] = m.group(0)
                    logger.debug(f"XML: найден vin в поле '{key}' по паттерну")

            if not person.get("license_plate"):
                m = PLATE_PATTERN.search(s)
                if m:
                    person["license_plate"] = m.group(0)
                    logger.debug(f"XML: найден license_plate в поле '{key}' по паттерну")

    # ──────────────────────────────────────────────────────────────
    # Вспомогательные методы
    # ──────────────────────────────────────────────────────────────

    def _field_type(self, key: str) -> str:
        """Определяет тип поля по имени тега/атрибута"""
        normalized = key.lower().strip().replace('-', '_').replace(' ', '_')
        if normalized in FIELD_MAP:
            return FIELD_MAP[normalized]
        for kw, ftype in FIELD_MAP.items():
            if kw in normalized:
                return ftype
        return 'additional'

    @staticmethod
    def _split_fio(value: str) -> Dict[str, Optional[str]]:
        """Разбивает ФИО на компоненты"""
        parts = value.strip().split()
        out: Dict[str, Optional[str]] = {
            "last_name": None, "first_name": None, "middle_name": None,
        }
        if len(parts) == 1:
            out["last_name"] = parts[0]
        elif len(parts) == 2:
            out["last_name"], out["first_name"] = parts[0], parts[1]
        elif len(parts) >= 3:
            out["last_name"] = parts[0]
            out["first_name"] = parts[1]
            out["middle_name"] = " ".join(parts[2:])
        return out

    @staticmethod
    def _clean_email(value: str) -> Optional[str]:
        value = value.strip().lower()
        if EMAIL_PATTERN.match(value) and '.' in value.split('@')[-1]:
            return value
        return None

    @staticmethod
    def _clean_phone(value: str) -> Optional[str]:
        digits = re.sub(r'\D', '', value)
        return value.strip() if len(digits) >= 7 else None

    @staticmethod
    def _is_valid(person: Dict[str, Any]) -> bool:
        """Валидация записи — аналогично CSV/Excel парсеру"""
        key_fields = ["first_name", "last_name", "email", "phone", "snils", "ipn", "license_plate", "vin"]
        if any(person.get(k) for k in key_fields):
            return True
        all_fields = [
            "first_name", "last_name", "middle_name", "email", "phone",
            "snils", "ipn", "birthday", "age", "gender", "address", "city",
            "license_plate", "vin",
        ]
        return sum(1 for k in all_fields if person.get(k)) >= 2

    @staticmethod
    def _strip_ns(tag: str) -> str:
        """Убирает XML namespace: {http://...}tagname → tagname"""
        return tag.split('}', 1)[1] if tag.startswith('{') else tag
