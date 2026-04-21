"""
Search service for querying OpenSearch.
Handles query building and result formatting.
"""
import logging
import re
from typing import List, Dict, Any
from opensearchpy import AsyncOpenSearch
from opensearchpy.exceptions import NotFoundError
from fastapi import HTTPException
from models import SearchRequest, SearchResult
from config import settings
from date_formatter import format_dates_in_response

logger = logging.getLogger(__name__)


class SearchService:
    """Service for searching people in OpenSearch"""

    def __init__(self, opensearch_client: AsyncOpenSearch):
        self.client = opensearch_client
        self.index_name = settings.opensearch_index

    @staticmethod
    def _normalize_phone(phone: str) -> str:
        """
        Normalize phone number - supports international formats.

        Handles:
        - Russian: 89001234567, 79001234567, 9001234567, +79001234567
        - International: +14318307639, +380501234567, etc.
        """
        # Keep + sign, remove all other non-digit characters
        cleaned = re.sub(r'[^\d+]', '', phone.strip())

        # Russian formats - normalize to +7
        digits = re.sub(r'\D', '', cleaned)  # Digits only for checking

        if digits.startswith('8') and len(digits) == 11:
            # 89001234567 -> +79001234567
            return '+7' + digits[1:]
        elif digits.startswith('7') and len(digits) == 11:
            # 79001234567 -> +79001234567
            return '+' + digits
        elif len(digits) == 10 and digits.startswith('9'):
            # 9001234567 -> +79001234567
            return '+7' + digits

        # International formats - keep as-is if already has +
        elif cleaned.startswith('+'):
            return cleaned

        # International without + - add it
        elif len(digits) >= 10:
            return '+' + digits

        # Unknown format - return as-is
        else:
            return phone

    async def search_people(self, request: SearchRequest) -> tuple[int, List[SearchResult], int, int, int]:
        """
        Search for people by name, phone, email, or person_id.
        Fetches raw records from parsed_files, deduplicates by identity,
        then paginates the deduplicated results.
        Returns (total_count, results, page, page_size, total_pages).
        """
        # Validate at least one search parameter
        if not any([request.phone, request.name, request.email, request.person_id, request.snils, request.ipn, request.driver_license]):
            raise HTTPException(
                status_code=400,
                detail="Необходимо передать хотя бы один параметр поиска: name, phone, email, person_id, snils, ipn или driver_license"
            )

        query = self._build_query(request)

        # Fetch up to 5000 raw records, deduplicate, then paginate manually.
        # This avoids showing the same person multiple times when they appear
        # across different source files with different phones/emails.
        MAX_FETCH = 5000
        query["from"] = 0
        query["size"] = MAX_FETCH

        logger.debug(f"Constructed OpenSearch query: {query}")

        try:
            resp = await self.client.search(index=self.index_name, body=query)
            hits = resp.get("hits", {}).get("hits", [])

            # Deduplicate hits by person identity, merging contact arrays
            deduplicated = self._deduplicate_hits(hits)

            # Paginate deduplicated results
            total_count = len(deduplicated)
            from_index = (request.page - 1) * request.page_size
            page_hits = deduplicated[from_index: from_index + request.page_size]

            results = [
                SearchResult(
                    _id=hit["_id"],
                    _source=format_dates_in_response(hit["_source"]),
                    _score=hit["_score"]
                )
                for hit in page_hits
            ]

            total_pages = (total_count + request.page_size - 1) // request.page_size if total_count else 0

            logger.info(f"Search completed: {total_count} unique people (page {request.page}/{total_pages})")
            return total_count, results, request.page, request.page_size, total_pages

        except NotFoundError:
            logger.error(f"Index '{self.index_name}' not found")
            raise HTTPException(
                status_code=404,
                detail=f"Индекс '{self.index_name}' не найден. Возможно, данные еще не загружены."
            )
        except Exception as e:
            logger.exception("Error during OpenSearch query")
            raise HTTPException(
                status_code=500,
                detail="Ошибка при выполнении поиска. Попробуйте позже."
            )

    def _dedup_key(self, source: Dict[str, Any]) -> str:
        """
        Generate a deduplication key for a record.
        Only email and phone are unique identifiers — same email/phone = same person.
        ФИО is NOT used: different people can share the same name.
        """
        email = (source.get("email") or "").strip().lower()
        if email:
            return f"email:{email}"

        phone = (source.get("phone") or "").strip()
        if phone:
            return f"phone:{phone}"

        return f"id:{id(source)}"

    def _deduplicate_hits(self, hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Deduplicate raw OpenSearch hits by person identity.
        Records with the same email / phone are merged:
        - emails, phones, addresses, cities, birthdays, snils, ipn → unique arrays
        - scalar fields (age, gender) → first non-null wins
        """
        groups: Dict[str, Dict[str, Any]] = {}
        order: List[str] = []

        for hit in hits:
            source = hit.get("_source", {})
            key = self._dedup_key(source)

            if key not in groups:
                merged_source = dict(source)
                merged_source["emails"] = [source["email"]] if source.get("email") else []
                merged_source["phones"] = [source["phone"]] if source.get("phone") else []
                merged_source["addresses"] = [source["address"]] if source.get("address") else []
                merged_source["cities"] = [source["city"]] if source.get("city") else []
                merged_source["birthdays"] = [source["birthday"]] if source.get("birthday") else []
                merged_source["snils"] = [source["snils"]] if source.get("snils") else []
                merged_source["ipn"] = [source["ipn"]] if source.get("ipn") else []

                groups[key] = {
                    "_id": hit.get("_id"),
                    "_score": hit.get("_score"),
                    "_source": merged_source,
                }
                order.append(key)
            else:
                ms = groups[key]["_source"]

                array_map = {
                    "emails": "email",
                    "phones": "phone",
                    "addresses": "address",
                    "cities": "city",
                    "birthdays": "birthday",
                    "snils": "snils",
                    "ipn": "ipn",
                }
                for arr_field, src_field in array_map.items():
                    val = source.get(src_field)
                    if val and val not in ms[arr_field]:
                        ms[arr_field].append(val)

                for field in ("first_name", "last_name", "middle_name", "age", "gender"):
                    if not ms.get(field) and source.get(field):
                        ms[field] = source[field]

                new_score = hit.get("_score") or 0
                if new_score > (groups[key]["_score"] or 0):
                    groups[key]["_score"] = new_score

        return [groups[k] for k in order]

    def _build_query(self, request: SearchRequest) -> Dict[str, Any]:
        """Build OpenSearch query based on search parameters"""

        # Special case: search by ID only
        if request.person_id and not (request.phone or request.name or request.email):
            return {"query": {"ids": {"values": [request.person_id]}}}

        # Build boolean query with multiple conditions
        must_clauses = []

        if request.phone:
            # Normalize phone to E.164 format and search in phone field (parsed_files uses singular)
            normalized_phone = self._normalize_phone(request.phone)
            logger.debug(f"Phone normalized: {request.phone} -> {normalized_phone}")
            must_clauses.append({"term": {"phone": normalized_phone}})

        if request.email:
            email_lower = request.email.strip().lower()
            email_ad_keys = [
                "Майл", "email", "Email", "EMAIL", "e-mail", "E-mail", "E-Mail",
                "e_mail", "почта", "Почта", "mail", "Mail", "MAIL", "эл.почта", "Эл.почта"
            ]
            email_should = [
                # New indices: email — pure keyword
                {"term": {"email": {"value": email_lower, "boost": 10.0, "case_insensitive": True}}},
                # Legacy index: email.keyword sub-field
                {"term": {"email.keyword": {"value": email_lower, "boost": 10.0, "case_insensitive": True}}},
            ]
            for ad_key in email_ad_keys:
                email_should.append({"term": {f"additional_data.{ad_key}.keyword": {"value": email_lower, "case_insensitive": True}}})
            must_clauses.append({
                "bool": {
                    "should": email_should,
                    "minimum_should_match": 1
                }
            })

        if request.name:
            name_clauses = self._build_name_query(request.name)
            must_clauses.extend(name_clauses)

        if request.snils:
            snils_cleaned = re.sub(r'\D', '', request.snils.strip())
            snils_variants = [snils_cleaned]
            if len(snils_cleaned) == 11:
                snils_variants.append(f"{snils_cleaned[:3]}-{snils_cleaned[3:6]}-{snils_cleaned[6:9]} {snils_cleaned[9:]}")
            must_clauses.append({"terms": {"snils": snils_variants}})

        if request.ipn:
            ipn_cleaned = re.sub(r'\D', '', request.ipn.strip())
            must_clauses.append({"term": {"ipn": ipn_cleaned}})

        if request.driver_license:
            dl_cleaned = re.sub(r'[\s\-]', '', request.driver_license.strip()).upper()
            must_clauses.append({"term": {"driver_license": dl_cleaned}})

        if request.person_id:
            # Search in both _id and additional_data.id fields
            must_clauses.append({
                "bool": {
                    "should": [
                        {"term": {"_id": request.person_id}},
                        {"term": {"additional_data.id": request.person_id}}
                    ],
                    "minimum_should_match": 1
                }
            })

        return {"query": {"bool": {"must": must_clauses}}}

    def _build_name_query(self, name: str) -> List[Dict[str, Any]]:
        """
        Build query for name search with normalization.
        Supports flexible name search - any word can match any name field.

        Examples:
        - "Иван" -> searches in first_name, last_name, middle_name
        - "Иван Петров" -> both words can be in any order
        - "Петров Иван Сергеевич" -> all three words match

        Uses match query with fuzzy matching for better results with Russian names.
        """
        # Normalize input: trim whitespace
        name_normalized = name.strip()
        name_parts = name_normalized.split()

        # If only one name part - search in first_name, last_name, or middle_name
        if len(name_parts) == 1:
            single_name = name_parts[0]
            logger.debug(f"Single name search: {single_name}")
            return [{
                "bool": {
                    "should": [
                        # Точное совпадение (first_name/last_name/middle_name — type: keyword в маппинге)
                        {"term": {"first_name": {"value": single_name, "boost": 10.0, "case_insensitive": True}}},
                        {"term": {"last_name": {"value": single_name, "boost": 10.0, "case_insensitive": True}}},
                        {"term": {"middle_name": {"value": single_name, "boost": 8.0, "case_insensitive": True}}},
                        # match для name_analyzer (lowercase + asciifolding)
                        {"match": {"first_name": {"query": single_name, "boost": 3.0}}},
                        {"match": {"last_name": {"query": single_name, "boost": 3.0}}},
                        {"match": {"middle_name": {"query": single_name, "boost": 2.0}}},
                    ],
                    "minimum_should_match": 1
                }
            }]

        # Multiple name parts - flexible matching
        # Try to match the full query in any of the name fields, OR match individual words across fields
        logger.debug(f"Multi-part name search with {len(name_parts)} parts: {name_parts}")

        # Объединяем все части обратно для поиска полной фразы
        full_name_query = " ".join(name_parts)

        # Вариант 1: Вся фраза целиком в одном из полей (например "Frank Miller" в first_name)
        full_phrase_clauses = [
            {"match_phrase": {"first_name": {"query": full_name_query, "boost": 10.0}}},
            {"match_phrase": {"last_name": {"query": full_name_query, "boost": 10.0}}},
            {"match_phrase": {"middle_name": {"query": full_name_query, "boost": 8.0}}}
        ]

        # Вариант 2: Каждое слово в отдельном поле (например "Иван" в first_name, "Петров" в last_name)
        # Требуем чтобы ВСЕ слова нашлись (каждое в любом из полей)
        individual_word_clauses = []
        for word in name_parts:
            individual_word_clauses.append({
                "bool": {
                    "should": [
                        # Точное совпадение (type: keyword)
                        {"term": {"first_name": {"value": word, "boost": 5.0, "case_insensitive": True}}},
                        {"term": {"last_name": {"value": word, "boost": 5.0, "case_insensitive": True}}},
                        {"term": {"middle_name": {"value": word, "boost": 4.0, "case_insensitive": True}}},
                        # match для name_analyzer
                        {"match": {"first_name": {"query": word, "boost": 2.0}}},
                        {"match": {"last_name": {"query": word, "boost": 2.0}}},
                        {"match": {"middle_name": {"query": word, "boost": 1.5}}}
                    ],
                    "minimum_should_match": 1
                }
            })

        # Комбинируем оба варианта: либо вся фраза в одном поле, либо все слова распределены по полям
        return [{
            "bool": {
                "should": [
                    # Вариант 1: вся фраза целиком
                    {
                        "bool": {
                            "should": full_phrase_clauses,
                            "minimum_should_match": 1
                        }
                    },
                    # Вариант 2: все слова должны найтись (каждое в любом поле)
                    {
                        "bool": {
                            "must": individual_word_clauses
                        }
                    }
                ],
                "minimum_should_match": 1
            }
        }]
