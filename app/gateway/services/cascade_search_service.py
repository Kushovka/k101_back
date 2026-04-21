"""
Cascade Search Service

Сервис для каскадного поиска - автоматический поиск по всем связанным данным
с объединением в единое досье о человеке.
"""

import asyncio
import logging
import re
import time
import hashlib
from collections import defaultdict
from functools import lru_cache
from typing import List, Dict, Any, Set, Tuple, Optional
from opensearchpy import AsyncOpenSearch
from models_cascade import (
    CascadeSearchRequest,
    CascadeSearchResult,
    CascadeLevel,
    UnifiedEntityDossier,
    CascadeMetadata,
    SourcesSummary,
    SourceFileInfo
)
from models import SearchRequest
from services.unified_search_service import UnifiedSearchService
from services.dynamic_entity_builder import DynamicEntityBuilder
from utils.age_calculator import calculate_age_from_birthdays

logger = logging.getLogger(__name__)

# Ключевые слова в названии поля additional_data, для которых логично хранить только одно значение.
# Если название поля содержит любое из них — новые значения не накапливаются (first wins).
# Для остальных полей (должность, компания, машина и т.п.) значения накапливаются в список.
_SINGULAR_ADDITIONAL_KEYS = {
    # Идентификаторы
    'инн', 'inn', 'ipn', 'снилс', 'snils', 'огрн', 'ogrn', 'окпо', 'okpo', 'кпп', 'kpp',
    'egdrpou', 'edrpou', 'егрпоу', 'unp', 'унп',
    # Паспорт и документы
    'паспорт', 'passport', 'серия', 'свидетельство',
    # ФИО и дата рождения
    'фио', 'fio', 'имя', 'фамилия', 'отчество', 'дата рожд', 'birthday', 'birth', 'рожд',
    # Банковские реквизиты (у одного человека один счёт в контексте записи)
    'бик', 'bik', 'счет', 'счёт', 'account', 'мфо', 'mfo',
    # Авто-идентификаторы
    'vin', 'вин',
}


# Кэшированные функции нормализации для оптимизации
@lru_cache(maxsize=10000)
def _cached_normalize_phone(phone: str) -> str:
    """Кэшированная нормализация телефона для ускорения cascade search."""
    from parser.value_tracker import ValueNormalizer
    return ValueNormalizer.normalize_phone(phone)


@lru_cache(maxsize=10000)
def _cached_normalize_email(email: str) -> str:
    """Кэшированная нормализация email для ускорения cascade search."""
    from parser.value_tracker import ValueNormalizer
    return ValueNormalizer.normalize_email(email)


@lru_cache(maxsize=5000)
def _cached_normalize_inn(inn: str) -> str:
    """Кэшированная нормализация ИНН для ускорения cascade search."""
    from parser.value_tracker import ValueNormalizer
    return ValueNormalizer.normalize_inn(inn)


