"""
Хелпер для дедупликации результатов поиска из parsed_files

Объединяет записи с одинаковыми ключевыми полями (email/phone/ФИО)
в одну запись для отображения пользователю без дубликатов.
"""
import logging
from typing import List, Dict, Any
from collections import defaultdict

logger = logging.getLogger(__name__)


def normalize_phone(phone) -> str:
    """Нормализация телефона для сравнения"""
    if not phone:
        return ""
    # ЗАЩИТА: если phone это массив (из entities), берем первый элемент
    if isinstance(phone, list):
        phone = phone[0] if phone else ""
    phone = str(phone)
    # Убираем все кроме цифр и +
    digits = ''.join(c for c in phone if c.isdigit() or c == '+')
    # Приводим к E.164
    if digits.startswith('+'):
        return digits
    if digits.startswith('8') and len(digits) == 11:
        return '+7' + digits[1:]
    if digits.startswith('7') and len(digits) == 11:
        return '+' + digits
    if len(digits) == 10:
        return '+7' + digits
    return digits


def normalize_email(email) -> str:
    """Нормализация email для сравнения"""
    if not email:
        return ""
    # ЗАЩИТА: если email это массив (из entities), берем первый элемент
    if isinstance(email, list):
        email = email[0] if email else ""
    return str(email).strip().lower()


def normalize_name(first, last, middle=None) -> str:
    """Нормализация ФИО для сравнения"""
    parts = []
    # ЗАЩИТА: если значения это массивы (из entities), берем первый элемент
    if last:
        if isinstance(last, list):
            last = last[0] if last else ""
        parts.append(str(last).strip().lower())
    if first:
        if isinstance(first, list):
            first = first[0] if first else ""
        parts.append(str(first).strip().lower())
    if middle:
        if isinstance(middle, list):
            middle = middle[0] if middle else ""
        parts.append(str(middle).strip().lower())
    return '_'.join(parts) if parts else ""


def generate_group_key(record: Dict[str, Any]) -> str:
    """
    Генерирует ключ группы для записи

    Приоритет:
    1. Email (самый надежный)
    2. Phone (надежный)
    3. SNILS
    4. IPN
    5. ФИО + birthday (хорошая комбинация)
    6. ФИО (слабый ключ)

    Returns:
        Строка-ключ для группировки или None если нет данных
    """
    source = record.get('_source', record)

    # 1. Email
    email = normalize_email(source.get('email', ''))
    if email:
        return f"email:{email}"

    # 2. Phone
    phone = normalize_phone(source.get('phone', ''))
    if phone:
        return f"phone:{phone}"

    # 3. SNILS
    snils = source.get('snils', '')
    if isinstance(snils, list):
        snils = snils[0] if snils else ''
    snils = str(snils).strip()
    if snils:
        return f"snils:{snils}"

    # 4. IPN
    ipn = source.get('ipn', '')
    if isinstance(ipn, list):
        ipn = ipn[0] if ipn else ''
    ipn = str(ipn).strip()
    if ipn:
        return f"ipn:{ipn}"

    # 5. ФИО + birthday
    name_key = normalize_name(
        source.get('first_name', ''),
        source.get('last_name', ''),
        source.get('middle_name', '')
    )
    if name_key:
        birthday = source.get('birthday', '')
        if isinstance(birthday, list):
            birthday = birthday[0] if birthday else ''
        birthday = str(birthday).strip()
        if birthday:
            return f"name_birthday:{name_key}|{birthday}"

        # 6. Только ФИО (слабый ключ, но лучше чем ничего)
        return f"name:{name_key}"

    # Нет данных для группировки
    return None


