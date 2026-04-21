"""
Dynamic Entity Builder

Создает "псевдо entity" из записей parsed_files на лету.
Группирует записи по phone/email и объединяет данные как в настоящем entity.
"""
import logging
import re
from typing import List, Dict, Any, Set, Optional
from collections import defaultdict
from date_formatter import format_dates_in_response
from utils.age_calculator import calculate_age_from_birthday

# Compiled validators for entity field values
_EMAIL_RE = re.compile(r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$')
_MOSTLY_DIGITS_RE = re.compile(r'[a-zA-Zа-яёА-ЯЁ]')


def _is_valid_email(value: str) -> bool:
    """Basic email validation — reject multi-email blobs and obviously bad values."""
    if not value or len(value) > 150:
        return False
    # If string contains multiple @ signs it's a concatenated blob
    if value.count('@') != 1:
        return False
    return bool(_EMAIL_RE.match(value.strip()))


def _is_valid_address(value: str) -> bool:
    """Reject addresses that are too short, empty, or clearly not an address."""
    if not value:
        return False
    s = str(value).strip()
    # Must have at least 5 characters
    if len(s) < 5:
        return False
    # Reject if it looks like a phone or pure digits
    if re.match(r'^[\d\s\+\-\(\)]+$', s):
        return False
    return True

logger = logging.getLogger(__name__)


class DynamicEntityBuilder:
    """
    Строит динамические entities из parsed_files записей.

    Логика:
    1. Группирует записи по уникальным идентификаторам (phone, email, snils, ipn)
    2. Объединяет данные (как в entity_extractor)
    3. Возвращает в формате entity
    """

    @staticmethod
    def _normalize_phone_key(phone: str) -> str:
        """Normalize phone for use as grouping key (E.164-like)."""
        digits_only = re.sub(r'\D', '', phone)
        if digits_only.startswith('8') and len(digits_only) == 11:
            return '+7' + digits_only[1:]
        if digits_only.startswith('7') and len(digits_only) == 11:
            return '+' + digits_only
        if len(digits_only) == 10:
            return '+7' + digits_only
        return phone  # leave unknown formats as-is

    # Ключи для поиска телефонов в additional_data
    PHONE_KEYS_IN_ADDITIONAL_DATA = [
        "Телефон", "phone", "PHONE", "Phone", "tel", "TEL", "Tel",
        "mobile", "Mobile", "MOBILE", "телефон", "моб", "Моб"
    ]

    # Ключи для поиска email в additional_data
    EMAIL_KEYS_IN_ADDITIONAL_DATA = [
        "Майл", "email", "Email", "EMAIL", "e-mail", "E-mail", "E-Mail",
        "почта", "Почта", "mail", "Mail", "MAIL", "эл.почта", "Эл.почта"
    ]

    # Ключи для поиска адресов в additional_data
    ADDRESS_KEYS_IN_ADDITIONAL_DATA = [
        "Адрес", "address", "Address", "ADDRESS",
        "адрес регистрации", "Адрес регистрации", "registration_address",
        "адрес проживания", "Адрес проживания", "living_address",
        "домашний адрес", "Домашний адрес", "home_address",
        "адрес прописки", "Адрес прописки",
        "фактический адрес", "Фактический адрес",
        "юридический адрес", "Юридический адрес",
        "рабочий адрес", "Рабочий адрес", "work_address",
    ]

    # Ключи для поиска VIN в additional_data
    VIN_KEYS_IN_ADDITIONAL_DATA = [
        "vin", "VIN", "Vin", "вин", "ВИН",
        "vin_code", "vin_номер", "идентификационный номер автомобиля",
    ]

    # Ключи для поиска гос. номера в additional_data
    LICENSE_PLATE_KEYS_IN_ADDITIONAL_DATA = [
        "license_plate", "license plate", "госномер", "гос_номер", "гос. номер",
        "регномер", "рег. номер", "регистрационный номер", "номер автомобиля",
        "автономер", "auto_number", "car_number",
    ]

    @staticmethod
    def build_dynamic_entities(
        parsed_records: List[Dict[str, Any]],
        group_by_field: str = None,
        files_metadata: Dict[str, Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        """
        Преобразует список записей из parsed_files в динамические entities.

        Использует union-find (связные компоненты): две записи объединяются в один
        entity если у них совпадает хотя бы один идентификатор (email ИЛИ phone ИЛИ
        snils ИЛИ ipn). Это корректно обрабатывает случаи:
        - A(email=X, phone=1) + B(email=Y, phone=1) → один entity (общий телефон)
        - A(email=X, phone=1) + C(email=X, phone=2) → один entity (общий email)
        - A + B + C → всё один entity (A-B по телефону, A-C по email)

        group_by_field сохранён для обратной совместимости, но не используется —
        union-find покрывает все случаи.
        """
        if not parsed_records:
            return []

        sources = []
        for record in parsed_records:
            source = record.get('_source', record)
            doc_id = record.get('_id')
            if doc_id:
                source['_doc_id'] = doc_id
            sources.append(source)

        n = len(sources)

        # Union-Find
        parent = list(range(n))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(x: int, y: int) -> None:
            px, py = find(x), find(y)
            if px != py:
                parent[px] = py

        # Индексы: значение идентификатора → список индексов записей
        email_idx: Dict[str, List[int]] = defaultdict(list)
        phone_idx: Dict[str, List[int]] = defaultdict(list)
        snils_idx: Dict[str, List[int]] = defaultdict(list)
        ipn_idx: Dict[str, List[int]] = defaultdict(list)
        linking_idx: Dict[str, List[int]] = defaultdict(list)

        for i, src in enumerate(sources):
            # Top-level fields
            if src.get('email'):
                email_idx[str(src['email']).lower().strip()].append(i)
            if src.get('phone'):
                norm = DynamicEntityBuilder._normalize_phone_key(str(src['phone']))
                phone_idx[norm].append(i)
            if src.get('snils'):
                snils_idx[str(src['snils'])].append(i)
            if src.get('ipn'):
                ipn_idx[str(src['ipn'])].append(i)

            # linking_ids: массив "column_name:value" — группировка по совпадающим значениям
            for lid_entry in (src.get('linking_ids') or []):
                if lid_entry and str(lid_entry).strip():
                    linking_idx[str(lid_entry).strip()].append(i)

            # additional_data: извлекаем телефоны и email для группировки
            # (поле не индексировано в OpenSearch, но доступно в _source)
            additional = src.get('additional_data', {})
            if isinstance(additional, dict):
                for key in DynamicEntityBuilder.PHONE_KEYS_IN_ADDITIONAL_DATA:
                    if key in additional:
                        val = additional[key]
                        if isinstance(val, dict):
                            val = val.get("value")
                        if val:
                            norm = DynamicEntityBuilder._normalize_phone_key(str(val))
                            phone_idx[norm].append(i)
                for key in DynamicEntityBuilder.EMAIL_KEYS_IN_ADDITIONAL_DATA:
                    if key in additional:
                        val = additional[key]
                        if isinstance(val, dict):
                            val = val.get("value")
                        if val and _is_valid_email(str(val)):
                            email_idx[str(val).lower().strip()].append(i)

        # Объединяем записи, у которых совпадает идентификатор
        for idx_map in (email_idx, phone_idx, snils_idx, ipn_idx, linking_idx):
            for indices in idx_map.values():
                for j in range(1, len(indices)):
                    union(indices[0], indices[j])

        # Группируем по корню компоненты
        components: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        for i, src in enumerate(sources):
            components[find(i)].append(src)

        dynamic_entities = []
        for records in components.values():
            entity = DynamicEntityBuilder._merge_records_to_entity(records, files_metadata=files_metadata)
            dynamic_entities.append(entity)

        logger.info(f"Built {len(dynamic_entities)} dynamic entities from {len(parsed_records)} records (union-find)")
        return dynamic_entities

    @staticmethod
    def _merge_records_to_entity(records: List[Dict[str, Any]], files_metadata: Dict[str, Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Объединяет несколько записей в один динамический entity.

        Args:
            records: Список записей с одинаковым идентификатором
            files_metadata: Метаданные файлов (raw_file_id -> {file_name, file_description, display_name})

        Returns:
            Динамический entity в формате индекса entities
        """
        # Собираем уникальные значения
        emails: Set[str] = set()
        phones: Set[str] = set()
        snils_list: Set[str] = set()
        ipn_list: Set[str] = set()
        driver_licenses_list: Set[str] = set()
        birthdays: Set[str] = set()
        addresses: Set[str] = set()
        cities: Set[str] = set()
        vins_list: Set[str] = set()
        license_plates_list: Set[str] = set()
        source_files: List[Dict[str, Any]] = []

        # Базовые поля (берем первое непустое значение)
        first_name = None
        last_name = None
        middle_name = None
        gender = None
        additional_data = {}

        for record in records:
            # Собираем массивы — валидация отсекает мусор, лимитов нет
            email_val = record.get('email')
            if email_val and _is_valid_email(str(email_val)):
                emails.add(str(email_val).strip().lower())

            phone_val = record.get('phone')
            if phone_val:
                phones.add(str(phone_val))

            if record.get('snils'):
                snils_list.add(record['snils'])
            if record.get('ipn'):
                ipn_list.add(record['ipn'])
            if record.get('driver_license'):
                driver_licenses_list.add(record['driver_license'])
            if record.get('birthday'):
                birthdays.add(str(record['birthday']))

            addr_val = record.get('address')
            if addr_val and _is_valid_address(str(addr_val)):
                addresses.add(str(addr_val))

            if record.get('city'):
                cities.add(record['city'])
            if record.get('vin'):
                vins_list.add(str(record['vin']).strip().upper())
            if record.get('license_plate'):
                license_plates_list.add(str(record['license_plate']).strip().upper())

            # Извлекаем телефоны и email из additional_data
            record_additional_data = record.get('additional_data', {})

            for key in DynamicEntityBuilder.PHONE_KEYS_IN_ADDITIONAL_DATA:
                if key in record_additional_data:
                    value = record_additional_data[key]
                    if isinstance(value, dict):
                        value = value.get("value")
                    if value:
                        phones.add(str(value))

            for key in DynamicEntityBuilder.EMAIL_KEYS_IN_ADDITIONAL_DATA:
                if key in record_additional_data:
                    value = record_additional_data[key]
                    if isinstance(value, dict):
                        value = value.get("value")
                    if value and _is_valid_email(str(value)):
                        emails.add(str(value).strip().lower())

            for key in DynamicEntityBuilder.ADDRESS_KEYS_IN_ADDITIONAL_DATA:
                if key in record_additional_data:
                    value = record_additional_data[key]
                    if isinstance(value, dict):
                        value = value.get("value")
                    if value and _is_valid_address(str(value)):
                        addresses.add(str(value))

            for key in DynamicEntityBuilder.VIN_KEYS_IN_ADDITIONAL_DATA:
                if key in record_additional_data:
                    value = record_additional_data[key]
                    if isinstance(value, dict):
                        value = value.get("value")
                    if value:
                        vins_list.add(str(value).strip().upper())

            for key in DynamicEntityBuilder.LICENSE_PLATE_KEYS_IN_ADDITIONAL_DATA:
                if key in record_additional_data:
                    value = record_additional_data[key]
                    if isinstance(value, dict):
                        value = value.get("value")
                    if value:
                        license_plates_list.add(str(value).strip().upper())

            # Базовые поля (первое непустое)
            if not first_name and record.get('first_name'):
                first_name = record['first_name'].strip().title()
            if not last_name and record.get('last_name'):
                last_name = record['last_name'].strip().title()
            if not middle_name and record.get('middle_name'):
                middle_name = record['middle_name'].strip().title()
            # age is always calculated from birthdays below, skip stored value
            if not gender and record.get('gender'):
                gender = record['gender']

            # Additional data (merge с трекингом источника)
            if record.get('additional_data'):
                raw_file_id = record.get('raw_file_id', 'unknown')
                for key, value in record['additional_data'].items():
                    # Формат: {field_name: {"value": value, "source": raw_file_id}}
                    if key not in additional_data:
                        additional_data[key] = {
                            "value": value,
                            "sources": [raw_file_id]
                        }
                    else:
                        # Если поле уже есть, добавляем источник
                        if raw_file_id not in additional_data[key]["sources"]:
                            additional_data[key]["sources"].append(raw_file_id)

            # Source tracking with file metadata
            raw_file_id = record.get('raw_file_id')
            file_info = files_metadata.get(raw_file_id, {}) if files_metadata else {}

            # Fallback: если запись в raw_files удалена, берём file_name из самого документа
            doc_file_name = record.get('file_name')
            file_name = file_info.get('file_name') or doc_file_name or 'unknown'
            display_name = file_info.get('display_name') or file_info.get('file_name') or doc_file_name or 'unknown'

            # Build per-source fields (main mapped fields + additional_data)
            per_source_fields = {}
            for field in ['email', 'phone', 'first_name', 'last_name', 'middle_name',
                          'birthday', 'address', 'city', 'snils', 'ipn', 'driver_license', 'gender',
                          'vin', 'license_plate']:
                val = record.get(field)
                if val:
                    per_source_fields[field] = val
            per_source_fields.update(record.get('additional_data', {}))

            source_files.append({
                'raw_file_id': raw_file_id,
                'doc_id': record.get('_doc_id'),
                'file_name': file_name,
                'file_description': file_info.get('file_description'),
                'display_name': display_name,
                'file_group': file_info.get('file_group'),
                'upload_date': None,
                'row_number': None,
                'additional_data': per_source_fields
            })

        # Используем OpenSearch _id первой записи как entity_id
        # Это гарантирует что entity_id можно найти через search_by_person_id
        doc_ids = [r.get('_doc_id') for r in records if r.get('_doc_id')]
        if doc_ids:
            entity_id = doc_ids[0]
        else:
            # Fallback: генерируем детерминированный ID
            import hashlib
            entity_id_base = (
                list(phones)[0] if phones else
                list(emails)[0] if emails else
                list(snils_list)[0] if snils_list else
                list(ipn_list)[0] if ipn_list else
                f"{last_name}_{first_name}"
            )
            entity_id = f"dynamic_{hashlib.sha1(entity_id_base.encode()).hexdigest()[:12]}"

        # Собираем динамический entity
        dynamic_entity = {
            'entity_id': entity_id,
            'entity_type': 'person',
            'first_name': first_name,
            'last_name': last_name,
            'middle_name': middle_name,
            'age': DynamicEntityBuilder._calculate_age_from_birthdays(birthdays),
            'gender': gender,
            'emails': sorted(list(emails)),
            'phones': sorted(list(phones)),
            'snils': sorted(list(snils_list)),
            'ipn': sorted(list(ipn_list)),
            'driver_licenses': sorted(list(driver_licenses_list)),
            'birthdays': sorted(list(birthdays)),
            'addresses': sorted(list(addresses)),
            'cities': sorted(list(cities)),
            'vins': sorted(list(vins_list)),
            'license_plates': sorted(list(license_plates_list)),
            'additional_data': additional_data,
            'source_files': source_files,
            'total_sources': len(records),
            'is_dynamic_entity': True,  # Флаг что это не из индекса entities
            'first_seen': None,
            'last_updated': None
        }

        # Format dates before returning
        return format_dates_in_response(dynamic_entity)

    @staticmethod
    def merge_connected_entities(entities: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Объединяет сущности, делящие любой сильный идентификатор (phone / email / snils / ipn),
        через union-find.

        Например, если поиск по телефону создал entity_A (с email) и entity_B (без email,
        но с тем же телефоном что и в entity_A) — они будут объединены в одну сущность.

        Args:
            entities: Список dynamic entities (результат build_dynamic_entities)

        Returns:
            Список объединённых entities — все «связанные» компоненты слиты в одну сущность
        """
        n = len(entities)
        if n <= 1:
            return entities

        parent = list(range(n))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(x: int, y: int) -> None:
            parent[find(x)] = find(y)

        # Строим индексы идентификатор → индексы сущностей
        phone_idx: Dict[str, List[int]] = defaultdict(list)
        email_idx: Dict[str, List[int]] = defaultdict(list)
        snils_idx: Dict[str, List[int]] = defaultdict(list)
        ipn_idx: Dict[str, List[int]] = defaultdict(list)

        for i, entity in enumerate(entities):
            for ph in entity.get('phones', []):
                phone_idx[ph].append(i)
            for em in entity.get('emails', []):
                email_idx[em.lower()].append(i)
            for sn in entity.get('snils', []):
                snils_idx[sn].append(i)
            for ip in entity.get('ipn', []):
                ipn_idx[ip].append(i)

        for indices in phone_idx.values():
            for j in range(1, len(indices)):
                union(indices[0], indices[j])
        for indices in email_idx.values():
            for j in range(1, len(indices)):
                union(indices[0], indices[j])
        for indices in snils_idx.values():
            for j in range(1, len(indices)):
                union(indices[0], indices[j])
        for indices in ipn_idx.values():
            for j in range(1, len(indices)):
                union(indices[0], indices[j])

        # Группируем по компонентам
        components: Dict[int, List[int]] = defaultdict(list)
        for i in range(n):
            components[find(i)].append(i)

        if len(components) == n:
            return entities  # ничего не слилось

        merged: List[Dict[str, Any]] = []
        for root, indices in components.items():
            if len(indices) == 1:
                merged.append(entities[indices[0]])
            else:
                merged.append(DynamicEntityBuilder._merge_entity_dicts([entities[i] for i in indices]))

        logger.info(f"[MERGE] {n} entities → {len(merged)} after union-find merge")
        return merged

    @staticmethod
    def _merge_entity_dicts(entities: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Сливает несколько уже-построенных dynamic entities в одну.
        Используется в merge_connected_entities.
        """
        emails: Set[str] = set()
        phones: Set[str] = set()
        snils_set: Set[str] = set()
        ipn_set: Set[str] = set()
        driver_licenses: Set[str] = set()
        birthdays: Set[str] = set()
        addresses: Set[str] = set()
        cities: Set[str] = set()
        tg_usernames: Set[str] = set()
        vins: Set[str] = set()
        plates: Set[str] = set()

        first_name = None
        last_name = None
        middle_name = None
        gender = None
        additional_data: Dict[str, Any] = {}
        source_files: List[Dict[str, Any]] = []

        for entity in entities:
            emails.update(entity.get('emails') or [])
            phones.update(entity.get('phones') or [])
            snils_set.update(entity.get('snils') or [])
            ipn_set.update(entity.get('ipn') or [])
            driver_licenses.update(entity.get('driver_licenses') or [])
            birthdays.update(entity.get('birthdays') or [])
            addresses.update(a for a in (entity.get('addresses') or []) if _is_valid_address(a))
            cities.update(entity.get('cities') or [])
            tg_usernames.update(entity.get('telegram_usernames') or [])
            vins.update(entity.get('vins') or [])
            plates.update(entity.get('license_plates') or [])
            source_files.extend(entity.get('source_files') or [])

            if not first_name and entity.get('first_name'):
                first_name = entity['first_name']
            if not last_name and entity.get('last_name'):
                last_name = entity['last_name']
            if not middle_name and entity.get('middle_name'):
                middle_name = entity['middle_name']
            if not gender and entity.get('gender'):
                gender = entity['gender']

            for key, val in (entity.get('additional_data') or {}).items():
                if key not in additional_data:
                    additional_data[key] = val

        # entity_id: берём первый
        entity_id = entities[0].get('entity_id', 'dynamic_merged')

        result = {
            'entity_id': entity_id,
            'entity_type': 'person',
            'first_name': first_name,
            'last_name': last_name,
            'middle_name': middle_name,
            'age': DynamicEntityBuilder._calculate_age_from_birthdays(birthdays),
            'gender': gender,
            'emails': sorted(emails),
            'phones': sorted(phones),
            'telegram_usernames': sorted(tg_usernames),
            'snils': sorted(snils_set),
            'ipn': sorted(ipn_set),
            'driver_licenses': sorted(driver_licenses),
            'birthdays': sorted(birthdays),
            'addresses': sorted(addresses),
            'cities': sorted(cities),
            'vins': sorted(vins),
            'license_plates': sorted(plates),
            'additional_data': additional_data,
            'source_files': source_files,
            'total_sources': len(source_files),
            'is_dynamic_entity': True,
            'first_seen': None,
            'last_updated': None,
        }
        return format_dates_in_response(result)

    @staticmethod
    def _calculate_age_from_birthdays(birthdays: Set[str]) -> Optional[int]:
        """Calculate age from the first parseable birthday in the set."""
        for birthday in sorted(birthdays):
            age = calculate_age_from_birthday(birthday)
            if age is not None:
                return age
        return None
