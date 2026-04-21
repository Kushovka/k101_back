"""
Unified Search Service — поиск в parsed_files.

Логика:
1. Ищем в parsed_files (дедупликация через upsert при парсинге)
2. Из найденных записей создаем динамические entities (группируем + merge)
3. Возвращаем в едином формате entity
"""
import logging
import re
import os
import asyncpg
from typing import List, Dict, Any, Optional, Set
from opensearchpy import AsyncOpenSearch
from opensearchpy.exceptions import NotFoundError
from fastapi import HTTPException
from models import SearchRequest, SearchResult
from config import settings
from services.dynamic_entity_builder import DynamicEntityBuilder, _is_valid_email
from date_formatter import format_dates_in_response

logger = logging.getLogger(__name__)

# Таблицы для конвертации кириллических букв номерных знаков ↔ латинские аналоги
_CYR_TO_LAT = str.maketrans("АВЕКМНОРСТУХ", "ABEKMHOPCTYX")
_LAT_TO_CYR = str.maketrans("ABEKMHOPCTYX", "АВЕКМНОРСТУХ")


def _plate_variants(plate: str) -> List[str]:
    """Вернуть варианты номера с кириллицей и латиницей (для поиска без учёта раскладки)."""
    cyr = plate.translate(_LAT_TO_CYR)
    lat = plate.translate(_CYR_TO_LAT)
    return list({plate, cyr, lat})