def merge_records_in_group(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Объединяет несколько записей из parsed_files в одну

    Собирает все уникальные значения из всех записей:
    - emails (массив)
    - phones (массив)
    - addresses (массив)
    - source_files (массив с информацией об источниках)

    Берет первое непустое значение для единичных полей:
    - first_name, last_name, middle_name
    - birthday, gender, age
    """
    if not records:
        return {}

    # Начинаем с первой записи
    merged = records[0].get('_source', records[0]).copy()

    # Множества для уникальных значений
    emails_set = set()
    phones_set = set()
    addresses_set = set()
    cities_set = set()
    snils_set = set()
    ipn_set = set()
    birthdays_set = set()

    # Массив источников
    sources = []

    # Проходим по всем записям
    for record in records:
        source = record.get('_source', record)

        # Собираем emails
        email = normalize_email(source.get('email', ''))
        if email:
            emails_set.add(email)

        # Собираем phones
        phone = normalize_phone(source.get('phone', ''))
        if phone:
            phones_set.add(phone)

        # Собираем addresses
        address = source.get('address', '')
        if isinstance(address, list):
            address = address[0] if address else ''
        address = str(address).strip()
        if address:
            addresses_set.add(address)

        # Собираем города
        city = source.get('city', '')
        if isinstance(city, list):
            city = city[0] if city else ''
        city = str(city).strip()
        if city:
            cities_set.add(city)

        # Собираем SNILS
        snils = source.get('snils', '')
        if isinstance(snils, list):
            snils = snils[0] if snils else ''
        snils = str(snils).strip()
        if snils:
            snils_set.add(snils)

        # Собираем IPN
        ipn = source.get('ipn', '')
        if isinstance(ipn, list):
            ipn = ipn[0] if ipn else ''
        ipn = str(ipn).strip()
        if ipn:
            ipn_set.add(ipn)

        # Собираем даты рождения
        birthday = source.get('birthday', '')
        if isinstance(birthday, list):
            birthday = birthday[0] if birthday else ''
        birthday = str(birthday).strip()
        if birthday:
            birthdays_set.add(birthday)

        # Собираем источники
        raw_file_id = source.get('raw_file_id')
        doc_id = record.get('_id')
        if raw_file_id:
            sources.append({
                'raw_file_id': raw_file_id,
                'doc_id': doc_id,
                'additional_data': source.get('additional_data', {})
            })

        # Заполняем пустые поля из других записей
        for field in ['first_name', 'last_name', 'middle_name', 'gender', 'age']:
            if not merged.get(field) and source.get(field):
                merged[field] = source.get(field)

        # Для birthday берем первое непустое или самое раннее
        if not merged.get('birthday') and birthday:
            merged['birthday'] = birthday

    # Заменяем единичные поля на массивы
    merged['emails'] = sorted(list(emails_set))
    merged['phones'] = sorted(list(phones_set))
    merged['addresses'] = sorted(list(addresses_set))
    merged['cities'] = sorted(list(cities_set))
    merged['snils'] = sorted(list(snils_set))
    merged['ipn'] = sorted(list(ipn_set))
    merged['birthdays'] = sorted(list(birthdays_set))

    # Для обратной совместимости оставляем первые значения
    merged['email'] = merged['emails'][0] if merged['emails'] else None
    merged['phone'] = merged['phones'][0] if merged['phones'] else None
    merged['address'] = merged['addresses'][0] if merged['addresses'] else None
    merged['city'] = merged['cities'][0] if merged['cities'] else None

    # Добавляем метаданные
    merged['_merged'] = True
    merged['_total_sources'] = len(sources)
    merged['_sources'] = sources
    merged['_deduplicated_count'] = len(records)

    logger.debug(f"Merged {len(records)} records into one: {merged.get('first_name')} {merged.get('last_name')}")

    return merged


def deduplicate_search_results(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Дедуплицирует результаты поиска из parsed_files

    Группирует записи по ключевым полям (email/phone/ФИО)
    и объединяет дубликаты в одну запись.

    Args:
        results: Список результатов из OpenSearch parsed_files
                 Формат: [{"_id": "...", "_source": {...}, "_score": ...}, ...]

    Returns:
        Список дедуплицированных записей в том же формате

    Example:
        >>> results = [
        ...     {"_id": "1", "_source": {"email": "ivan@mail.ru", "phone": "+79001234567"}},
        ...     {"_id": "2", "_source": {"email": "ivan@mail.ru", "phone": "+79009999999"}},
        ...     {"_id": "3", "_source": {"email": "petr@mail.ru", "phone": "+79001111111"}}
        ... ]
        >>> dedup = deduplicate_search_results(results)
        >>> len(dedup)  # 2 записи (ivan и petr)
        2
        >>> dedup[0]['_source']['phones']  # У ivan теперь 2 телефона
        ['+79001234567', '+79009999999']
    """
    if not results:
        return []

    logger.info(f"[DEDUP] Starting deduplication of {len(results)} results")

    # Группируем по ключам
    groups = defaultdict(list)

    for record in results:
        group_key = generate_group_key(record)

        if group_key:
            groups[group_key].append(record)
        else:
            # Записи без ключа не группируем (отдельная запись)
            unique_key = f"unique:{record.get('_id', id(record))}"
            groups[unique_key].append(record)

    logger.info(f"[DEDUP] Grouped into {len(groups)} groups")

    # Объединяем записи в каждой группе
    deduplicated = []

    for group_key, group_records in groups.items():
        if len(group_records) == 1:
            # Только одна запись - возвращаем как есть
            deduplicated.append(group_records[0])
        else:
            # Несколько записей - объединяем
            merged_source = merge_records_in_group(group_records)

            # Создаем новую запись в формате OpenSearch
            merged_record = {
                '_id': group_records[0].get('_id'),  # Берем ID первой записи
                '_source': merged_source,
                '_score': max(r.get('_score', 0) for r in group_records)  # Максимальный score
            }

            deduplicated.append(merged_record)

            logger.debug(f"[DEDUP] Group '{group_key}': merged {len(group_records)} records")

    logger.info(f"[DEDUP] Deduplicated {len(results)} → {len(deduplicated)} records")

    # Дополнительная фильтрация: удаляем записи-подмножества
    deduplicated = remove_subset_records(deduplicated)

    return deduplicated


def format_merged_record_for_display(record: Dict[str, Any]) -> str:
    """
    Форматирует объединенную запись для отображения в Telegram

    Args:
        record: Объединенная запись из deduplicate_search_results

    Returns:
        Отформатированный текст для Telegram
    """
    source = record.get('_source', record)

    lines = []

    # ФИО
    name_parts = []
    if source.get('last_name'):
        name_parts.append(source['last_name'])
    if source.get('first_name'):
        name_parts.append(source['first_name'])
    if source.get('middle_name'):
        name_parts.append(source['middle_name'])

    if name_parts:
        lines.append(f"👤 ФИО: {' '.join(name_parts)}")

    # Emails (может быть несколько)
    emails = source.get('emails', [])
    if not emails and source.get('email'):
        emails = [source['email']]

    if emails:
        if len(emails) == 1:
            lines.append(f"📧 Email: {emails[0]}")
        else:
            lines.append(f"📧 Emails ({len(emails)}):")
            for email in emails:
                lines.append(f"   • {email}")

    # Phones (может быть несколько)
    phones = source.get('phones', [])
    if not phones and source.get('phone'):
        phones = [source['phone']]

    if phones:
        if len(phones) == 1:
            lines.append(f"📱 Телефон: {phones[0]}")
        else:
            lines.append(f"📱 Телефоны ({len(phones)}):")
            for phone in phones:
                lines.append(f"   • {phone}")

    # Birthday
    birthdays = source.get('birthdays', [])
    if not birthdays and source.get('birthday'):
        birthdays = [source['birthday']]

    if birthdays:
        if len(birthdays) == 1:
            lines.append(f"🎂 Дата рождения: {birthdays[0]}")
        else:
            lines.append(f"🎂 Даты рождения: {', '.join(birthdays)}")

    # Addresses
    addresses = source.get('addresses', [])
    if not addresses and source.get('address'):
        addresses = [source['address']]

    if addresses:
        if len(addresses) == 1:
            lines.append(f"📍 Адрес: {addresses[0]}")
        else:
            lines.append(f"📍 Адреса ({len(addresses)}):")
            for addr in addresses[:3]:  # Максимум 3
                lines.append(f"   • {addr}")
            if len(addresses) > 3:
                lines.append(f"   ... и еще {len(addresses) - 3}")

    # Gender, Age
    if source.get('gender'):
        lines.append(f"👥 Пол: {source['gender']}")

    if source.get('age'):
        lines.append(f"🔢 Возраст: {source['age']}")

    # SNILS
    snils_list = source.get('snils', [])
    if not snils_list and source.get('snils'):
        snils_list = [source['snils']]
    if snils_list:
        lines.append(f"🆔 СНИЛС: {', '.join(snils_list)}")

    # IPN
    ipn_list = source.get('ipn', [])
    if not ipn_list and source.get('ipn'):
        ipn_list = [source['ipn']]
    if ipn_list:
        lines.append(f"🆔 ИНН: {', '.join(ipn_list)}")

    # Метаданные об объединении
    if source.get('_merged'):
        lines.append("")
        lines.append(f"📊 Объединено записей: {source.get('_deduplicated_count', 1)}")
        lines.append(f"📁 Источников: {source.get('_total_sources', 1)}")

    return '\n'.join(lines)


def remove_subset_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Удаляет записи которые являются подмножеством других записей.

    Если запись A полностью входит в запись B (все поля A есть в B),
    то запись A удаляется как избыточная.

    Args:
        records: Список дедуплицированных записей

    Returns:
        Список записей без подмножеств

    Example:
        Запись #1: phone=+7904..., email=dmitriy@..., ФИО=Порядин
        Запись #2: phone=+7904..., email=нет, ФИО=нет
        → Запись #2 удаляется (является подмножеством #1)
    """
    if len(records) <= 1:
        return records

    logger.info(f"[SUBSET_FILTER] Checking {len(records)} records for subsets")

    # Ключевые поля для сравнения
    KEY_FIELDS = ['first_name', 'last_name', 'middle_name', 'birthday',
                  'age', 'gender', 'address', 'city', 'snils', 'ipn']

    # Поля-массивы
    ARRAY_FIELDS = ['phones', 'emails', 'birthdays', 'addresses', 'cities']

    def get_filled_fields(record: Dict[str, Any]) -> set:
        """Возвращает набор заполненных полей записи"""
        source = record.get('_source', record)
        filled = set()

        # Проверяем обычные поля
        for field in KEY_FIELDS:
            value = source.get(field)
            if value and value != '—' and value != 'Не указано':
                filled.add(field)

        # Проверяем массивы
        for field in ARRAY_FIELDS:
            value = source.get(field)
            # Для массивов - проверяем что не пустой
            if value:
                if isinstance(value, list) and len(value) > 0:
                    filled.add(field)
                elif not isinstance(value, list):
                    filled.add(field)

            # Также проверяем singular версии (phone, email)
            singular = field.rstrip('s')
            singular_value = source.get(singular)
            if singular_value and singular_value != '—':
                filled.add(singular)

        return filled

    def is_subset(record_a: Dict[str, Any], record_b: Dict[str, Any]) -> bool:
        """Проверяет, является ли запись A подмножеством записи B"""
        fields_a = get_filled_fields(record_a)
        fields_b = get_filled_fields(record_b)

        # Если у A нет заполненных полей - это подмножество
        if not fields_a:
            return True

        # A является подмножеством B если все поля A есть в B
        return fields_a.issubset(fields_b) and len(fields_a) < len(fields_b)

    # Фильтруем записи
    filtered = []
    removed_count = 0

    for i, record in enumerate(records):
        is_redundant = False

        # Проверяем, является ли эта запись подмножеством любой другой
        for j, other_record in enumerate(records):
            if i != j and is_subset(record, other_record):
                is_redundant = True
                logger.debug(f"[SUBSET_FILTER] Record #{i} is subset of #{j}, removing")
                removed_count += 1
                break

        if not is_redundant:
            filtered.append(record)

    logger.info(f"[SUBSET_FILTER] Removed {removed_count} subset records, {len(filtered)} remain")

    return filtered