class CascadeSearchService:
    """
    Cascade Search Service

    Алгоритм:
    1. Начальный поиск по запросу пользователя
    2. Извлечение всех идентификаторов из найденных записей
    3. Итеративный поиск по новым идентификаторам (каскад)
    4. Объединение всех результатов в единое досье
    """

    def __init__(self, opensearch_client: AsyncOpenSearch):
        self.client = opensearch_client
        self.unified_search = UnifiedSearchService(opensearch_client)

    async def cascade_search(
        self,
        request: CascadeSearchRequest
    ) -> CascadeSearchResult:
        """
        Выполняет каскадный поиск с автоматической группировкой данных.

        Args:
            request: Параметры каскадного поиска

        Returns:
            CascadeSearchResult с объединенным досье
        """
        start_time = time.time()

        # Валидация запроса
        if not any([
            request.phone, request.email, request.name, request.person_id,
            request.address, request.snils, request.ipn,
            getattr(request, "driver_license", None),
            getattr(request, "vin", None),
            getattr(request, "license_plate", None),
            getattr(request, "birthday", None),
            getattr(request, "passport", None),
            getattr(request, "gender", None),
            getattr(request, "city", None),
            getattr(request, "birthday_from", None),
            getattr(request, "birthday_to", None),
            getattr(request, "telegram_username", None),
        ]):
            raise ValueError("Необходимо передать хотя бы один параметр поиска")

        # === Инициализация ===
        all_records = []
        seen_entity_ids: Set[str] = set()
        seen_identifiers: Dict[str, Set[str]] = {
            "phone": set(),
            "email": set(),
            "snils": set(),
            "ipn": set(),
            "name_birthday": set(),
            "address": set(),
            "vin": set(),
            "license_plate": set(),
        }
        search_path: List[CascadeLevel] = []

        # Параметры на основе mode
        if request.cascade_mode == "quick":
            max_depth = request.max_depth if request.max_depth is not None else 2
            max_total = request.max_total_records if request.max_total_records is not None else 200
            timeout = request.timeout_seconds if request.timeout_seconds is not None else 30
        else:  # full
            max_depth = request.max_depth if request.max_depth is not None else 100
            max_total = request.max_total_records if request.max_total_records is not None else 1000
            timeout = request.timeout_seconds if request.timeout_seconds is not None else 120

        logger.info(
            f"[CASCADE] Starting cascade search: mode={request.cascade_mode}, "
            f"max_depth={max_depth}, max_total={max_total}, timeout={timeout}s"
        )

        # === ФАЗА 1: Начальный поиск ===
        logger.info("[CASCADE] Phase 1: Initial search")
        initial_search_request = SearchRequest(
            phone=request.phone,
            email=request.email,
            name=request.name,
            person_id=request.person_id,
            address=request.address,
            snils=request.snils,
            ipn=request.ipn,
            driver_license=getattr(request, "driver_license", None),
            vin=getattr(request, "vin", None),
            license_plate=getattr(request, "license_plate", None),
            birthday=getattr(request, "birthday", None),
            birthday_from=getattr(request, "birthday_from", None),
            birthday_to=getattr(request, "birthday_to", None),
            passport=getattr(request, "passport", None),
            gender=getattr(request, "gender", None),
            city=getattr(request, "city", None),
            telegram_username=getattr(request, "telegram_username", None),
            page=1,
            page_size=100  # Берем больше для каскада
        )

        try:
            initial_results = await self.unified_search.search_with_dynamic_entities(
                initial_search_request,
                max_results=100
            )
        except Exception as e:
            logger.error(f"[CASCADE] Error in initial search: {e}", exc_info=True)
            raise

        # Добавляем начальные результаты
        initial_records = initial_results.get("results", [])
        all_records.extend(initial_records)

        # Обновляем seen_entity_ids
        for record in initial_records:
            entity_id = record.get("entity_id")
            if entity_id:
                seen_entity_ids.add(entity_id)

        logger.info(f"[CASCADE] Initial search found {len(initial_records)} records")

        # Извлекаем идентификаторы из начальных результатов
        current_identifiers = self._extract_identifiers(
            initial_records,
            link_fields=request.link_fields
        )

        # Логирование извлеченных идентификаторов для диагностики
        logger.info(
            f"[CASCADE] Extracted identifiers: "
            f"phones={len(current_identifiers['phone'])}, "
            f"emails={len(current_identifiers['email'])}, "
            f"snils={len(current_identifiers['snils'])}, "
            f"ipn={len(current_identifiers['ipn'])}"
        )
        if current_identifiers['phone']:
            logger.debug(f"[CASCADE] Phones found: {list(current_identifiers['phone'])[:5]}...")
        if current_identifiers['email']:
            logger.debug(f"[CASCADE] Emails found: {list(current_identifiers['email'])[:5]}...")

        # Помечаем параметры НАЧАЛЬНОГО запроса как "просмотренные" (уже искались в Phase 1)
        # НЕ добавляем current_identifiers целиком — они будут искаться на Level 1!
        if request.phone:
            normalized = _cached_normalize_phone(request.phone)
            if normalized:
                seen_identifiers["phone"].add(normalized)
        if request.email:
            normalized = _cached_normalize_email(request.email)
            if normalized:
                seen_identifiers["email"].add(normalized)
        if request.snils:
            seen_identifiers["snils"].add(request.snils.strip())
        if request.ipn:
            normalized = _cached_normalize_inn(request.ipn)
            if normalized:
                seen_identifiers["ipn"].add(normalized)
        if getattr(request, "vin", None):
            seen_identifiers["vin"].add(re.sub(r'\s', '', request.vin.strip()).upper())
        if getattr(request, "license_plate", None):
            seen_identifiers["license_plate"].add(re.sub(r'\s', '', request.license_plate.strip()).upper())

        # Записываем первый уровень (depth 0 = начальный поиск)
        search_path.append(CascadeLevel(
            depth=0,
            identifiers_searched=1,  # Исходный запрос
            identifiers_types={"initial": 1},
            records_found=len(initial_records),
            identifiers_extracted=sum(len(v) for v in current_identifiers.values()),
            execution_time_ms=int((time.time() - start_time) * 1000)
        ))

        # === ФАЗА 2: Каскадный поиск ===
        logger.info("[CASCADE] Phase 2: Cascade iterations")

        for depth in range(1, max_depth + 1):
            level_start = time.time()

            # Проверка timeout
            elapsed = time.time() - start_time
            if elapsed > timeout:
                logger.warning(f"[CASCADE] Timeout reached at depth {depth} ({elapsed:.1f}s)")
                break

            # Извлекаем НОВЫЕ идентификаторы (еще не искали)
            new_identifiers = {}
            total_new = 0
            for field, values in current_identifiers.items():
                new_values = values - seen_identifiers[field]
                if new_values:
                    new_identifiers[field] = new_values
                    total_new += len(new_values)

            # Если нет новых идентификаторов - насыщение
            if total_new == 0:
                logger.info(f"[CASCADE] Saturated at depth {depth}: no new identifiers")
                break

            logger.info(
                f"[CASCADE] Level {depth}: searching {total_new} new identifiers: "
                f"{', '.join(f'{k}={len(v)}' for k, v in new_identifiers.items() if v)}"
            )

            # Помечаем как "просмотренные" ДО поиска — чтобы не искать их снова на следующих уровнях
            for field, values in new_identifiers.items():
                seen_identifiers[field].update(values)

            # Batch поиск по всем новым идентификаторам
            try:
                cascade_results = await self.unified_search.search_by_identifiers_batch(
                    identifiers=new_identifiers,
                    max_results=max_total - len(all_records)  # Остаток лимита
                )
            except Exception as e:
                logger.error(f"[CASCADE] Error in batch search at depth {depth}: {e}", exc_info=True)
                # Продолжаем с тем что есть
                cascade_results = []

            # Дедупликация: оставляем только новые entity_id
            new_records = []
            for record in cascade_results:
                entity_id = record.get("entity_id")
                if entity_id and entity_id not in seen_entity_ids:
                    new_records.append(record)
                    seen_entity_ids.add(entity_id)

            logger.info(f"[CASCADE] Level {depth}: found {len(new_records)} new records")

            # Если нет новых записей - насыщение
            if not new_records:
                logger.info(f"[CASCADE] Saturated at depth {depth}: no new records")
                break

            # Добавляем новые записи
            all_records.extend(new_records)

            # Извлекаем идентификаторы из новых записей для следующего уровня
            # НЕ добавляем в seen_identifiers — они будут добавлены в начале следующей итерации
            current_identifiers = self._extract_identifiers(
                new_records,
                link_fields=request.link_fields
            )

            # Записываем уровень каскада
            search_path.append(CascadeLevel(
                depth=depth,
                identifiers_searched=total_new,
                identifiers_types={k: len(v) for k, v in new_identifiers.items()},
                records_found=len(new_records),
                identifiers_extracted=sum(len(v) for v in current_identifiers.values()),
                execution_time_ms=int((time.time() - level_start) * 1000)
            ))

            # Проверка лимита записей
            if len(all_records) >= max_total:
                logger.warning(f"[CASCADE] Reached max_total_records limit: {max_total}")
                break

        # === ФАЗА 3: Объединение в единое досье ===
        logger.info(f"[CASCADE] Phase 3: Merging {len(all_records)} records into unified entity")

        unified_entity = self._merge_all_to_unified_entity(
            records=all_records,
            link_fields=request.link_fields,
            search_path=search_path
        )

        # Обогащаем source_files именами файлов из PostgreSQL
        raw_file_ids = list(set(
            sf.raw_file_id for sf in unified_entity.source_files
            if sf.raw_file_id
        ))
        if raw_file_ids:
            files_metadata = await self.unified_search.get_files_metadata(raw_file_ids)
            for sf in unified_entity.source_files:
                meta = files_metadata.get(sf.raw_file_id)
                if meta:
                    sf.file_name = meta.get('file_name', sf.file_name)
                    sf.file_description = meta.get('file_description', sf.file_description)
                    sf.display_name = meta.get('display_name', sf.file_name)
                    sf.file_group = meta.get('file_group', sf.file_group)

        # === Формирование результата ===
        execution_time_ms = int((time.time() - start_time) * 1000)

        # Определяем флаги
        was_saturated = (
            len(search_path) > 1 and  # Был хотя бы один каскадный уровень
            (total_new == 0 or not new_records)  # И достигли насыщения
        )
        was_limited = (
            len(all_records) >= max_total or
            execution_time_ms >= timeout * 1000
        )

        # Sources summary
        sources_summary = self._extract_sources_summary(all_records)

        result = CascadeSearchResult(
            entity=unified_entity,
            total_records_found=len(all_records),
            cascade_depth_reached=len(search_path) - 1,  # -1 т.к. depth 0 это начальный
            search_path=search_path,
            execution_time_ms=execution_time_ms,
            sources_summary=sources_summary,
            was_saturated=was_saturated,
            was_limited=was_limited,
            page=request.page,
            page_size=request.page_size,
            total_pages=1  # Пока всегда 1 entity
        )

        logger.info(
            f"[CASCADE] Completed: {len(all_records)} records, "
            f"depth {len(search_path) - 1}, {execution_time_ms}ms, "
            f"saturated={was_saturated}, limited={was_limited}"
        )

        return result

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

    # Ключи для поиска VIN в additional_data
    VIN_KEYS_IN_ADDITIONAL_DATA = [
        "vin", "VIN", "Vin", "вин", "Вин", "ВИН",
        "vin-код", "VIN-код", "вин-код", "vinkod",
    ]

    # Ключи для поиска гос. номера в additional_data
    LICENSE_PLATE_KEYS_IN_ADDITIONAL_DATA = [
        "license_plate", "License_plate", "LICENSE_PLATE",
        "гос.номер", "Гос.номер", "ГОС.НОМЕР",
        "госномер", "Госномер", "ГОСНОМЕР",
        "рег.номер", "Рег.номер", "РЕГ.НОМЕР",
        "grz", "GRZ", "plate", "Plate", "PLATE",
    ]

    def _extract_identifiers(
        self,
        records: List[Dict[str, Any]],
        link_fields: List[str]
    ) -> Dict[str, Set[str]]:
        """
        Извлекает все уникальные идентификаторы из записей.

        ОПТИМИЗИРОВАНО: Использует кэшированные функции нормализации для ускорения в 2-3 раза.

        Args:
            records: Список entity или parsed_files записей
            link_fields: Какие поля использовать для связывания

        Returns:
            {
                "phone": {"+79001234567", ...},
                "email": {"ivan@mail.ru", ...},
                ...
            }
        """
        identifiers: Dict[str, Set[str]] = {
            "phone": set(),
            "email": set(),
            "snils": set(),
            "ipn": set(),
            "name_birthday": set(),
            "address": set(),
            "vin": set(),
            "license_plate": set(),
        }
        # Счётчик частоты IPN для фильтрации фиктивных/общих значений
        _ipn_counts: Dict[str, int] = {}

        for record in records:
            source = record.get("_source", record)
            additional_data = source.get("additional_data", {})

            # Phones - используем кэшированную нормализацию
            if "phone" in link_fields:
                phones = source.get("phones", [])
                if not phones and source.get("phone"):
                    phones = [source["phone"]]

                # Извлекаем телефоны из additional_data
                for key in self.PHONE_KEYS_IN_ADDITIONAL_DATA:
                    if key in additional_data:
                        value = additional_data[key]
                        # Может быть dict с "value" или просто строка
                        if isinstance(value, dict):
                            value = value.get("value")
                        if value:
                            phones.append(str(value))

                for phone in phones:
                    if phone:
                        normalized = _cached_normalize_phone(str(phone))
                        if normalized:
                            identifiers["phone"].add(normalized)

            # Emails - используем кэшированную нормализацию
            if "email" in link_fields:
                emails = source.get("emails", [])
                if not emails and source.get("email"):
                    emails = [source["email"]]

                # Извлекаем email из additional_data
                for key in self.EMAIL_KEYS_IN_ADDITIONAL_DATA:
                    if key in additional_data:
                        value = additional_data[key]
                        if isinstance(value, dict):
                            value = value.get("value")
                        if value:
                            emails.append(str(value))

                for email in emails:
                    if email:
                        normalized = _cached_normalize_email(str(email))
                        if normalized:
                            identifiers["email"].add(normalized)

            # СНИЛС
            if "snils" in link_fields:
                snils_list = source.get("snils", [])
                if not snils_list and source.get("snils"):
                    snils_list = [source["snils"]]

                for snils in snils_list:
                    if snils:
                        snils_val = str(snils).strip()
                        identifiers["snils"].add(snils_val)
                        # Also add formatted variant for matching
                        snils_digits = re.sub(r'\D', '', snils_val)
                        if len(snils_digits) == 11 and snils_digits != snils_val:
                            identifiers["snils"].add(f"{snils_digits[:3]}-{snils_digits[3:6]}-{snils_digits[6:9]} {snils_digits[9:]}")

            # ИНН - используем кэшированную нормализацию
            if "ipn" in link_fields:
                ipn_list = source.get("ipn", [])
                if not ipn_list and source.get("ipn"):
                    ipn_list = [source["ipn"]]

                for ipn in ipn_list:
                    if ipn:
                        normalized = _cached_normalize_inn(str(ipn))
                        if normalized:
                            _ipn_counts[normalized] = _ipn_counts.get(normalized, 0) + 1

            # ФИО + birthday
            if "name_birthday" in link_fields:
                first_name = source.get("first_name", "").strip().lower() if source.get("first_name") else ""
                last_name = source.get("last_name", "").strip().lower() if source.get("last_name") else ""

                if first_name and last_name:
                    birthdays = source.get("birthdays", [])
                    if not birthdays and source.get("birthday"):
                        birthdays = [source["birthday"]]

                    for birthday in birthdays:
                        if birthday:
                            key = f"{last_name}_{first_name}|{birthday}"
                            identifiers["name_birthday"].add(key)

            # Address
            if "address" in link_fields:
                addresses = source.get("addresses", [])
                if not addresses and source.get("address"):
                    addresses = [source["address"]]

                for addr in addresses:
                    if addr:
                        normalized = str(addr).strip().lower()
                        # Фильтруем слишком короткие адреса (чтобы избежать ложных связей)
                        if len(normalized) > 10:
                            identifiers["address"].add(normalized)

            # VIN
            if "vin" in link_fields:
                vins = source.get("vins", [])
                if not vins and source.get("vin"):
                    vins = [source["vin"]]
                for vin_val in vins:
                    if vin_val:
                        identifiers["vin"].add(str(vin_val).strip().upper())
                # Also check additional_data keys
                for key in self.VIN_KEYS_IN_ADDITIONAL_DATA:
                    ad_val = source.get("additional_data", {}).get(key)
                    if isinstance(ad_val, dict):
                        ad_val = ad_val.get("value")
                    if ad_val:
                        identifiers["vin"].add(str(ad_val).strip().upper())

            # License plate
            if "license_plate" in link_fields:
                plates = source.get("license_plates", [])
                if not plates and source.get("license_plate"):
                    plates = [source["license_plate"]]
                for plate_val in plates:
                    if plate_val:
                        identifiers["license_plate"].add(str(plate_val).strip().upper())
                # Also check additional_data keys
                for key in self.LICENSE_PLATE_KEYS_IN_ADDITIONAL_DATA:
                    ad_val = source.get("additional_data", {}).get(key)
                    if isinstance(ad_val, dict):
                        ad_val = ad_val.get("value")
                    if ad_val:
                        identifiers["license_plate"].add(str(ad_val).strip().upper())

        # Фильтруем IPN, встречающиеся в слишком многих записях —
        # это фиктивные/общие значения (например 007003001000 из росреестра),
        # которые дают ложные каскадные связи с сотнями несвязанных людей.
        IPN_MAX_SHARING = 5
        for ipn_val, count in _ipn_counts.items():
            if count <= IPN_MAX_SHARING:
                identifiers["ipn"].add(ipn_val)
            else:
                logger.warning(
                    f"[CASCADE] Skipping popular IPN '{ipn_val}': found in {count} records "
                    f"(max={IPN_MAX_SHARING}) — likely a fake/placeholder value"
                )

        return identifiers

    def _merge_all_to_unified_entity(
        self,
        records: List[Dict[str, Any]],
        link_fields: List[str],
        search_path: List[CascadeLevel]
    ) -> UnifiedEntityDossier:
        """
        Объединяет все найденные записи в одно unified entity.

        Args:
            records: Все найденные записи из каскада
            link_fields: Поля использованные для связывания
            search_path: Путь каскадного поиска

        Returns:
            UnifiedEntityDossier - объединенное досье
        """
        # Собираем уникальные значения
        all_emails: Set[str] = set()
        all_phones: Set[str] = set()
        all_snils: Set[str] = set()
        all_ipn: Set[str] = set()
        all_driver_licenses: Set[str] = set()
        all_passports: Set[str] = set()
        all_birthdays: Set[str] = set()
        all_addresses: Set[str] = set()
        all_cities: Set[str] = set()
        all_vins: Set[str] = set()
        all_license_plates: Set[str] = set()

        # Единичные поля (берем первое непустое)
        first_name = None
        last_name = None
        middle_name = None
        gender = None

        # Source tracking
        source_files: List[SourceFileInfo] = []
        additional_data: Dict[str, Any] = {}

        for record in records:
            source = record.get("_source", record)

            # Собираем массивы
            emails = source.get("emails", []) or ([source.get("email")] if source.get("email") else [])
            phones = source.get("phones", []) or ([source.get("phone")] if source.get("phone") else [])
            snils_list = source.get("snils", []) or ([source.get("snils")] if source.get("snils") else [])
            ipn_list = source.get("ipn", []) or ([source.get("ipn")] if source.get("ipn") else [])
            dl_list = source.get("driver_licenses", []) or ([source.get("driver_license")] if source.get("driver_license") else [])
            pp_list = source.get("passports", []) or ([source.get("passport")] if source.get("passport") else [])
            birthdays = source.get("birthdays", []) or ([source.get("birthday")] if source.get("birthday") else [])
            addresses = source.get("addresses", []) or ([source.get("address")] if source.get("address") else [])
            cities = source.get("cities", []) or ([source.get("city")] if source.get("city") else [])
            vins_list = source.get("vins", []) or ([source.get("vin")] if source.get("vin") else [])
            plates_list = source.get("license_plates", []) or ([source.get("license_plate")] if source.get("license_plate") else [])

            all_emails.update(str(e) for e in emails if e)
            all_phones.update(str(p) for p in phones if p)
            all_snils.update(str(s) for s in snils_list if s)
            all_ipn.update(str(i) for i in ipn_list if i)
            all_driver_licenses.update(str(d) for d in dl_list if d)
            all_passports.update(str(p) for p in pp_list if p)
            all_birthdays.update(str(b) for b in birthdays if b)
            all_addresses.update(str(a) for a in addresses if a)
            all_cities.update(str(c) for c in cities if c)
            all_vins.update(str(v) for v in vins_list if v)
            all_license_plates.update(str(lp) for lp in plates_list if lp)

            # Единичные поля (первое непустое)
            if not first_name and source.get("first_name"):
                first_name = source["first_name"]
            if not last_name and source.get("last_name"):
                last_name = source["last_name"]
            if not middle_name and source.get("middle_name"):
                middle_name = source["middle_name"]
            # age is always calculated from birthdays below, skip stored value
            if not gender and source.get("gender"):
                gender = source["gender"]

            # Build per-source fields from record's mapped data
            per_source_fields = {}
            for field in ['email', 'phone', 'first_name', 'last_name', 'middle_name',
                          'birthday', 'address', 'city', 'snils', 'ipn', 'driver_license', 'gender',
                          'vin', 'license_plate']:
                val = source.get(field)
                if val:
                    per_source_fields[field] = val
            per_source_fields.update(source.get('additional_data', {}))

            # Source tracking
            record_sources = source.get("source_files", [])
            if record_sources:
                for sf in record_sources:
                    sf_dict = dict(sf) if isinstance(sf, dict) else sf
                    # Enrich with per-source fields if not already present
                    if isinstance(sf_dict, dict) and not sf_dict.get('additional_data'):
                        sf_dict['additional_data'] = per_source_fields
                    source_files.append(SourceFileInfo(**sf_dict))
            else:
                # Fallback: record from parsed_files without source_files (e.g. direct hit)
                raw_file_id = source.get("raw_file_id")
                doc_id = source.get("_doc_id") or record.get("_id")
                source_files.append(SourceFileInfo(
                    raw_file_id=raw_file_id,
                    doc_id=doc_id,
                    additional_data=per_source_fields
                ))

            # Additional data (merge с трекингом источников)
            if source.get("additional_data"):
                # Собираем raw_file_ids из source_files текущей записи
                record_source_ids = []
                record_sources = source.get("source_files", [])
                for rsf in record_sources:
                    rid = rsf.get("raw_file_id") if isinstance(rsf, dict) else getattr(rsf, "raw_file_id", None)
                    if rid:
                        record_source_ids.append(rid)

                for key, value in source["additional_data"].items():
                    # Значение может быть уже в формате {"value": ..., "sources": [...]}
                    if isinstance(value, dict) and "value" in value and "sources" in value:
                        actual_value = value["value"]
                        value_sources = value["sources"]
                    else:
                        actual_value = value
                        value_sources = record_source_ids if record_source_ids else []

                    if key not in additional_data:
                        additional_data[key] = {
                            "values": [actual_value] if actual_value not in (None, "") else [],
                            "sources": list(value_sources)
                        }
                    else:
                        key_lower = key.lower()
                        is_singular = any(kw in key_lower for kw in _SINGULAR_ADDITIONAL_KEYS)
                        # Для единичных полей (ИНН, СНИЛС, паспорт, ФИО и т.п.) — first wins
                        # Для накапливаемых (должность, компания, машина и т.п.) — добавляем уникальные значения
                        if not is_singular:
                            existing_values = additional_data[key].get("values", [])
                            if actual_value not in (None, "") and actual_value not in existing_values:
                                existing_values.append(actual_value)
                            additional_data[key]["values"] = existing_values
                        # Добавляем новые источники в любом случае
                        existing_sources = additional_data[key].get("sources", [])
                        for sid in value_sources:
                            if sid not in existing_sources:
                                existing_sources.append(sid)
                        additional_data[key]["sources"] = existing_sources

        # Используем entity_id из первой найденной записи (реальный OpenSearch _id)
        # Это гарантирует что entity_id можно найти через search_by_person_id
        entity_id = None
        for record in records:
            source = record.get("_source", record)
            eid = source.get("entity_id")
            if eid:
                entity_id = eid
                break

        if not entity_id:
            # Fallback: генерируем детерминированный ID
            entity_id_base = (
                list(all_phones)[0] if all_phones else
                list(all_emails)[0] if all_emails else
                list(all_snils)[0] if all_snils else
                list(all_ipn)[0] if all_ipn else
                f"{last_name}_{first_name}" if last_name and first_name else
                "cascade_entity"
            )
            entity_id = hashlib.sha1(entity_id_base.encode()).hexdigest()

        # Deduplicate source_files by doc_id (same document may appear at multiple cascade levels)
        seen_doc_ids: set = set()
        deduped_source_files = []
        for sf in source_files:
            sf_doc_id = sf.doc_id if hasattr(sf, 'doc_id') else (sf.get('doc_id') if isinstance(sf, dict) else None)
            if sf_doc_id and sf_doc_id in seen_doc_ids:
                continue
            if sf_doc_id:
                seen_doc_ids.add(sf_doc_id)
            deduped_source_files.append(sf)

        return UnifiedEntityDossier(
            entity_id=entity_id,
            entity_type="person",
            first_name=first_name,
            last_name=last_name,
            middle_name=middle_name,
            age=calculate_age_from_birthdays(sorted(list(all_birthdays))),
            gender=gender,
            emails=sorted(list(all_emails)),
            phones=sorted(list(all_phones)),
            snils=sorted(list(all_snils)),
            ipn=sorted(list(all_ipn)),
            driver_licenses=sorted(list(all_driver_licenses)),
            passports=sorted(list(all_passports)),
            birthdays=sorted(list(all_birthdays)),
            addresses=sorted(list(all_addresses)),
            cities=sorted(list(all_cities)),
            vins=sorted(list(all_vins)),
            license_plates=sorted(list(all_license_plates)),
            additional_data=additional_data,
            source_files=deduped_source_files,
            total_sources=len(records),
            cascade_metadata=CascadeMetadata(
                total_levels=len(search_path),
                link_fields_used=link_fields
            )
        )

    @staticmethod
    def _is_weak_only_search(request: CascadeSearchRequest) -> bool:
        """
        Returns True if the request contains only weak identifiers
        (name, address, birthday, city, passport, gender) without
        any strong identifiers (phone, email, snils, ipn, driver_license, person_id).
        Weak-only searches should use cascade_search_multi to return separate results per person.
        """
        return not any([
            request.phone,
            request.email,
            request.snils,
            request.ipn,
            getattr(request, 'driver_license', None),
            getattr(request, 'vin', None),
            getattr(request, 'license_plate', None),
            request.person_id,
            getattr(request, 'vin', None),
            getattr(request, 'license_plate', None),
        ])

    @staticmethod
    def _is_vehicle_only_search(request: CascadeSearchRequest) -> bool:
        """
        Returns True if the request contains ONLY vehicle identifiers (vin/license_plate)
        without any person identifiers (strong or weak).
        Vehicle-only searches return all people associated with the given vehicle.
        """
        has_vehicle = bool(
            getattr(request, 'vin', None) or
            getattr(request, 'license_plate', None)
        )
        has_person = bool(
            request.phone or request.email or request.snils or request.ipn or
            getattr(request, 'driver_license', None) or request.person_id or
            request.name or request.address or
            getattr(request, 'birthday', None) or
            getattr(request, 'birthday_from', None) or
            getattr(request, 'birthday_to', None) or
            getattr(request, 'city', None) or
            getattr(request, 'passport', None) or
            getattr(request, 'gender', None)
        )
        return has_vehicle and not has_person

    async def cascade_search_multi(
        self,
        request: CascadeSearchRequest
    ) -> Tuple[List[CascadeSearchResult], int]:
        """
        Multi-entity cascade for weak-identifier searches (name, address, birthday, city, passport).

        Algorithm:
        1. Phase 0: find all raw parsed_files records matching the weak identifier(s)
        2. Group records by primary strong identifier: phone > email > snils > ipn > doc_id
        3. Paginate groups by request.page / request.page_size
        4. For each group on current page: run a full cascade from its primary identifier
           (deduplication: same phone/email is NEVER cascaded more than once)
        5. For groups without strong identifier: build entity directly from their records
        6. Return (List[CascadeSearchResult], total_entities) where total_entities is the
           total number of distinct persons found (before pagination)

        Args:
            request: CascadeSearchRequest (should contain only weak identifiers)

        Returns:
            Tuple of (list of CascadeSearchResult for current page, total distinct persons)
        """
        start_time = time.time()

        # Phase 0: fetch enough raw records to build all groups (for accurate total count)
        initial_request = SearchRequest(
            name=request.name,
            address=request.address,
            birthday=getattr(request, 'birthday', None),
            birthday_from=getattr(request, 'birthday_from', None),
            birthday_to=getattr(request, 'birthday_to', None),
            city=getattr(request, 'city', None),
            passport=getattr(request, 'passport', None),
            gender=getattr(request, 'gender', None),
            vin=getattr(request, 'vin', None),
            license_plate=getattr(request, 'license_plate', None),
            page=1,
            page_size=200,
        )

        raw_result = await self.unified_search._search_in_index(
            index=self.unified_search.parsed_files_index,
            request=initial_request,
        )

        raw_records = [
            {'_id': hit.id, '_source': dict(hit.source)}
            for hit in raw_result.get('results', [])
        ]

        if not raw_records:
            logger.info("[CASCADE_MULTI] Phase 0: no records found")
            return [], 0

        logger.info(f"[CASCADE_MULTI] Phase 0: {len(raw_records)} raw records found")

        # Group by primary strong identifier (phone > email > snils > ipn > doc_id)
        groups: Dict[tuple, list] = defaultdict(list)
        for record in raw_records:
            source = record.get('_source', {})
            phone = source.get('phone')
            email = source.get('email')
            snils_val = source.get('snils')
            ipn_val = source.get('ipn')

            if phone:
                key = ('phone', _cached_normalize_phone(str(phone)))
            elif email:
                key = ('email', _cached_normalize_email(str(email)))
            elif snils_val:
                key = ('snils', re.sub(r'\D', '', str(snils_val)))
            elif ipn_val:
                key = ('ipn', _cached_normalize_inn(str(ipn_val)))
            else:
                key = ('doc', record['_id'])

            groups[key].append(record)

        all_group_items = list(groups.items())
        total_entities = len(all_group_items)
        logger.info(f"[CASCADE_MULTI] Total distinct persons: {total_entities}")

        # Paginate groups
        page = max(request.page, 1)
        page_size = max(request.page_size, 1)
        from_idx = (page - 1) * page_size
        to_idx = from_idx + page_size
        group_items = all_group_items[from_idx:to_idx]

        if not group_items:
            logger.info(f"[CASCADE_MULTI] No groups on page {page}")
            return [], total_entities

        logger.info(f"[CASCADE_MULTI] Page {page}: cascading {len(group_items)} groups (of {total_entities} total)")

        strong_groups = [(key, recs) for key, recs in group_items if key[0] != 'doc']
        doc_groups = [(key, recs) for key, recs in group_items if key[0] == 'doc']

        # Deduplication: track which (type, value) pairs have already been scheduled
        seen_cascade_keys: Set[tuple] = set()
        deduped_strong = []
        for key, recs in strong_groups:
            if key not in seen_cascade_keys:
                seen_cascade_keys.add(key)
                deduped_strong.append((key, recs))
            else:
                logger.debug(f"[CASCADE_MULTI] Skipping duplicate key: {key}")

        logger.info(f"[CASCADE_MULTI] {len(deduped_strong)} cascades to run (after dedup)")

        # Run cascades in parallel, limited to 5 concurrent
        semaphore = asyncio.Semaphore(5)

        async def run_cascade_for(id_type: str, id_value: str) -> Optional[CascadeSearchResult]:
            async with semaphore:
                try:
                    person_req = CascadeSearchRequest(**{
                        id_type: id_value,
                        'cascade_mode': request.cascade_mode,
                        'max_depth': request.max_depth,
                        'max_total_records': request.max_total_records,
                        'timeout_seconds': request.timeout_seconds,
                        'link_fields': request.link_fields,
                        'page': request.page,
                        'page_size': request.page_size,
                    })
                    return await self.cascade_search(person_req)
                except Exception as e:
                    logger.error(f"[CASCADE_MULTI] Sub-cascade error {id_type}={id_value}: {e}", exc_info=True)
                    return None

        tasks = [run_cascade_for(key[0], key[1]) for key, _ in deduped_strong]
        cascade_results_raw = await asyncio.gather(*tasks)
        results: List[CascadeSearchResult] = [r for r in cascade_results_raw if r is not None]

        # Handle doc-only groups (no strong identifier — build entity directly, no cascade)
        if doc_groups:
            unique_file_ids = list(set(
                r['_source'].get('raw_file_id')
                for _, group_records in doc_groups
                for r in group_records
                if r.get('_source', {}).get('raw_file_id')
            ))
            files_metadata = await self.unified_search.get_files_metadata(unique_file_ids) if unique_file_ids else {}

            for key, group_records in doc_groups:
                dynamic_entities = DynamicEntityBuilder.build_dynamic_entities(
                    group_records, group_by_field=None, files_metadata=files_metadata
                )
                if not dynamic_entities:
                    continue

                search_path_entry = [CascadeLevel(
                    depth=0,
                    identifiers_searched=1,
                    identifiers_types={"initial": 1},
                    records_found=len(group_records),
                    identifiers_extracted=0,
                    execution_time_ms=int((time.time() - start_time) * 1000),
                )]

                unified = self._merge_all_to_unified_entity(
                    dynamic_entities, request.link_fields, search_path_entry
                )

                # Enrich source_files with file metadata
                raw_file_ids = list(set(sf.raw_file_id for sf in unified.source_files if sf.raw_file_id))
                if raw_file_ids:
                    fmeta = await self.unified_search.get_files_metadata(raw_file_ids)
                    for sf in unified.source_files:
                        meta = fmeta.get(sf.raw_file_id)
                        if meta:
                            sf.file_name = meta.get('file_name', sf.file_name)
                            sf.file_description = meta.get('file_description')
                            sf.display_name = meta.get('display_name', sf.file_name)
                            sf.file_group = meta.get('file_group')

                results.append(CascadeSearchResult(
                    entity=unified,
                    total_records_found=len(group_records),
                    cascade_depth_reached=0,
                    search_path=search_path_entry,
                    execution_time_ms=int((time.time() - start_time) * 1000),
                    sources_summary=self._extract_sources_summary(dynamic_entities),
                    was_saturated=True,
                    was_limited=False,
                    page=request.page,
                    page_size=request.page_size,
                    total_pages=1,
                ))

        logger.info(
            f"[CASCADE_MULTI] Completed: {len(results)} entities on page {page}/{(total_entities + page_size - 1) // page_size}, "
            f"total={total_entities}, {int((time.time() - start_time) * 1000)}ms"
        )
        return results, total_entities

    def _extract_sources_summary(
        self,
        records: List[Dict[str, Any]]
    ) -> SourcesSummary:
        """Извлекает сводку по источникам данных"""
        unique_files: Set[str] = set()
        indices_used: Set[str] = set()

        for record in records:
            source = record.get("_source", record)

            # Файлы
            source_files = source.get("source_files", [])
            for sf in source_files:
                if isinstance(sf, dict):
                    raw_file_id = sf.get("raw_file_id")
                    if raw_file_id:
                        unique_files.add(raw_file_id)

            # Индексы
            if record.get("is_dynamic_entity"):
                indices_used.add("parsed_files")
            else:
                indices_used.add("entities")

        return SourcesSummary(
            total_files=len(unique_files),
            total_records=len(records),
            indices_used=sorted(list(indices_used))
        )
