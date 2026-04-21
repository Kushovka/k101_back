import httpx
import logging
import os
from typing import Any, List, Dict

from services.deduplication_helper import deduplicate_search_results

logger = logging.getLogger(__name__)

class PeopleSearchClient:
    """
    Client for searching people in K101 system.

    Uses Mini-ELT Phase 2 entities index for deduplicated search results.
    Falls back to old parsed_files search if entities endpoint is not available.
    """

    def __init__(self) -> None:
        self.base_url = os.getenv("APIGW_URL", "http://gateway:8000")
        self.session: httpx.AsyncClient | None = None
        self.use_entities = True  # Use entities index by default (Phase 2)

    async def __aenter__(self):
        self.session = httpx.AsyncClient(timeout=60)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.session:
            await self.session.aclose()

    async def _search(self, payload: dict, deduplicate: bool = True) -> List[Dict[str, Any]]:
        """
        Search using entities index (Phase 2) with fallback to old search

        New endpoint: POST /search/entities - Returns deduplicated results
        Old endpoint: POST /search - Returns results with duplicates

        Args:
            payload: Search parameters
            deduplicate: If True, deduplicate results from parsed_files (default: True)
        """
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")

        # Try entities endpoint first (Phase 2 Mini-ELT)
        if self.use_entities:
            try:
                logger.info(f"[SEARCH] Trying search: {self.base_url}/search with payload: {payload}")
                resp = await self.session.post(f"{self.base_url}/search", json=payload)
                logger.info(f"[SEARCH] Entities response status: {resp.status_code}")

                resp.raise_for_status()
                data = resp.json()
                results = data.get("results", [])
                logger.info(f"[SEARCH] Found {len(results)} results for payload: {payload}")

                # DEBUG: Log first result to see what data we're getting
                if results:
                    import json
                    logger.info(f"[SEARCH] First result _source keys: {list(results[0].get('_source', {}).keys())}")
                    logger.info(f"[SEARCH] First result full _source: {json.dumps(results[0].get('_source', {}), ensure_ascii=False, indent=2)}")

                # /search endpoint returns results in correct format already
                # Each result has _id, _source, _score
                return results

            except httpx.HTTPStatusError as e:
                if e.response.status_code == 404:
                    logger.warning("[SEARCH] Entities endpoint not found, falling back to old search")
                    self.use_entities = False  # Disable entities for this session
                else:
                    logger.error(f"[SEARCH] HTTP error {e.response.status_code}: {e.response.text}")
                    return []
            except Exception as e:
                logger.exception(f"[SEARCH] Error with entities search: {e}")
                self.use_entities = False

        # Fallback to old search (backward compatibility)
        try:
            logger.info(f"[SEARCH] Using fallback search: {self.base_url}/search with payload: {payload}")
            resp = await self.session.post(f"{self.base_url}/search", json=payload)
            logger.info(f"[SEARCH] Fallback response status: {resp.status_code}")

            resp.raise_for_status()
            data = resp.json()
            results = data.get("results", [])
            logger.info(f"[SEARCH] Found {len(results)} results (may contain duplicates) for payload: {payload}")

            # 🔥 Дедупликация результатов из parsed_files
            if deduplicate and results:
                logger.info(f"[SEARCH] Deduplicating {len(results)} results from parsed_files")
                results = deduplicate_search_results(results)
                logger.info(f"[SEARCH] After deduplication: {len(results)} unique records")

            return results
        except httpx.HTTPStatusError as e:
            logger.error(f"[SEARCH] HTTP error {e.response.status_code}: {e.response.text}")
            return []
        except Exception as e:
            logger.exception(f"[SEARCH] Unexpected error searching people: {e}")
            return []

    async def search_people_by_phone(self, phone: str) -> List[Dict[str, Any]]:
        """Search by phone using entities index (deduplicated)"""
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")

        if self.use_entities:
            try:
                logger.info(f"[SEARCH] Searching by phone in entities: {phone}")
                resp = await self.session.get(f"{self.base_url}/entities/by/phone/{phone}")
                resp.raise_for_status()
                data = resp.json()
                results = data.get("results", [])
                logger.info(f"[SEARCH] Found {len(results)} entities for phone: {phone}")

                # Convert entities format to expected format with _source and _id
                formatted_results = []
                for entity in results:
                    formatted_results.append({
                        "_id": entity.get("entity_id", ""),
                        "_source": entity,
                        "_score": 1.0
                    })


                return formatted_results
            except Exception as e:
                logger.error(f"[SEARCH] Error with entities phone search: {e}")
                self.use_entities = False

        # Fallback to old search
        return await self._search({"phone": phone})

    async def search_people_by_name(self, full_name: str) -> List[Dict[str, Any]]:
        """Search by name using entities index (deduplicated)"""
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")

        if self.use_entities:
            try:
                logger.info(f"[SEARCH] Searching by name in entities: {full_name}")
                resp = await self.session.get(f"{self.base_url}/search/entities", params={"query": full_name})
                resp.raise_for_status()
                data = resp.json()
                results = data.get("results", [])
                logger.info(f"[SEARCH] Found {len(results)} entities for name: {full_name}")

                # Convert entities format to expected format with _source and _id
                formatted_results = []
                for entity in results:
                    formatted_results.append({
                        "_id": entity.get("entity_id", ""),
                        "_source": entity,
                        "_score": 1.0
                    })

                return formatted_results
            except Exception as e:
                logger.error(f"[SEARCH] Error with entities name search: {e}")
                self.use_entities = False

        # Fallback to old search
        return await self._search({"name": full_name})

    async def search_people_by_email(self, email: str) -> List[Dict[str, Any]]:
        """Search by email using entities index (deduplicated)"""
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")

        if self.use_entities:
            try:
                logger.info(f"[SEARCH] Searching by email in entities: {email}")
                resp = await self.session.get(f"{self.base_url}/entities/by/email/{email}")
                resp.raise_for_status()
                data = resp.json()
                results = data.get("results", [])
                logger.info(f"[SEARCH] Found {len(results)} entities for email: {email}")

                # Convert entities format to expected format with _source and _id
                formatted_results = []
                for entity in results:
                    formatted_results.append({
                        "_id": entity.get("entity_id", ""),
                        "_source": entity,
                        "_score": 1.0
                    })

                return formatted_results
            except Exception as e:
                logger.error(f"[SEARCH] Error with entities email search: {e}")
                self.use_entities = False

        # Fallback to old search
        return await self._search({"email": email})

    async def search_people_by_person_id(self, person_id: str) -> List[Dict[str, Any]]:
        """
        Get record by ID (entity_id or doc_id)

        Tries entities index first, then falls back to parsed_files
        """
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")

        # Try entities first
        try:
            logger.info(f"[SEARCH] Getting entity by ID: {person_id}")
            resp = await self.session.get(f"{self.base_url}/entities/{person_id}")
            resp.raise_for_status()
            entity = resp.json()

            # Gateway returns entity directly (not wrapped in _source)
            if entity and entity.get("entity_id"):
                # Convert to expected format
                result = [{
                    "_id": person_id,
                    "_source": entity,
                    "_score": 1.0
                }]
                logger.info(f"[SEARCH] Found entity: {person_id}")
                return result
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.info(f"[SEARCH] Entity not found, trying parsed_files: {person_id}")
                # Fallback to parsed_files via unified_search
                try:
                    unified_result = await self.unified_search(person_id=person_id, include_raw=True)
                    parsed_data = unified_result.get("parsed_files", {})
                    if parsed_data and parsed_data.get("total", 0) > 0:
                        logger.info(f"[SEARCH] Found in parsed_files: {person_id}")
                        return parsed_data.get("results", [])
                except Exception as fallback_error:
                    logger.error(f"[SEARCH] Fallback to parsed_files failed: {fallback_error}")
            else:
                logger.error(f"[SEARCH] HTTP error {e.response.status_code}: {e.response.text}")
        except Exception as e:
            logger.error(f"[SEARCH] Error getting by ID: {e}")

        # Last resort: old search
        logger.warning(f"[SEARCH] Using fallback _search for person_id: {person_id}")
        return await self._search({"person_id": person_id})

    async def get_human_by_doc_id(self, doc_id: str) -> Dict[str, Any]:
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")
        try:
            resp = await self.session.get(f"{self.base_url}/documents/{doc_id}")
            resp.raise_for_status()
            data = resp.json()
            return data.get("_source", {}) if data.get("found") else {}
        except Exception as e:
            logger.exception("Error getting human by doc_id: %s", e)
            return {}

    async def get_entity_sources(self, entity_id: str) -> Dict[str, Any]:
        """
        Get source files for an entity (Phase 2 Mini-ELT)

        Returns list of files where this entity was found:
        - file_name
        - upload_date
        - file_size
        - S3 location

        Endpoint: GET /entities/{entity_id}/sources
        """
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")
        try:
            logger.info(f"[SOURCES] Getting sources for entity: {entity_id}")
            resp = await self.session.get(f"{self.base_url}/entities/{entity_id}/sources")
            logger.info(f"[SOURCES] Response status: {resp.status_code}")

            resp.raise_for_status()
            data = resp.json()
            logger.info(f"[SOURCES] Found {data.get('total_sources', 0)} sources for entity {entity_id}")
            return data
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.warning(f"[SOURCES] No sources found for entity {entity_id}")
                return {"entity_id": entity_id, "total_sources": 0, "sources": []}
            logger.error(f"[SOURCES] HTTP error {e.response.status_code}: {e.response.text}")
            return {"entity_id": entity_id, "total_sources": 0, "sources": [], "error": str(e)}
        except Exception as e:
            logger.exception(f"[SOURCES] Error getting sources: {e}")
            return {"entity_id": entity_id, "total_sources": 0, "sources": [], "error": str(e)}

    async def search_value(self, value: str, value_type: str = None) -> Dict[str, Any]:
        """
        Поиск значения во всех документах (Value Tracking)

        Показывает в каких документах встречается значение
        БЕЗ раскрытия названий файлов (для безопасности)

        Args:
            value: Значение для поиска (телефон, email, имя и т.д.)
            value_type: Тип значения ('phone', 'email', 'name', 'inn', 'license_plate')

        Returns:
            Статистика по вхождениям значения

        Endpoint: GET /values/search
        """
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")
        try:
            # Меняем base_url на parser service
            parser_url = os.getenv("PARSER_URL", "http://parser:8000")
            params = {"value": value}
            if value_type:
                params["value_type"] = value_type

            logger.info(f"[VALUE_SEARCH] Searching value: {value} (type: {value_type})")
            resp = await self.session.get(f"{parser_url}/values/search", params=params)
            logger.info(f"[VALUE_SEARCH] Response status: {resp.status_code}")

            resp.raise_for_status()
            data = resp.json()
            logger.info(f"[VALUE_SEARCH] Found in {data.get('total_documents', 0)} documents")
            return data
        except httpx.HTTPStatusError as e:
            logger.error(f"[VALUE_SEARCH] HTTP error {e.response.status_code}: {e.response.text}")
            return {"found": False, "total_documents": 0, "total_occurrences": 0, "error": str(e)}
        except Exception as e:
            logger.exception(f"[VALUE_SEARCH] Error searching value: {e}")
            return {"found": False, "total_documents": 0, "total_occurrences": 0, "error": str(e)}

    async def get_document_details(self, document_id: str) -> Dict[str, Any]:
        """
        Получить детали документа по ID

        Показывает все значения, найденные в документе

        Args:
            document_id: UUID документа (raw_file_id)

        Returns:
            Детальная информация о документе

        Endpoint: GET /values/document/{document_id}
        """
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")
        try:
            parser_url = os.getenv("PARSER_URL", "http://parser:8000")
            logger.info(f"[DOCUMENT] Getting details for document: {document_id}")
            resp = await self.session.get(f"{parser_url}/values/document/{document_id}")
            logger.info(f"[DOCUMENT] Response status: {resp.status_code}")

            resp.raise_for_status()
            data = resp.json()
            return data
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.warning(f"[DOCUMENT] Document not found: {document_id}")
                return {"error": "Документ не найден"}
            logger.error(f"[DOCUMENT] HTTP error {e.response.status_code}: {e.response.text}")
            return {"error": str(e)}
        except Exception as e:
            logger.exception(f"[DOCUMENT] Error getting document: {e}")
            return {"error": str(e)}

    async def get_suspicious_values(self, min_files: int = 2, value_type: str = None) -> Dict[str, Any]:
        """
        Получить подозрительные значения (встречаются в нескольких файлах)

        Полезно для поиска дубликатов и связанных записей

        Args:
            min_files: Минимальное количество файлов (по умолчанию 2)
            value_type: Фильтр по типу значения

        Returns:
            Список подозрительных значений

        Endpoint: GET /values/suspicious
        """
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")
        try:
            parser_url = os.getenv("PARSER_URL", "http://parser:8000")
            params = {"min_files": min_files}
            if value_type:
                params["value_type"] = value_type

            logger.info(f"[SUSPICIOUS] Getting suspicious values (min_files={min_files}, type={value_type})")
            resp = await self.session.get(f"{parser_url}/values/suspicious", params=params)
            logger.info(f"[SUSPICIOUS] Response status: {resp.status_code}")

            resp.raise_for_status()
            data = resp.json()
            logger.info(f"[SUSPICIOUS] Found {data.get('total_suspicious_values', 0)} suspicious values")
            return data
        except httpx.HTTPStatusError as e:
            logger.error(f"[SUSPICIOUS] HTTP error {e.response.status_code}: {e.response.text}")
            return {"total_suspicious_values": 0, "values": [], "error": str(e)}
        except Exception as e:
            logger.exception(f"[SUSPICIOUS] Error getting suspicious values: {e}")
            return {"total_suspicious_values": 0, "values": [], "error": str(e)}

    async def unified_search(
        self,
        phone: str = None,
        email: str = None,
        name: str = None,
        person_id: str = None,
        include_raw: bool = True,
        fallback_threshold: int = 3,
        page: int = 1,
        page_size: int = 20
    ) -> Dict[str, Any]:
        """
        🔍 UNIFIED SEARCH с fallback механизмом (НОВЫЙ МЕТОД)

        Поиск с перестраховкой:
        1. Сначала ищет в entities (дедуплицированные данные)
        2. Если мало результатов (<fallback_threshold) → автоматически ищет в parsed_files
        3. Можно принудительно включить поиск в parsed_files через include_raw=True

        Args:
            phone: Телефон (любой формат: +79001234567, 89001234567, 9001234567)
            email: Email
            name: Имя/Фамилия (можно "Иван Петров" или просто "Иван")
            person_id: ID записи
            include_raw: Принудительно включить поиск в parsed_files (по умолчанию True для максимальной полноты)
            fallback_threshold: Порог для автоматического fallback (по умолчанию 3)
            page: Номер страницы
            page_size: Размер страницы

        Returns:
            {
                "entities": {
                    "total": int,
                    "results": List[Dict],  # Дедуплицированные данные
                    "page": int,
                    "page_size": int,
                    "total_pages": int
                },
                "parsed_files": {  # Опционально, если был fallback
                    "total": int,
                    "results": List[Dict],  # Все записи из файлов (может быть больше деталей!)
                    "page": int,
                    "page_size": int,
                    "total_pages": int
                },
                "source": "both" | "entities" | "parsed_files_only" | "none"
            }

        Endpoint: POST /search/unified

        Примеры:
            # Поиск по телефону
            results = await client.unified_search(phone="+79001234567")

            # Поиск по email с принудительным включением parsed_files
            results = await client.unified_search(email="ivan@mail.ru", include_raw=True)

            # Поиск по имени
            results = await client.unified_search(name="Иван Петров")
        """
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")

        try:
            params = {
                "include_raw": include_raw,
                "fallback_threshold": fallback_threshold,
                "page": page,
                "page_size": page_size
            }

            if phone:
                params["phone"] = phone
            if email:
                params["email"] = email
            if name:
                params["name"] = name
            if person_id:
                params["person_id"] = person_id

            logger.info(f"[UNIFIED_SEARCH] Searching with params: {params}")
            resp = await self.session.post(f"{self.base_url}/search/unified", params=params)
            logger.info(f"[UNIFIED_SEARCH] Response status: {resp.status_code}")

            resp.raise_for_status()
            data = resp.json()

            entities_total = data.get("entities", {}).get("total", 0)
            parsed_total = data.get("parsed_files", {}).get("total", 0) if data.get("parsed_files") else 0
            source = data.get("source", "unknown")

            logger.info(f"[UNIFIED_SEARCH] Found - entities: {entities_total}, parsed_files: {parsed_total}, source: {source}")

            return data

        except httpx.HTTPStatusError as e:
            logger.error(f"[UNIFIED_SEARCH] HTTP error {e.response.status_code}: {e.response.text}")
            return {
                "entities": {"total": 0, "results": [], "page": 1, "page_size": page_size, "total_pages": 0},
                "parsed_files": None,
                "source": "error",
                "error": str(e)
            }
        except Exception as e:
            logger.exception(f"[UNIFIED_SEARCH] Unexpected error: {e}")
            return {
                "entities": {"total": 0, "results": [], "page": 1, "page_size": page_size, "total_pages": 0},
                "parsed_files": None,
                "source": "error",
                "error": str(e)
            }

    async def dynamic_search(
        self,
        phone: str = None,
        email: str = None,
        name: str = None,
        person_id: str = None,
        address: str = None,
        snils: str = None,
        ipn: str = None,
        max_results: int = 100,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        """
        🔍 ДИНАМИЧЕСКИЙ ПОИСК - Всегда возвращает данные в формате entity

        Логика работы:
        1. Ищет в entities (реальные сущности)
        2. Если не найдено - ищет в parsed_files
        3. Группирует записи из parsed_files по идентификаторам
        4. Создает "динамические entities" на лету
        5. Возвращает единый формат entity с флагом is_dynamic_entity

        Args:
            phone: Телефон
            email: Email
            name: Имя/Фамилия (точный поиск, порядок слов не важен)
            person_id: entity_id для точного поиска
            max_results: Максимум записей из parsed_files для группировки (по умолчанию 100)
            page: Номер страницы
            page_size: Размер страницы

        Returns:
            {
                "total": int,
                "results": List[Dict],  # Всегда в формате entity
                "page": int,
                "page_size": int,
                "total_pages": int,
                "source": "entities" | "dynamic_entities" | "mixed"
            }

        Endpoint: GET /search/dynamic

        Примеры:
            # Поиск по телефону
            results = await client.dynamic_search(phone="+79001234567")

            # Поиск по email
            results = await client.dynamic_search(email="ivan@mail.ru")

            # Поиск по имени (точный поиск)
            results = await client.dynamic_search(name="Иван Петров")
        """
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")

        try:
            params = {
                "max_results": max_results,
                "page": page,
                "page_size": page_size
            }

            if phone:
                params["phone"] = phone
            if email:
                params["email"] = email
            if name:
                params["name"] = name
            if person_id:
                params["person_id"] = person_id
            if address:
                params["address"] = address
            if snils:
                params["snils"] = snils
            if ipn:
                params["ipn"] = ipn

            logger.info(f"[DYNAMIC_SEARCH] Searching with params: {params}")
            resp = await self.session.get(f"{self.base_url}/search/dynamic", params=params)
            logger.info(f"[DYNAMIC_SEARCH] Response status: {resp.status_code}")

            resp.raise_for_status()
            data = resp.json()

            total = data.get("total", 0)
            source = data.get("source", "unknown")

            logger.info(f"[DYNAMIC_SEARCH] Found {total} entities (source: {source})")

            return data

        except httpx.HTTPStatusError as e:
            logger.error(f"[DYNAMIC_SEARCH] HTTP error {e.response.status_code}: {e.response.text}")
            return {
                "total": 0,
                "results": [],
                "page": 1,
                "page_size": page_size,
                "total_pages": 0,
                "source": "error",
                "error": str(e)
            }
        except Exception as e:
            logger.exception(f"[DYNAMIC_SEARCH] Unexpected error: {e}")
            return {
                "total": 0,
                "results": [],
                "page": 1,
                "page_size": page_size,
                "total_pages": 0,
                "source": "error",
                "error": str(e)
            }

    async def cascade_search(
        self,
        phone: str = None,
        email: str = None,
        name: str = None,
        person_id: str = None,
        snils: str = None,
        ipn: str = None,
        cascade_mode: str = "quick",
        link_fields: List[str] = None
    ) -> Dict[str, Any]:
        """
        🔍 КАСКАДНЫЙ ПОИСК - Поиск по связям с автоматической группировкой

        Каскадный поиск ищет все связанные записи по идентификаторам:
        1. Начальный поиск по запросу (phone/email/name)
        2. Извлечение всех идентификаторов из найденных записей
        3. Итеративный поиск по новым идентификаторам
        4. Объединение всех результатов в единое досье

        Args:
            phone: Телефон
            email: Email
            name: Имя/Фамилия
            person_id: entity_id для точного поиска
            cascade_mode: "quick" (2-3 уровня, ~30 сек) или "full" (до насыщения, до 2 мин)
            link_fields: Поля для связывания (по умолчанию все)

        Returns:
            {
                "success": bool,
                "result": {
                    "entity": {...},  # Объединенное досье
                    "total_records_found": int,
                    "cascade_depth_reached": int,
                    "execution_time_ms": int,
                    ...
                },
                "message": str
            }

        Endpoint: POST /cascade/search
        """
        if not self.session:
            raise RuntimeError("ClientSession is not initialized. Use 'async with PeopleSearchClient()'.")

        try:
            payload = {
                "cascade_mode": cascade_mode
            }

            if phone:
                payload["phone"] = phone
            if email:
                payload["email"] = email
            if name:
                payload["name"] = name
            if person_id:
                payload["person_id"] = person_id
            if snils:
                payload["snils"] = snils
            if ipn:
                payload["ipn"] = ipn
            if link_fields:
                payload["link_fields"] = link_fields

            logger.info(f"[CASCADE_SEARCH] Searching with payload: {payload}")
            resp = await self.session.post(f"{self.base_url}/cascade/search", json=payload)
            logger.info(f"[CASCADE_SEARCH] Response status: {resp.status_code}")

            resp.raise_for_status()
            data = resp.json()

            success = data.get("success", False)
            result = data.get("result", {})
            total_records = result.get("total_records_found", 0)
            depth = result.get("cascade_depth_reached", 0)

            logger.info(f"[CASCADE_SEARCH] Success: {success}, records: {total_records}, depth: {depth}")

            return data

        except httpx.HTTPStatusError as e:
            logger.error(f"[CASCADE_SEARCH] HTTP error {e.response.status_code}: {e.response.text}")
            return {
                "success": False,
                "result": None,
                "error": str(e),
                "message": f"HTTP error: {e.response.status_code}"
            }
        except Exception as e:
            logger.exception(f"[CASCADE_SEARCH] Unexpected error: {e}")
            return {
                "success": False,
                "result": None,
                "error": str(e),
                "message": "Unexpected error during cascade search"
            }