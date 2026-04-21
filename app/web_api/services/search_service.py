"""
Search service for proxying search requests to Gateway service.
"""
import logging
import httpx
from typing import List, Dict, Any, Optional, ClassVar
from decimal import Decimal
from config import settings
from date_formatter import format_dates_in_response
from utils.age_calculator import calculate_age_from_birthdays

logger = logging.getLogger(__name__)


class SearchService:
    """Service for search operations via Gateway"""

    # Shared HTTP client for connection pooling
    _http_client: ClassVar[Optional[httpx.AsyncClient]] = None

    def __init__(self):
        self.gateway_url = settings.gateway_url
        self.timeout = settings.gateway_timeout

    @classmethod
    def get_http_client(cls) -> httpx.AsyncClient:
        """Get or create shared HTTP client instance."""
        if cls._http_client is None:
            cls._http_client = httpx.AsyncClient(
                timeout=settings.gateway_timeout,
                limits=httpx.Limits(max_keepalive_connections=20, max_connections=100)
            )
        return cls._http_client

    @classmethod
    async def close_http_client(cls) -> None:
        """Close shared HTTP client."""
        if cls._http_client is not None:
            await cls._http_client.aclose()
            cls._http_client = None

    async def search_by_name(
        self,
        name: str,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        """
        Search people by name via Gateway using dynamic search.

        Args:
            name: Full or partial name
            page: Page number
            page_size: Results per page

        Returns:
            Dictionary with search results

        Raises:
            httpx.HTTPError: If Gateway request fails
        """
        return await self._dynamic_search(
            name=name,
            page=page,
            page_size=page_size
        )

    async def search_by_phone(
        self,
        phone: str,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        """
        Search people by phone via Gateway using dynamic search.

        Args:
            phone: Phone number
            page: Page number
            page_size: Results per page

        Returns:
            Dictionary with search results

        Raises:
            httpx.HTTPError: If Gateway request fails
        """
        return await self._dynamic_search(
            phone=phone,
            page=page,
            page_size=page_size
        )

    async def search_by_email(
        self,
        email: str,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        """
        Search people by email via Gateway using dynamic search.

        Args:
            email: Email address
            page: Page number
            page_size: Results per page

        Returns:
            Dictionary with search results

        Raises:
            httpx.HTTPError: If Gateway request fails
        """
        return await self._dynamic_search(
            email=email,
            page=page,
            page_size=page_size
        )

    async def search_by_person_id(self, person_id: str) -> Dict[str, Any]:
        """
        Search person by ID via Gateway using dynamic search.

        Args:
            person_id: Person ID (SHA1 hash or entity_id)

        Returns:
            Dictionary with search results

        Raises:
            httpx.HTTPError: If Gateway request fails
        """
        return await self._dynamic_search(
            person_id=person_id,
            page=1,
            page_size=1
        )

    async def search_by_address(
        self,
        address: str,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        """
        Search people by address via Gateway using dynamic search.

        Args:
            address: Address string
            page: Page number
            page_size: Results per page

        Returns:
            Dictionary with search results

        Raises:
            httpx.HTTPError: If Gateway request fails
        """
        return await self._dynamic_search(
            address=address,
            page=page,
            page_size=page_size
        )

    async def search_by_vin(
        self,
        vin: str,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        return await self._dynamic_search(
            vin=vin.strip().upper(),
            page=page,
            page_size=page_size
        )

    async def search_by_license_plate(
        self,
        license_plate: str,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        return await self._dynamic_search(
            license_plate=license_plate.strip().upper(),
            page=page,
            page_size=page_size
        )

    async def _dynamic_search(
        self,
        phone: Optional[str] = None,
        email: Optional[str] = None,
        name: Optional[str] = None,
        person_id: Optional[str] = None,
        address: Optional[str] = None,
        telegram_username: Optional[str] = None,
        vin: Optional[str] = None,
        license_plate: Optional[str] = None,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        """
        Internal method to perform dynamic search request to Gateway.

        Uses GET /search/dynamic endpoint which always returns data in entity format.
        Searches in entities first, then creates dynamic entities from parsed_files if needed.
        """
        url = f"{self.gateway_url}/search/dynamic"

        # Build query parameters
        params = {
            "max_results": 100,  # Max records from parsed_files for grouping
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
        if telegram_username:
            params["telegram_username"] = telegram_username
        if vin:
            params["vin"] = vin
        if license_plate:
            params["license_plate"] = license_plate

        try:
            client = self.get_http_client()
            logger.info(f"Sending dynamic search request to Gateway: {url}")
            logger.debug(f"Search params: {params}")

            response = await client.get(url, params=params)
            response.raise_for_status()

            data = response.json()

            total = data.get("total", 0)
            source = data.get("source", "unknown")

            logger.info(f"Dynamic search completed: {total} results (source: {source})")

            # Return in format compatible with existing code
            return {
                "count": total,
                "total": total,
                "results": data.get("results", []),
                "page": data.get("page", page),
                "page_size": data.get("page_size", page_size),
                "total_pages": data.get("total_pages", 1),
                "source": source
            }

        except httpx.HTTPStatusError as e:
            logger.error(f"Gateway returned error status {e.response.status_code}: {e.response.text}")
            raise
        except httpx.RequestError as e:
            logger.error(f"Gateway request failed: {e}")
            raise


    def format_search_results(self, gateway_response: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Format Gateway search results to web API format with FULL data (arrays).

        Returns complete entity data including all emails, phones, addresses, etc.
        Matching admin panel cascade search format.

        Args:
            gateway_response: Response from Gateway (dynamic search format)

        Returns:
            List of formatted person results with full data (arrays)
        """
        results = []
        gateway_results = gateway_response.get("results", [])

        for item in gateway_results:
            # Dynamic search always returns entities with entity_id
            person_id = item.get("entity_id")
            if not person_id:
                logger.warning("Skipping result without entity_id")
                continue

            # Helper to ensure array format
            def ensure_array(value):
                """Convert single value to array, keep arrays as is, handle None"""
                if value is None:
                    return None
                if isinstance(value, list):
                    return value if value else None  # Return None for empty arrays
                return [value]  # Wrap single value in array

            def clean_address(addr: str) -> str:
                """Extract human-readable address from PHP serialized strings."""
                if not addr or not addr.startswith('a:'):
                    return addr
                # Try to extract 'unrestricted_value' first, then 'value'
                import re as _re
                for key in ('unrestricted_value', 'value'):
                    m = _re.search(
                        r's:\d+:"' + key + r'";s:\d+:"([^"]+)"',
                        addr
                    )
                    if m:
                        return m.group(1)
                return addr

            def ensure_addresses(value):
                """ensure_array + clean each address."""
                arr = ensure_array(value)
                if arr is None:
                    return None
                cleaned = [clean_address(a) for a in arr if a]
                return cleaned if cleaned else None

            # Helper to get single value
            def get_single_value(field_name):
                """Get single value (for names, age, gender)"""
                value = item.get(field_name)
                if isinstance(value, list) and value:
                    return value[0]
                return value

            # Build person object with FULL data (arrays for multi-value fields)
            person = {
                "person_id": person_id,
                "entity_id": person_id,
                "entity_type": item.get("entity_type", "person"),

                # Names (single values)
                "first_name": get_single_value("first_name"),
                "last_name": get_single_value("last_name"),
                "middle_name": get_single_value("middle_name"),

                # Contact info (arrays)
                "emails": ensure_array(item.get("emails")),
                "phones": ensure_array(item.get("phones")),

                # Identifiers (arrays)
                "snils": ensure_array(item.get("snils")),
                "ipn": ensure_array(item.get("ipn")),

                # Dates (arrays)
                "birthdays": ensure_array(item.get("birthdays")),

                # Location (arrays)
                "addresses": ensure_addresses(item.get("addresses")),
                "cities": ensure_array(item.get("cities")),

                # Vehicle data (arrays)
                "vins": ensure_array(item.get("vins")),
                "license_plates": ensure_array(item.get("license_plates")),

                # Other fields
                "age": calculate_age_from_birthdays(ensure_array(item.get("birthdays"))),
                "gender": get_single_value("gender"),

                # Metadata
                "additional_data": item.get("additional_data"),
                "source_files": item.get("source_files"),
                "grouped_data": self.build_grouped_data(
                    item.get("additional_data"),
                    item.get("source_files")
                ),
                "grouped_sources": self.build_grouped_sources(
                    item.get("source_files")
                ),
                "first_seen": item.get("first_seen"),
                "last_updated": item.get("last_updated"),
                "total_sources": item.get("total_sources"),
                "relevance_score": item.get("relevance_score", 1.0)
            }

            # Remove None values for cleaner output
            person = {k: v for k, v in person.items() if v is not None}

            results.append(person)

        return results

    @staticmethod
    def build_grouped_data(
        additional_data: Optional[Dict[str, Any]],
        source_files: Optional[list]
    ) -> Optional[Dict[str, Any]]:
        """
        Build grouped_data from additional_data and source_files.

        Groups fields by file_group of their source files.
        Files without a group go to "Другие источники".

        Args:
            additional_data: Dict of additional fields (may have {"value": ..., "sources": [ids]} format)
            source_files: List of source file dicts with raw_file_id, file_name, display_name, file_group

        Returns:
            Dict {group_name: {group_name, sources: [...], fields: {...}}} or None
        """
        if not additional_data:
            return None

        # Build mapping: raw_file_id -> file info
        file_map: Dict[str, Dict[str, Any]] = {}
        if source_files:
            for sf in source_files:
                if isinstance(sf, dict):
                    rid = sf.get("raw_file_id")
                    if rid:
                        file_map[rid] = {
                            "raw_file_id": rid,
                            "file_name": sf.get("file_name"),
                            "display_name": sf.get("display_name", sf.get("file_name")),
                            "file_group": sf.get("file_group")
                        }

        DEFAULT_GROUP = "Другие источники"

        # Group fields by file_group
        # Structure: {group_name: {"sources": {rid: file_info}, "fields": {key: value}}}
        groups: Dict[str, Dict[str, Any]] = {}

        for key, value in additional_data.items():
            # Determine actual value and source file ids
            if isinstance(value, dict) and "values" in value and "sources" in value:
                actual_value = value["values"]
                source_ids = value.get("sources", [])
            elif isinstance(value, dict) and "value" in value and "sources" in value:
                actual_value = [value["value"]]
                source_ids = value.get("sources", [])
            else:
                actual_value = value
                source_ids = []

            if source_ids:
                # Map each source to its file_group
                for sid in source_ids:
                    file_info = file_map.get(sid, {})
                    group_name = file_info.get("file_group") or DEFAULT_GROUP

                    if group_name not in groups:
                        groups[group_name] = {"sources": {}, "fields": {}}

                    # Add source
                    if sid not in groups[group_name]["sources"] and file_info:
                        groups[group_name]["sources"][sid] = {
                            "raw_file_id": sid,
                            "file_name": file_info.get("file_name"),
                            "display_name": file_info.get("display_name", file_info.get("file_name"))
                        }

                    # Add field
                    if key not in groups[group_name]["fields"]:
                        groups[group_name]["fields"][key] = actual_value
            else:
                # No source tracking - put in default group
                if DEFAULT_GROUP not in groups:
                    groups[DEFAULT_GROUP] = {"sources": {}, "fields": {}}
                if key not in groups[DEFAULT_GROUP]["fields"]:
                    groups[DEFAULT_GROUP]["fields"][key] = actual_value

        if not groups:
            return None

        # Convert to final format
        result = {}
        for group_name, data in groups.items():
            result[group_name] = {
                "group_name": group_name,
                "sources": list(data["sources"].values()),
                "fields": data["fields"]
            }

        return result

    @staticmethod
    def build_grouped_sources(
        source_files: Optional[list]
    ) -> Optional[List[Dict[str, Any]]]:
        """
        Build grouped_sources from source_files with per-source fields.

        Groups source_files by file_group. Each source preserves its own
        additional_data as 'fields' for per-source display on frontend.

        Args:
            source_files: List of source file dicts with raw_file_id, display_name,
                         file_group, upload_date, additional_data

        Returns:
            List of {group_name, sources: [{raw_file_id, display_name, upload_date, fields}]} or None
        """
        if not source_files:
            return None

        DEFAULT_GROUP = "other"

        # Group by file_group, deduplicate by raw_file_id within each group
        # Structure: {group_name: {raw_file_id: source_item}}
        groups: Dict[str, Dict[str, Dict[str, Any]]] = {}

        for sf in source_files:
            if not isinstance(sf, dict):
                continue

            raw_file_id = sf.get("raw_file_id")
            group_name = sf.get("file_group") or DEFAULT_GROUP
            display_name = sf.get("display_name") or sf.get("file_name") or "Unknown"
            upload_date = sf.get("upload_date")
            per_source_data = sf.get("additional_data", {})

            if group_name not in groups:
                groups[group_name] = {}

            doc_id = sf.get("doc_id")

            # Каждая запись хранится отдельно — ключ по doc_id (уникальный документ),
            # а не по raw_file_id, чтобы не перезаписывать данные разных людей из одного файла
            key = doc_id or f"_anon_{len(groups[group_name])}"
            groups[group_name][key] = {
                "raw_file_id": raw_file_id,
                "doc_id": doc_id,
                "display_name": display_name,
                "upload_date": upload_date,
                "fields": dict(per_source_data) if per_source_data else {}
            }

        if not groups:
            return None

        # Convert to final list format
        result = []
        for group_name, sources_map in groups.items():
            result.append({
                "group_name": group_name,
                "sources": list(sources_map.values())
            })

        return result

    @staticmethod
    def get_search_cost(search_type: str) -> Decimal:
        """
        Get cost for search type.

        Args:
            search_type: Type of search (search_name, search_phone, search_email, search_address)

        Returns:
            Cost in RUB
        """
        costs = {
            "search_name": Decimal(str(settings.search_cost_name)),
            "search_phone": Decimal(str(settings.search_cost_phone)),
            "search_email": Decimal(str(settings.search_cost_email)),
            "search_address": Decimal("10.0"),  # Поиск по адресу: 10 руб
        }
        return costs.get(search_type, Decimal("10.0"))