class UnifiedSearchService:
    """
    Unified search in parsed_files with dynamic entity building.

    Scenario:
    - User searches for phone/email/name
    - Search parsed_files (deduplicated via upsert at parse time)
    - Build dynamic entities from results (group + merge)
    """

    def __init__(self, opensearch_client: AsyncOpenSearch):
        self.client = opensearch_client
        self.parsed_files_index = "parsed_files*"
        self.db_url = os.getenv("DB_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")

    async def get_files_metadata(self, raw_file_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """
        Get file metadata from PostgreSQL for multiple raw_file_ids.

        Args:
            raw_file_ids: List of raw file UUIDs

        Returns:
            Dict mapping raw_file_id -> {file_name, file_description, display_name}
        """
        if not raw_file_ids:
            return {}

        try:
            conn = await asyncpg.connect(self.db_url)
            try:
                rows = await conn.fetch("""
                    SELECT
                        id::text as raw_file_id,
                        file_name,
                        file_description,
                        COALESCE(file_description, file_name) as display_name,
                        file_group
                    FROM raw_files
                    WHERE id = ANY($1::uuid[])
                """, raw_file_ids)

                result = {}
                for row in rows:
                    result[row['raw_file_id']] = {
                        'file_name': row['file_name'],
                        'file_description': row['file_description'],
                        'display_name': row['display_name'],
                        'file_group': row['file_group']
                    }

                logger.info(f"[DB] Fetched metadata for {len(result)}/{len(raw_file_ids)} files")
                return result
            finally:
                await conn.close()
        except Exception as e:
            logger.error(f"[DB] Error fetching files metadata: {e}", exc_info=True)
            return {}

    @staticmethod
    def _normalize_phone(phone: str) -> str:
        """
        Normalize phone number to E.164 format (+7XXXXXXXXXX).
        Handles various input formats:
        - 89001234567
        - 9001234567
        - +79001234567
        - +7 (900) 123-45-67
        - 7 900 123 45 67
        """
        # Убираем все нечисловые символы кроме +
        digits = re.sub(r'[^\d+]', '', phone)
        # Убираем + и оставляем только цифры для нормализации
        digits_only = re.sub(r'\D', '', phone)

        # Российские номера (11 цифр)
        if digits_only.startswith('8') and len(digits_only) == 11:
            return '+7' + digits_only[1:]
        elif digits_only.startswith('7') and len(digits_only) == 11:
            return '+' + digits_only
        # 10 цифр без кода страны
        elif len(digits_only) == 10:
            return '+7' + digits_only
        # Уже нормализованный номер
        elif digits.startswith('+') and len(digits_only) == 11:
            return '+' + digits_only
        # Для других форматов пытаемся найти 10-11 цифр подряд
        elif len(digits_only) >= 10:
            # Берем последние 10 цифр и добавляем +7
            return '+7' + digits_only[-10:]
        else:
            # Возвращаем как есть, если не смогли распознать
            return phone

    async def search_unified(
        self,
        request: SearchRequest,
        include_raw: bool = False,
        fallback_threshold: int = 3
    ) -> Dict[str, Any]:
        """
        Unified search in parsed_files.

        Args:
            request: Search parameters (phone, email, name, person_id)
            include_raw: Kept for backward compatibility (ignored)
            fallback_threshold: Kept for backward compatibility (ignored)

        Returns:
            {
                "entities": { ... },  # Empty stub for backward compat
                "parsed_files": { ... },
                "source": "parsed_files_only" | "none"
            }
        """
        # Validate at least one search parameter
        if not any([request.phone, request.name, request.email, request.person_id, request.address, request.snils, request.ipn, request.driver_license, getattr(request, "passport", None), getattr(request, "telegram_username", None), getattr(request, "vin", None), getattr(request, "license_plate", None)]):
            raise HTTPException(
                status_code=400,
                detail="Необходимо передать хотя бы один параметр поиска: name, phone, email, person_id, address, snils, ipn, driver_license, passport, telegram_username, vin или license_plate"
            )

        result = {}

        # Empty entities stub for backward compatibility
        result["entities"] = {
            "total": 0,
            "results": [],
            "page": request.page,
            "page_size": request.page_size,
            "total_pages": 0
        }

        # Search in parsed_files
        try:
            parsed_files_result = await self._search_in_index(
                index=self.parsed_files_index,
                request=request,
            )
            result["parsed_files"] = parsed_files_result
            logger.info(f"[PARSED_FILES] Found {parsed_files_result['total']} results")
        except NotFoundError:
            logger.warning(f"Index '{self.parsed_files_index}' not found")
            result["parsed_files"] = None
        except Exception as e:
            logger.error(f"Error searching parsed_files: {e}", exc_info=True)
            result["parsed_files"] = None

        # Determine source
        parsed_files_data = result.get("parsed_files") or {}
        if parsed_files_data.get("total", 0) > 0:
            result["source"] = "parsed_files_only"
        else:
            result["source"] = "none"

        return result

    async def search_with_dynamic_entities(
        self,
        request: SearchRequest,
        max_results: int = 100
    ) -> Dict[str, Any]:
        """
        Поиск в parsed_files с созданием динамических entities.

        Логика:
        1. Ищем в parsed_files
        2. Из найденных записей создаем динамические entities (группируем + merge)
        3. Возвращаем в едином формате entity

        Args:
            request: Параметры поиска
            max_results: Максимум записей из parsed_files для обработки

        Returns:
            {
                "results": List[entity-like objects],
                "total": int,
                "has_real_entities": bool,
                "has_dynamic_entities": bool
            }
        """
        results = []
        has_dynamic_entities = False

        try:
            # Ищем в parsed_files с увеличенным лимитом
            parsed_request = SearchRequest(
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
                page_size=max_results  # Берем больше для группировки
            )

            parsed_result = await self._search_in_index(
                index=self.parsed_files_index,
                request=parsed_request,
            )

            if parsed_result['total'] > 0:
                logger.info(f"[PARSED_FILES] Found {parsed_result['total']} records")

                # Преобразуем SearchResult в dict
                # SearchResult это Pydantic модель с полями: id, source, score (не _id, _source, _score!)
                parsed_records = [
                    {'_id': hit.id, '_source': hit.source}
                    for hit in parsed_result['results']
                ]

                # Post-filter by house/apartment number when searching by address.
                # OpenSearch full-text search may return records where only the city
                # or street matches; this step enforces exact house/apt matching.
                if request.address:
                    addr_components = self._parse_address_components(request.address)
                    if addr_components:
                        before_count = len(parsed_records)
                        parsed_records = self._filter_records_by_address_components(
                            parsed_records, addr_components
                        )
                        logger.info(
                            f"[ADDRESS_FILTER] {before_count} → {len(parsed_records)} records "
                            f"after filtering by components: {addr_components}"
                        )

                # Расширение по всем сильным идентификаторам (phone + email + snils + ipn).
                # Запускаем для ЛЮБОГО сильного поиска — гарантирует симметрию:
                # поиск по телефону и поиск по email для одного человека вернут одно и то же.
                # При поиске только по имени или адресу не расширяем:
                # телефон из записей может принадлежать другому человеку (напр., rosreestr).
                is_strong_search = bool(request.phone or request.email or request.snils or request.ipn)
                if is_strong_search:
                    parsed_records = await self._expand_by_shared_identifiers(
                        initial_records=parsed_records,
                        max_results=max_results
                    )

                # Определяем поле для группировки на основе типа поиска
                group_by_field = None
                if request.phone:
                    group_by_field = 'phone'
                elif request.email:
                    group_by_field = 'email'
                elif request.address:
                    group_by_field = 'phone'
                # Для поиска по имени или person_id не группируем

                # Получаем метаданные файлов для source_files
                unique_file_ids = list(set(
                    r['_source'].get('raw_file_id')
                    for r in parsed_records
                    if r.get('_source', {}).get('raw_file_id')
                ))
                files_metadata = await self.get_files_metadata(unique_file_ids) if unique_file_ids else {}

                # Создаем динамические entities с правильной группировкой
                dynamic_entities = DynamicEntityBuilder.build_dynamic_entities(
                    parsed_records,
                    group_by_field=group_by_field,
                    files_metadata=files_metadata
                )

                # Финальный merge-pass: объединяем сущности, делящие телефон/email/снилс/ИНН.
                # Нужно для случая когда разные group_by-ключи создали отдельные entity,
                # но реально это один человек (напр., запись с email и без — по телефону).
                if is_strong_search and len(dynamic_entities) > 1:
                    dynamic_entities = DynamicEntityBuilder.merge_connected_entities(dynamic_entities)

                results.extend(dynamic_entities)
                has_dynamic_entities = True

                logger.info(f"[DYNAMIC] Created {len(dynamic_entities)} dynamic entities (grouped by: {group_by_field or 'all_fields'})")

        except Exception as e:
            logger.error(f"Error searching parsed_files: {e}", exc_info=True)

        # Пагинация (берем только нужную страницу)
        total = len(results)
        from_index = (request.page - 1) * request.page_size
        to_index = from_index + request.page_size
        paginated_results = results[from_index:to_index]

        source = "dynamic_entities" if has_dynamic_entities else "none"

        return {
            "results": paginated_results,
            "total": total,
            "page": request.page,
            "page_size": request.page_size,
            "total_pages": (total + request.page_size - 1) // request.page_size,
            "has_real_entities": False,
            "has_dynamic_entities": has_dynamic_entities,
            "source": source
        }

    async def _expand_by_shared_identifiers(
        self,
        initial_records: List[Dict[str, Any]],
        max_results: int = 100
    ) -> List[Dict[str, Any]]:
        """
        Расширяет список записей по ВСЕМ сильным идентификаторам (phone + email + snils + ipn),
        найденным в начальных записях.

        Гарантирует симметрию: поиск по телефону и поиск по email для одного человека
        вернут одинаковый набор записей.

        Args:
            initial_records: Начальные записи из parsed_files (формат {'_id': ..., '_source': ...})
            max_results: Максимум записей

        Returns:
            Расширенный список записей (initial + найденные по всем идентификаторам), без дубликатов
        """
        found_phones: Set[str] = set()
        found_emails: Set[str] = set()
        found_snils: Set[str] = set()
        found_ipn: Set[str] = set()

        for record in initial_records:
            source = record.get('_source', record)

            phone = source.get('phone')
            if phone:
                found_phones.add(self._normalize_phone(str(phone)))

            email = source.get('email')
            if email and _is_valid_email(str(email).strip()):
                found_emails.add(str(email).lower().strip())

            snils = source.get('snils')
            if snils:
                found_snils.add(str(snils))

            ipn = source.get('ipn')
            if ipn:
                found_ipn.add(str(ipn))

            additional = source.get('additional_data', {})
            if isinstance(additional, dict):
                for key in DynamicEntityBuilder.PHONE_KEYS_IN_ADDITIONAL_DATA:
                    val = additional.get(key)
                    if isinstance(val, dict):
                        val = val.get("value")
                    if val:
                        found_phones.add(self._normalize_phone(str(val)))

                for key in DynamicEntityBuilder.EMAIL_KEYS_IN_ADDITIONAL_DATA:
                    val = additional.get(key)
                    if isinstance(val, dict):
                        val = val.get("value")
                    if val and _is_valid_email(str(val).strip()):
                        found_emails.add(str(val).lower().strip())

        if not any([found_phones, found_emails, found_snils, found_ipn]):
            logger.info("[EXPAND] No strong identifiers found in initial records, skipping expansion")
            return initial_records

        logger.info(
            f"[EXPAND] Expanding: phones={len(found_phones)}, emails={len(found_emails)}, "
            f"snils={len(found_snils)}, ipn={len(found_ipn)}"
        )

        should_clauses = []

        if found_phones:
            phones_list = list(found_phones)
            should_clauses.append({"terms": {"phone.keyword": phones_list}})
            should_clauses.append({"terms": {"phone": phones_list}})

        if found_emails:
            emails_list = list(found_emails)
            should_clauses.append({"terms": {"email.keyword": emails_list}})
            should_clauses.append({"terms": {"email": emails_list}})
            for _key in DynamicEntityBuilder.EMAIL_KEYS_IN_ADDITIONAL_DATA:
                should_clauses.append({"terms": {f"additional_data.{_key}.keyword": emails_list}})

        if found_snils:
            snils_list = list(found_snils)
            should_clauses.append({"terms": {"snils.keyword": snils_list}})
            should_clauses.append({"terms": {"snils": snils_list}})

        if found_ipn:
            ipn_list = list(found_ipn)
            should_clauses.append({"terms": {"ipn.keyword": ipn_list}})
            should_clauses.append({"terms": {"ipn": ipn_list}})

        all_records: Dict[str, Dict[str, Any]] = {rec['_id']: rec for rec in initial_records}

        query = {
            "query": {
                "bool": {
                    "should": should_clauses,
                    "minimum_should_match": 1,
                    "must_not": [{"term": {"is_source_only": True}}],
                }
            },
            "size": max_results
        }

        try:
            resp = await self.client.search(index=self.parsed_files_index, body=query)
            hits = resp.get("hits", {}).get("hits", [])
            new_count = 0
            for hit in hits:
                doc_id = hit.get("_id")
                if doc_id and doc_id not in all_records:
                    all_records[doc_id] = {
                        '_id': doc_id,
                        '_source': format_dates_in_response(hit.get("_source", {}))
                    }
                    new_count += 1
            logger.info(f"[EXPAND] Found {len(hits)} records, {new_count} new (total: {len(all_records)})")
        except Exception as e:
            logger.error(f"[EXPAND] Expansion search failed: {e}", exc_info=True)

        return list(all_records.values())

    async def _search_in_index(
        self,
        index: str,
        request: SearchRequest,
    ) -> Dict[str, Any]:
        """
        Search in specific index.

        Args:
            index: Index pattern (e.g. "parsed_files*")
            request: Search parameters

        Returns:
            {
                "total": int,
                "results": List[SearchResult],
                "page": int,
                "page_size": int,
                "total_pages": int
            }
        """
        # Build query
        query = self._build_query(request)

        # Pagination
        from_index = (request.page - 1) * request.page_size
        query["from"] = from_index
        query["size"] = request.page_size

        # DETAILED LOGGING для диагностики проблемы поиска по имени
        import json
        logger.info(
            f"[{index}] Searching with params: phone={request.phone}, email={request.email}, "
            f"name={request.name}, birthday={getattr(request,'birthday',None)}, "
            f"passport={'***' if getattr(request,'passport',None) else None}, "
            f"gender={getattr(request,'gender',None)}, city={getattr(request,'city',None)}, "
            f"birthday_from={getattr(request,'birthday_from',None)}, birthday_to={getattr(request,'birthday_to',None)}, "
            f"address={request.address}, snils={request.snils}, ipn={request.ipn}"
        )
        logger.info(f"[{index}] Generated query: {json.dumps(query, ensure_ascii=False, indent=2)}")

        # Execute search
        resp = await self.client.search(index=index, body=query)

        # Parse results
        hits = resp.get("hits", {}).get("hits", [])
        total_count = resp.get("hits", {}).get("total", {}).get("value", 0)

        # Log результаты
        logger.info(f"[{index}] Found {total_count} results")

        # Дедупликация по _id: один и тот же документ может прийти из нескольких
        # физических индексов при wildcard-поиске (parsed_files*)
        seen_ids: set = set()
        unique_hits = []
        for hit in hits:
            doc_id = hit.get("_id")
            if doc_id not in seen_ids:
                seen_ids.add(doc_id)
                unique_hits.append(hit)

        if len(unique_hits) < len(hits):
            logger.info(f"[{index}] Deduplicated {len(hits) - len(unique_hits)} cross-index duplicates")

        results = [
            SearchResult(
                _id=hit.get("_id"),
                _source=format_dates_in_response(hit.get("_source")),
                _score=hit.get("_score")
            )
            for hit in unique_hits
        ]

        total_pages = (total_count + request.page_size - 1) // request.page_size

        return {
            "total": total_count,
            "results": results,
            "page": request.page,
            "page_size": request.page_size,
            "total_pages": total_pages
        }

    def _build_query(self, request: SearchRequest) -> Dict[str, Any]:
        """
        Build OpenSearch query for parsed_files.

        Args:
            request: Search parameters

        Returns:
            OpenSearch query dict
        """
        # Special case: search by ID only
        if request.person_id and not (request.phone or request.name or request.email):
            return {"query": {"ids": {"values": [request.person_id]}}}

        must_clauses = []

        # Phone search (single value fields)
        if request.phone:
            normalized_phone = self._normalize_phone(request.phone)
            logger.debug(f"Phone normalized: {request.phone} -> {normalized_phone}")

            must_clauses.append({
                "bool": {
                    "should": [
                        {"term": {"phone.keyword": normalized_phone}},
                        {"term": {"phone": normalized_phone}}
                    ],
                    "minimum_should_match": 1
                }
            })

        # Email search
        if request.email:
            email_lower = request.email.strip().lower()

            # Build email should-clauses covering both index types:
            # - New indices: email is pure keyword → "email" field
            # - Legacy index: email is text+keyword → "email.keyword" sub-field
            # Note: additional_data has "enabled: false" in new indices (not indexed),
            # so additional_data.*.keyword clauses only help legacy index.
            email_ad_keys = [
                "Майл", "email", "Email", "EMAIL", "e-mail", "E-mail", "E-Mail",
                "почта", "Почта", "mail", "Mail", "MAIL", "эл.почта", "Эл.почта"
            ]
            email_should = [
                # New indices (pure keyword field)
                {"term": {"email": {"value": email_lower, "boost": 10.0, "case_insensitive": True}}},
                # Legacy index (keyword sub-field)
                {"term": {"email.keyword": {"value": email_lower, "boost": 10.0, "case_insensitive": True}}},
            ]
            # Legacy index: additional_data is dynamic:true there, so .keyword sub-fields exist
            for ad_key in email_ad_keys:
                email_should.append({"term": {f"additional_data.{ad_key}.keyword": {"value": email_lower, "case_insensitive": True}}})

            # Search all known email keys in additional_data (same set as DynamicEntityBuilder)
            _email_ad_keys = [
                "Майл", "email", "Email", "EMAIL", "e-mail", "E-mail", "E-Mail",
                "почта", "Почта", "mail", "Mail", "MAIL", "эл.почта", "Эл.почта"
            ]
            email_should = [
                {"term": {"email.keyword": {"value": email_lower, "boost": 10.0}}},
                {"term": {"email": {"value": email_lower, "boost": 10.0}}},
            ]
            for _key in _email_ad_keys:
                email_should.append(
                    {"term": {f"additional_data.{_key}.keyword": {"value": email_lower, "boost": 5.0}}}
                )

            must_clauses.append({
                "bool": {
                    "should": email_should,
                    "minimum_should_match": 1
                }
            })

        # Name search
        if request.name:
            name_clauses = self._build_name_query(request.name)
            must_clauses.extend(name_clauses)

        # SNILS search (single value)
        if request.snils:
            snils_cleaned = re.sub(r'\D', '', request.snils.strip())
            snils_variants = [snils_cleaned]
            if len(snils_cleaned) == 11:
                snils_variants.append(f"{snils_cleaned[:3]}-{snils_cleaned[3:6]}-{snils_cleaned[6:9]} {snils_cleaned[9:]}")
            must_clauses.append({
                "bool": {
                    "should": [
                        {"terms": {"snils.keyword": snils_variants}},
                        {"terms": {"snils": snils_variants}}
                    ],
                    "minimum_should_match": 1
                }
            })

        # IPN (INN) search (single value)
        if request.ipn:
            ipn_cleaned = re.sub(r'\D', '', request.ipn.strip())
            must_clauses.append({
                "bool": {
                    "should": [
                        {"term": {"ipn.keyword": ipn_cleaned}},
                        {"term": {"ipn": ipn_cleaned}}
                    ],
                    "minimum_should_match": 1
                }
            })

        # Driver license search
        if request.driver_license:
            dl_cleaned = re.sub(r'[\s\-]', '', request.driver_license.strip()).upper()
            must_clauses.append({"term": {"driver_license": dl_cleaned}})

        # VIN search
        if getattr(request, "vin", None):
            vin_cleaned = re.sub(r'\s', '', request.vin.strip()).upper()
            must_clauses.append({"bool": {"should": [
                {"term": {"vin.keyword": vin_cleaned}},
                {"term": {"vin": vin_cleaned}},
                {"term": {"additional_data.vin.keyword": vin_cleaned}},
                {"term": {"additional_data.vin": vin_cleaned}},
            ], "minimum_should_match": 1}})

        # License plate search (with Cyrillic/Latin variant matching)
        if getattr(request, "license_plate", None):
            plate_cleaned = re.sub(r'\s', '', request.license_plate.strip()).upper()
            plate_variants = _plate_variants(plate_cleaned)
            plate_should = []
            for pv in plate_variants:
                for field in ["license_plate.keyword", "license_plate",
                               "additional_data.license_plate.keyword", "additional_data.license_plate",
                               "additional_data.car_num.keyword", "additional_data.car_num",
                               "additional_data.car_number.keyword", "additional_data.car_number"]:
                    plate_should.append({"term": {field: pv}})
            must_clauses.append({"bool": {"should": plate_should, "minimum_should_match": 1}})

        # Address search (only parsed_files, entities skipped in search_with_dynamic_entities)
        if request.address:
            address_lower = request.address.strip().lower()

            # When house/apartment number is present in the query, raise minimum_should_match
            # to reduce false positives (e.g. кв.47 matching д.47 in a different record).
            addr_components = self._parse_address_components(request.address)
            has_house_or_apt = bool(addr_components.get('house') or addr_components.get('apartment'))
            fuzzy_threshold = "90%" if has_house_or_apt else "85%"

            # additional_data keys that may contain addresses
            address_ad_keys = [
                "Адрес", "address", "Address", "ADDRESS",
                # Numbered variants: "Адрес 1", "Адрес 2" etc.
                *[f"Адрес {i}" for i in range(1, 6)],
                *[f"адрес {i}" for i in range(1, 6)],
                *[f"Address {i}" for i in range(1, 6)],
                "адрес регистрации", "Адрес регистрации", "registration_address",
                "адрес проживания", "Адрес проживания", "living_address",
                "домашний адрес", "Домашний адрес", "home_address",
                "адрес прописки", "Адрес прописки",
                "фактический адрес", "Фактический адрес",
                "юридический адрес", "Юридический адрес",
                "рабочий адрес", "Рабочий адрес", "work_address",
            ]

            should_clauses = [
                # Direct address field
                {"match_phrase": {"address": {"query": address_lower, "boost": 10.0}}},
                {"match": {"address": {"query": address_lower, "boost": 5.0, "minimum_should_match": fuzzy_threshold}}},
            ]

            # additional_data address fields (match for long text addresses)
            for ad_key in address_ad_keys:
                should_clauses.append(
                    {"match": {f"additional_data.{ad_key}": {"query": address_lower, "boost": 3.0, "minimum_should_match": fuzzy_threshold}}}
                )
                should_clauses.append(
                    {"match_phrase": {f"additional_data.{ad_key}": {"query": address_lower, "boost": 6.0}}}
                )

            must_clauses.append({
                "bool": {
                    "should": should_clauses,
                    "minimum_should_match": 1
                }
            })

        # Person ID search
        if request.person_id:
            must_clauses.append({
                "bool": {
                    "should": [
                        {"term": {"_id": request.person_id}},
                        {"term": {"additional_data.id": request.person_id}}
                    ],
                    "minimum_should_match": 1
                }
            })

        # Birthday (exact match, multiple formats)
        if getattr(request, "birthday", None):
            birthday_val = request.birthday.strip()
            # Normalize: try to support DD.MM.YYYY → YYYY-MM-DD
            birthday_variants = [birthday_val]
            try:
                from datetime import datetime as _dt
                for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
                    try:
                        parsed = _dt.strptime(birthday_val, fmt)
                        birthday_variants += [
                            parsed.strftime("%Y-%m-%d"),
                            parsed.strftime("%d.%m.%Y"),
                            parsed.strftime("%d/%m/%Y"),
                        ]
                        break
                    except ValueError:
                        pass
            except Exception:
                pass
            birthday_variants = list(dict.fromkeys(birthday_variants))  # deduplicate, preserve order
            must_clauses.append({
                "bool": {
                    "should": [
                        {"terms": {"birthday": birthday_variants}},
                        {"terms": {"birthday.keyword": birthday_variants}},
                    ],
                    "minimum_should_match": 1
                }
            })

        # Birthday range filter (birthday_from / birthday_to)
        birthday_from = getattr(request, "birthday_from", None)
        birthday_to = getattr(request, "birthday_to", None)
        if birthday_from or birthday_to:
            range_params: dict = {"format": "yyyy-MM-dd||dd.MM.yyyy||dd/MM/yyyy"}
            if birthday_from:
                range_params["gte"] = birthday_from
            if birthday_to:
                range_params["lte"] = birthday_to
            must_clauses.append({"range": {"birthday": range_params}})

        # Passport (series + number): search indexed `passport` / `passports` fields
        if getattr(request, "passport", None):
            passport_val = request.passport.strip()
            # Normalize: "4510123456" → "4510 123456"
            passport_nospace = re.sub(r'\s+', '', passport_val)
            if len(passport_nospace) == 10 and passport_nospace.isdigit() and ' ' not in passport_val:
                passport_normalized = f"{passport_nospace[:4]} {passport_nospace[4:]}"
            else:
                passport_normalized = passport_val

            must_clauses.append({
                "bool": {
                    "should": [
                        {"term": {"passport": passport_normalized}},
                        {"term": {"passports": passport_normalized}},
                    ],
                    "minimum_should_match": 1
                }
            })

        # Gender filter
        if getattr(request, "gender", None):
            gender_val = request.gender.strip().lower()
            # Support Russian aliases
            gender_map = {
                "м": "male", "мужской": "male", "муж": "male",
                "ж": "female", "женский": "female", "жен": "female",
            }
            gender_normalized = gender_map.get(gender_val, gender_val)
            must_clauses.append({
                "bool": {
                    "should": [
                        {"term": {"gender.keyword": gender_normalized}},
                        {"term": {"gender": gender_normalized}},
                        # also match Russian values stored in index
                        {"term": {"gender.keyword": gender_val}},
                        {"term": {"gender": gender_val}},
                    ],
                    "minimum_should_match": 1
                }
            })

        # City filter
        if getattr(request, "city", None):
            city_val = request.city.strip()
            city_lower = city_val.lower()
            must_clauses.append({
                "bool": {
                    "should": [
                        {"term": {"city.keyword": city_val}},
                        {"term": {"city.keyword": city_lower}},
                        {"match": {"city": {"query": city_val, "minimum_should_match": "90%"}}},
                    ],
                    "minimum_should_match": 1
                }
            })

        return {"query": {"bool": {"must": must_clauses}}}

    # -------------------------------------------------------------------------
    # Address component helpers
    # -------------------------------------------------------------------------

    # Generic address words that are NOT specific enough to identify a location.
    # Used to extract meaningful (city/street) tokens for post-filtering.
    _GENERIC_ADDRESS_WORDS = {
        'город', 'гор', 'область', 'обл', 'район', 'р-н', 'округ', 'окр',
        'улица', 'ул', 'переулок', 'пер', 'проспект', 'пр', 'бульвар', 'бул',
        'шоссе', 'площадь', 'пл', 'набережная', 'наб', 'тупик', 'аллея',
        'проезд', 'микрорайон', 'мкр', 'поселок', 'пос', 'село', 'деревня',
        'дом', 'квартира', 'кв', 'офис', 'строение', 'стр', 'корпус', 'кор',
        'литера', 'лит', 'этаж',
    }

    def _parse_address_components(self, address: str) -> dict:
        """
        Parse house/apartment numbers and significant location tokens from an
        address query string.

        Supported house formats : д.12, д 12, дом 12, д.12а, д.12/14
                                  and trailing number after comma: "Матросова, 5"
        Supported apartment formats: кв.47, кв 47, квартира 47, кв.47а

        Returns a dict with optional keys:
          'house', 'apartment' (lowercased strings)
          'street_tokens'      (set of significant words: city + street name)
          'house_no_prefix'    (True when house number parsed without "д." prefix)
        """
        components: dict = {}

        house_match = re.search(
            r'\bд(?:ом)?\.?\s*(\d+[а-яёa-z]?(?:[\/\-]\d+)?)',
            address,
            re.IGNORECASE | re.UNICODE,
        )
        if house_match:
            components['house'] = house_match.group(1).lower()
        else:
            # Fallback: trailing number after comma/space (e.g. "Матросова, 5")
            trailing_match = re.search(
                r'[,\s]+(\d+[а-яёa-z]?(?:[\/\-]\d+)?)\s*$',
                address,
                re.IGNORECASE | re.UNICODE,
            )
            if trailing_match:
                components['house'] = trailing_match.group(1).lower()
                components['house_no_prefix'] = True

        apt_match = re.search(
            r'\bкв(?:артира)?\.?\s*(\d+[а-яёa-z]?)',
            address,
            re.IGNORECASE | re.UNICODE,
        )
        if apt_match:
            components['apartment'] = apt_match.group(1).lower()

        # Extract significant tokens (city + street name) for strict post-filtering.
        # Skip generic structural words (улица, переулок, дом, etc.) and pure digits.
        all_tokens = re.findall(r'[а-яёa-z]+', address.lower())
        street_tokens = {
            t for t in all_tokens
            if len(t) > 2 and t not in self._GENERIC_ADDRESS_WORDS
        }
        if street_tokens:
            components['street_tokens'] = street_tokens

        return components

    # Минимальные маркеры адреса для fallback-сканирования значений additional_data
    _ADDRESS_VALUE_MARKERS = ('д.', 'д ', 'дом ', 'кв.', 'кв ', 'ул.', 'ул ', 'улица ',
                              'пр.', 'проспект ', 'пер.', 'переулок ', 'стр.', 'корп.')

    def _record_address_fields(self, source: dict) -> list:
        """
        Collect all address-like string values from a parsed_files record source.

        Priority order:
        1. Main 'address' field.
        2. Known address keys in 'additional_data' (exact + numbered variants).
        3. Fallback: any string value in 'additional_data' that contains a typical
           Russian address marker (д., кв., ул., …).  This covers the case when the
           address was stored under an arbitrary CSV column name (e.g. "Col3",
           "Место проживания") that is not in the known-key list.
        """
        result = []
        seen: set = set()  # deduplicate values

        def _add(val: str) -> None:
            if val and val not in seen:
                seen.add(val)
                result.append(val)

        if source.get('address'):
            _add(str(source['address']))

        additional = source.get('additional_data') or {}
        if isinstance(additional, dict):
            addr_keys_lower = {
                'адрес', 'address', 'адрес регистрации', 'registration_address',
                'адрес проживания', 'living_address', 'домашний адрес', 'home_address',
                'адрес прописки', 'фактический адрес', 'юридический адрес',
                'рабочий адрес', 'work_address',
            }
            fallback_candidates = []
            for key, value in additional.items():
                if not value or not isinstance(value, str):
                    continue
                key_lower = key.lower()
                # Match exact keys OR numbered variants: "Адрес 1", "Адрес 2", "address 1" etc.
                if (key_lower in addr_keys_lower
                        or key_lower.startswith('адрес ')
                        or key_lower.startswith('address ')):
                    _add(value)
                else:
                    fallback_candidates.append(value)

            # Fallback: scan remaining values for address markers.
            # Only applied when no address was found through known keys.
            if not result:
                val_lower_markers = self._ADDRESS_VALUE_MARKERS
                for val in fallback_candidates:
                    val_lower = val.lower()
                    if any(m in val_lower for m in val_lower_markers):
                        _add(val)

        return result

    def _address_matches_components(self, address_str: str, components: dict) -> bool:
        """
        Return True if address_str satisfies ALL of:
          1. Contains the exact house number (if provided).
          2. Contains the exact apartment number (if provided).
          3. Contains ALL significant location tokens — city + street name —
             extracted from the original query (street_tokens key).

        Uses a negative-lookahead after house/apt numbers to avoid partial matches:
        e.g. house='12' must not match 'д.123' or 'д.120'.
        """
        addr = address_str.lower()

        if 'house' in components:
            house = re.escape(components['house'])
            house_patterns = [
                rf'\bд(?:ом)?\.?\s*{house}(?!\d)',              # д.30, дом 30
                rf',\s*{house}[а-яёa-z]?\s*(?:,|/|\s|$)',       # , 30, или , 30а в конце
            ]
            if not any(re.search(p, addr, re.IGNORECASE | re.UNICODE) for p in house_patterns):
                return False

        if 'apartment' in components:
            apt = re.escape(components['apartment'])
            if not re.search(
                rf'\bкв(?:артира)?\.?\s*{apt}(?!\d)',
                addr,
                re.IGNORECASE | re.UNICODE,
            ):
                return False

        # Check that every significant query token (city + street name) appears
        # in the candidate address.  This prevents "Матросова" query from matching
        # "Маяковского переулок, 5" just because the house number coincides.
        if 'street_tokens' in components:
            addr_tokens = set(re.findall(r'[а-яёa-z]+', addr))
            for token in components['street_tokens']:
                if token not in addr_tokens:
                    return False

        return True

    def _filter_records_by_address_components(
        self,
        records: list,
        components: dict,
    ) -> list:
        """
        Keep only records where at least one address field matches the given
        house/apartment components exactly.  Records with no address field at
        all are excluded (they should not have been retrieved by an address
        query in the first place).

        No-op when components is empty or has neither 'house' nor 'street_tokens'.
        """
        if not components or ('house' not in components and 'street_tokens' not in components):
            return records

        filtered = []
        for record in records:
            source = record.get('_source', {})
            addr_fields = self._record_address_fields(source)
            if not addr_fields:
                continue
            if any(self._address_matches_components(a, components) for a in addr_fields):
                filtered.append(record)
        return filtered

    def _build_name_query(self, name: str) -> List[Dict[str, Any]]:
        """
        Build query for name search.

        Поддерживает оба типа маппинга:
        - Новые индексы (parsed_files_*-*): first_name — чистый keyword (нет .keyword sub-field)
        - Legacy индекс: first_name — text + keyword (есть first_name.keyword)

        Каждое слово ищется через term по first_name И first_name.keyword,
        чтобы покрыть оба варианта маппинга.
        """
        # ЗАЩИТА: если name это список (ошибка в телеграм боте), преобразуем в строку
        if isinstance(name, list):
            name = " ".join(str(x) for x in name if x)
            logger.warning(f"Name was passed as list, converted to string: {name}")

        name_normalized = name.strip()
        name_parts = name_normalized.split()

        def _name_field_clauses(word: str, boost_keyword: float = 10.0, boost_match: float = 3.0) -> List[Dict]:
            """Should-clauses matching one word against all three name fields in both index types."""
            return [
                # Новые индексы: first_name — чистый keyword
                {"term": {"first_name": {"value": word, "boost": boost_keyword, "case_insensitive": True}}},
                {"term": {"last_name": {"value": word, "boost": boost_keyword, "case_insensitive": True}}},
                {"term": {"middle_name": {"value": word, "boost": boost_keyword * 0.8, "case_insensitive": True}}},
                # Legacy индекс: first_name.keyword — keyword sub-field
                {"term": {"first_name.keyword": {"value": word, "boost": boost_keyword, "case_insensitive": True}}},
                {"term": {"last_name.keyword": {"value": word, "boost": boost_keyword, "case_insensitive": True}}},
                {"term": {"middle_name.keyword": {"value": word, "boost": boost_keyword * 0.8, "case_insensitive": True}}},
                # Legacy индекс: match через name_analyzer (lowercase + asciifolding)
                {"match": {"first_name": {"query": word, "boost": boost_match}}},
                {"match": {"last_name": {"query": word, "boost": boost_match}}},
                {"match": {"middle_name": {"query": word, "boost": boost_match * 0.67}}},
            ]

        if len(name_parts) == 1:
            single_name = name_parts[0]
            return [{
                "bool": {
                    "should": _name_field_clauses(single_name),
                    "minimum_should_match": 1
                }
            }]

        # Multiple parts — два варианта совпадения (любой подходит):
        # Вариант 1: вся фраза целиком в одном поле (legacy text index)
        full_name_query = " ".join(name_parts)
        full_phrase_clauses = [
            {"match_phrase": {"first_name": {"query": full_name_query, "boost": 10.0}}},
            {"match_phrase": {"last_name": {"query": full_name_query, "boost": 10.0}}},
            {"match_phrase": {"middle_name": {"query": full_name_query, "boost": 8.0}}},
        ]

        # Вариант 2: каждое слово должно найтись в одном из трёх полей
        # Порядок не важен: "Иван Иванов" = "Иванов Иван"
        individual_word_clauses = []
        for word in name_parts:
            individual_word_clauses.append({
                "bool": {
                    "should": _name_field_clauses(word, boost_keyword=5.0, boost_match=2.0),
                    "minimum_should_match": 1
                }
            })

        return [{
            "bool": {
                "should": [
                    # Вариант 1: вся фраза в одном поле
                    {"bool": {"should": full_phrase_clauses, "minimum_should_match": 1}},
                    # Вариант 2: все слова распределены по полям
                    {"bool": {"must": individual_word_clauses}},
                ],
                "minimum_should_match": 1
            }
        }]

    async def search_by_identifiers_batch(
        self,
        identifiers: Dict[str, Set[str]],
        max_results: int = 1000
    ) -> List[Dict[str, Any]]:
        """
        Batch поиск по множеству идентификаторов в parsed_files.

        Оптимизация для каскадного поиска: вместо N запросов делаем 1 большой запрос с bool/should.

        Args:
            identifiers: Словарь идентификаторов по типам:
                {
                    "phone": {"+79001234567", "+79009999999", ...},
                    "email": {"ivan@mail.ru", "ivan@gmail.com", ...},
                    "snils": {"123-456-789 01", ...},
                    "ipn": {"123456789012", ...},
                    "name_birthday": {"иванов_иван|1990-01-01", ...},
                    "address": {"москва, ул. ленина, 1", ...}
                }
            max_results: Максимум результатов

        Returns:
            Список динамических entities из parsed_files
        """
        should_clauses = []

        # Phone (single value)
        if identifiers.get("phone"):
            phones_list = list(identifiers["phone"])
            should_clauses.append({"terms": {"phone.keyword": phones_list}})
            should_clauses.append({"terms": {"phone": phones_list}})

        # Email (single value + additional_data fallback)
        if identifiers.get("email"):
            emails_list = list(identifiers["email"])
            should_clauses.append({"terms": {"email.keyword": emails_list}})
            should_clauses.append({"terms": {"email": emails_list}})
            for _key in ["Майл", "email", "Email", "EMAIL", "e-mail", "E-mail", "E-Mail",
                         "почта", "Почта", "mail", "Mail", "MAIL", "эл.почта", "Эл.почта"]:
                should_clauses.append({"terms": {f"additional_data.{_key}.keyword": emails_list}})

        # SNILS
        if identifiers.get("snils"):
            snils_list = list(identifiers["snils"])
            should_clauses.append({"terms": {"snils.keyword": snils_list}})
            should_clauses.append({"terms": {"snils": snils_list}})

        # IPN
        if identifiers.get("ipn"):
            ipn_list = list(identifiers["ipn"])
            should_clauses.append({"terms": {"ipn.keyword": ipn_list}})
            should_clauses.append({"terms": {"ipn": ipn_list}})

        # Name + birthday
        if identifiers.get("name_birthday"):
            for name_birthday_key in identifiers["name_birthday"]:
                try:
                    parts = name_birthday_key.split("|")
                    if len(parts) == 2:
                        name_parts = parts[0].split("_")
                        birthday = parts[1]

                        if len(name_parts) >= 2:
                            _cap = lambda s: s[0].upper() + s[1:] if s else s
                            last_variants = list({name_parts[0], _cap(name_parts[0])})
                            first_variants = list({name_parts[1], _cap(name_parts[1])})
                            for lv in last_variants:
                                for fv in first_variants:
                                    should_clauses.append({
                                        "bool": {
                                            "must": [
                                                {"term": {"last_name": {"value": lv, "case_insensitive": True}}},
                                                {"term": {"first_name": {"value": fv, "case_insensitive": True}}},
                                                {"term": {"birthday": birthday}}
                                            ]
                                        }
                                    })
                except Exception as e:
                    logger.warning(f"Failed to parse name_birthday key: {name_birthday_key}: {e}")
                    continue

        # Address (single value)
        if identifiers.get("address"):
            addresses_list = list(identifiers["address"])
            should_clauses.append({"terms": {"address.keyword": addresses_list}})

        # VIN
        if identifiers.get("vin"):
            vins_list = list(identifiers["vin"])
            should_clauses.append({"terms": {"vin.keyword": vins_list}})
            should_clauses.append({"terms": {"vin": vins_list}})
            should_clauses.append({"terms": {"additional_data.vin.keyword": vins_list}})
            should_clauses.append({"terms": {"additional_data.vin": vins_list}})

        # License plate (with Cyrillic/Latin variant matching)
        if identifiers.get("license_plate"):
            plates_set: Set[str] = set()
            for p in identifiers["license_plate"]:
                plates_set.update(_plate_variants(p))
            plates_list = list(plates_set)
            for field in ["license_plate.keyword", "license_plate",
                           "additional_data.license_plate.keyword", "additional_data.license_plate",
                           "additional_data.car_num.keyword", "additional_data.car_num",
                           "additional_data.car_number.keyword", "additional_data.car_number"]:
                should_clauses.append({"terms": {field: plates_list}})

        if not should_clauses:
            logger.warning("[BATCH] No identifiers provided for batch search")
            return []

        query = {
            "query": {
                "bool": {
                    "should": should_clauses,
                    "minimum_should_match": 1
                }
            },
            "size": max_results
        }

        logger.info(f"[BATCH] Searching parsed_files with {len(should_clauses)} should clauses, max_results={max_results}")

        results = []
        try:
            resp = await self.client.search(index=self.parsed_files_index, body=query)
            hits = resp.get("hits", {}).get("hits", [])

            logger.info(f"[BATCH] Found {len(hits)} results in parsed_files")

            parsed_records = [{"_id": h["_id"], "_source": h["_source"]} for h in hits]

            if parsed_records:
                # Получаем метаданные файлов для source_files
                unique_file_ids = list(set(
                    r['_source'].get('raw_file_id')
                    for r in parsed_records
                    if r.get('_source', {}).get('raw_file_id')
                ))
                files_metadata = await self.get_files_metadata(unique_file_ids) if unique_file_ids else {}

                dynamic_entities = DynamicEntityBuilder.build_dynamic_entities(
                    parsed_records,
                    group_by_field=None,
                    files_metadata=files_metadata
                )
                results.extend(dynamic_entities)
                logger.info(f"[BATCH] Created {len(dynamic_entities)} dynamic entities")
        except Exception as e:
            logger.error(f"[BATCH] Error searching parsed_files: {e}", exc_info=True)

        logger.info(f"[BATCH] Total results: {len(results)}")
        return results

    async def search_all_raw(
        self,
        request: SearchRequest,
        batch_size: int = 1000,
        max_records: int = 500_000,
    ) -> tuple:
        """
        Iterate ALL matching records via search_after (no cascade, no entity merging).
        Used for bulk export. Returns (total_count, list_of_source_dicts).

        Each source dict contains only export-relevant fields:
        first_name, last_name, middle_name, birthday, phone, email.
        """
        query_body = self._build_query(request)
        os_query = query_body.get("query", {"match_all": {}})

        # Get total count first
        try:
            count_resp = await self.client.count(
                index=self.parsed_files_index,
                body={"query": os_query},
            )
            total = count_resp.get("count", 0)
        except Exception as e:
            logger.error(f"[EXPORT] Count failed: {e}")
            total = 0

        all_sources = []
        search_after = None

        logger.info(f"[EXPORT] Starting search_all_raw, total={total}, batch_size={batch_size}")

        while len(all_sources) < max_records:
            body: Dict[str, Any] = {
                "query": os_query,
                "size": batch_size,
                "_source": ["first_name", "last_name", "middle_name", "birthday", "phone", "email"],
                "sort": [{"_id": "asc"}],
            }
            if search_after:
                body["search_after"] = search_after

            try:
                resp = await self.client.search(
                    index=self.parsed_files_index,
                    body=body,
                    params={"request_timeout": 60},
                )
            except Exception as e:
                logger.error(f"[EXPORT] search_after batch failed: {e}", exc_info=True)
                break

            hits = resp.get("hits", {}).get("hits", [])
            if not hits:
                break

            for hit in hits:
                all_sources.append(hit.get("_source", {}))

            search_after = hits[-1].get("sort")
            logger.info(f"[EXPORT] Fetched {len(all_sources)}/{total} records")

            if len(hits) < batch_size:
                break

        return total, all_sources
