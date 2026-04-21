"""
Admin Panel Services
"""
import logging
from typing import List, Dict, Any, Optional, ClassVar
import httpx
from fastapi import UploadFile, HTTPException

from config import settings

logger = logging.getLogger(__name__)


class GatewayService:
    """Service for interacting with Gateway API"""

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
                limits=httpx.Limits(max_keepalive_connections=10, max_connections=50)
            )
        return cls._http_client

    @classmethod
    async def close_http_client(cls) -> None:
        """Close shared HTTP client."""
        if cls._http_client is not None:
            await cls._http_client.aclose()
            cls._http_client = None

    async def upload_files(self, files: List[UploadFile]) -> Dict[str, Any]:
        """
        Upload files to Gateway for parsing

        Args:
            files: List of UploadFile objects

        Returns:
            Gateway response

        Raises:
            HTTPException: If upload fails
        """
        if not files:
            raise HTTPException(status_code=400, detail="No files provided")

        if len(files) > settings.max_files_per_request:
            raise HTTPException(
                status_code=400,
                detail=f"Too many files. Maximum {settings.max_files_per_request} files allowed"
            )

        # Prepare files for upload
        files_to_send = []
        for file in files:
            # Check file extension
            if file.filename:
                ext = "." + file.filename.split(".")[-1] if "." in file.filename else ""
                if ext.lower() not in settings.allowed_extensions:
                    raise HTTPException(
                        status_code=400,
                        detail=f"File type {ext} not allowed. Allowed: {settings.allowed_extensions}"
                    )

            content = await file.read()

            # Check file size
            if len(content) > settings.max_file_size:
                raise HTTPException(
                    status_code=400,
                    detail=f"File {file.filename} too large. Maximum {settings.max_file_size / 1024 / 1024} MB"
                )

            files_to_send.append(
                ("files", (file.filename or "unknown", content, file.content_type or "application/octet-stream"))
            )

        # Send to Gateway
        client = self.get_http_client()
        try:
            url = f"{self.gateway_url}/files/parse"
            logger.info(f"Uploading {len(files)} files to {url}")

            resp = await client.post(url, files=files_to_send)
            resp.raise_for_status()

            logger.info(f"Upload successful: {resp.status_code}")
            return resp.json()

        except httpx.RequestError as e:
            logger.error(f"Connection error to Gateway: {e}")
            raise HTTPException(
                status_code=502,
                detail="Failed to connect to Gateway service. Please try again later."
            )
        except httpx.HTTPStatusError as e:
            logger.error(f"Gateway returned error: {e.response.status_code} - {e.response.text}")
            raise HTTPException(
                status_code=e.response.status_code,
                detail="Gateway service error. Please try again or contact support."
            )

    async def search(
        self,
        name: Optional[str] = None,
        phone: Optional[str] = None,
        email: Optional[str] = None,
        person_id: Optional[str] = None,
        address: Optional[str] = None,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        """
        Search for person data via Gateway using dynamic search

        Uses GET /search/dynamic endpoint which always returns data in entity format.
        Searches in entities first, then creates dynamic entities from parsed_files if needed.

        Args:
            name: Person name
            phone: Phone number
            email: Email address
            person_id: Person ID
            address: Address
            page: Page number (default: 1)
            page_size: Items per page (default: 10)

        Returns:
            Search results in entity format

        Raises:
            HTTPException: If search fails
        """
        # Build query parameters
        params = {
            "max_results": 100,  # Max records from parsed_files for grouping
            "page": page,
            "page_size": page_size
        }

        if name:
            params["name"] = name
        if phone:
            params["phone"] = phone
        if email:
            params["email"] = email
        if person_id:
            params["person_id"] = person_id
        if address:
            params["address"] = address

        if not any([name, phone, email, person_id, address]):
            raise HTTPException(status_code=400, detail="No search criteria provided")

        client = self.get_http_client()
        try:
            url = f"{self.gateway_url}/search/dynamic"
            logger.info(f"Searching with dynamic endpoint: {params}")

            resp = await client.get(url, params=params)
            resp.raise_for_status()

            data = resp.json()
            total = data.get("total", 0)
            source = data.get("source", "unknown")

            logger.info(f"Dynamic search successful: {total} results (source: {source})")

            # Return in format compatible with existing admin panel code
            return {
                "count": total,
                "total": total,
                "results": data.get("results", []),
                "page": data.get("page", page),
                "page_size": data.get("page_size", page_size),
                "total_pages": data.get("total_pages", 1),
                "source": source
            }

        except httpx.RequestError as e:
            logger.error(f"Connection error to Gateway: {e}")
            raise HTTPException(
                status_code=502,
                detail="Failed to connect to Gateway service. Please try again later."
            )
        except httpx.HTTPStatusError as e:
            logger.error(f"Gateway returned error: {e.response.status_code}")
            raise HTTPException(
                status_code=e.response.status_code,
                detail=f"Search failed: {e.response.text}"
            )

    async def cascade_search(
        self,
        phone: Optional[str] = None,
        email: Optional[str] = None,
        person_id: Optional[str] = None,
        snils: Optional[str] = None,
        ipn: Optional[str] = None,
        cascade_mode: str = "quick",
        max_depth: Optional[int] = None,
        max_total_records: Optional[int] = None,
        timeout_seconds: Optional[int] = None,
        link_fields: Optional[List[str]] = None,
        page: int = 1,
        page_size: int = 10
    ) -> Dict[str, Any]:
        """
        Cascade search via Gateway - поиск по связанным данным с автоматической группировкой.

        Args:
            phone: Телефон для поиска
            email: Email для поиска
            person_id: Person ID для поиска
            cascade_mode: "quick" (2-3 уровня) или "full" (до насыщения)
            max_depth: Максимальная глубина каскада
            max_total_records: Максимум записей
            timeout_seconds: Timeout в секундах
            link_fields: Поля для связывания
            page: Номер страницы
            page_size: Размер страницы

        Returns:
            Cascade search results

        Raises:
            HTTPException: If search fails
        """
        # Build request body
        request_body = {
            "cascade_mode": cascade_mode,
            "page": page,
            "page_size": page_size
        }

        if phone:
            request_body["phone"] = phone
        if email:
            request_body["email"] = email
        if person_id:
            request_body["person_id"] = person_id
        if snils:
            request_body["snils"] = snils
        if ipn:
            request_body["ipn"] = ipn

        if max_depth is not None:
            request_body["max_depth"] = max_depth
        if max_total_records is not None:
            request_body["max_total_records"] = max_total_records
        if timeout_seconds is not None:
            request_body["timeout_seconds"] = timeout_seconds
        if link_fields is not None:
            request_body["link_fields"] = link_fields

        if not any([phone, email, person_id, snils, ipn]):
            raise HTTPException(status_code=400, detail="No search criteria provided")

        client = self.get_http_client()
        try:
            url = f"{self.gateway_url}/cascade/search"
            logger.info(f"Cascade search: mode={cascade_mode}, phone={phone}, email={email}, snils={snils}, ipn={ipn}")

            # Увеличенный timeout для каскадного поиска
            resp = await client.post(
                url,
                json=request_body,
                timeout=150.0  # 2.5 минуты для full mode
            )
            resp.raise_for_status()

            data = resp.json()

            if not data.get("success"):
                raise HTTPException(
                    status_code=500,
                    detail=data.get("error", "Cascade search failed")
                )

            result = data.get("result", {})
            total_records = result.get("total_records_found", 0)
            cascade_depth = result.get("cascade_depth_reached", 0)

            logger.info(
                f"Cascade search successful: {total_records} records, "
                f"depth {cascade_depth}, {result.get('execution_time_ms')}ms"
            )

            return result

        except httpx.RequestError as e:
            logger.error(f"Connection error to Gateway: {e}")
            raise HTTPException(
                status_code=502,
                detail="Failed to connect to Gateway service. Please try again later."
            )
        except httpx.HTTPStatusError as e:
            logger.error(f"Gateway returned error: {e.response.status_code}")
            error_detail = e.response.text
            try:
                error_json = e.response.json()
                error_detail = error_json.get("detail", error_detail)
            except Exception:
                pass
            raise HTTPException(
                status_code=e.response.status_code,
                detail=f"Cascade search failed: {error_detail}"
            )

    async def health_check(self) -> Dict[str, Any]:
        """
        Check Gateway health status

        Returns:
            Health status
        """
        client = self.get_http_client()
        try:
            url = f"{self.gateway_url}/health"
            resp = await client.get(url)
            resp.raise_for_status()
            return {"status": "healthy", "gateway": resp.json()}
        except Exception as e:
            logger.error(f"Gateway health check failed: {e}")
            return {"status": "unhealthy", "error": str(e)}


# Singleton instance
gateway_service = GatewayService()
