"""
Dossier service for generating detailed person reports using LLM.
"""
import logging
import re
import httpx
import json
import time
from typing import Dict, Any, Optional, ClassVar
from decimal import Decimal
from config import settings

logger = logging.getLogger(__name__)

# Prompt template for dossier generation
DOSSIER_PROMPT = """Вы - профессиональный аналитик разведывательных данных. Ваша задача - составить аналитическое заключение о человеке на основе предоставленных данных.

КРИТИЧЕСКИ ВАЖНО:
- НЕ перечисляйте и НЕ повторяйте конкретные факты (ФИО, номера телефонов, адреса, паспортные данные и т.д.) - они уже указаны в других разделах документа
- Дайте аналитическую оценку: каков образ жизни человека, его предполагаемый социальный статус, характер деятельности
- Укажите примечательные паттерны, аномалии или противоречия в данных (например, несоответствие адресов, множество телефонов)
- Если данных недостаточно для полноценного анализа, кратко укажите это
- НЕ используйте markdown-форматирование: никаких звёздочек (*), решёток (#), подчёркиваний (_)
- Пишите на русском языке, профессионально и лаконично

Структура анализа:
━━━━━━━━━━━━━━━━━━━━━━━
AI АНАЛИЗ
━━━━━━━━━━━━━━━━━━━━━━━

ОБЩИЙ ПРОФИЛЬ
[Аналитический портрет: возраст, предполагаемый социальный статус, регион проживания, характер деятельности]

АНАЛИЗ ДАННЫХ
[Выявленные паттерны, примечательные связи, аномалии или противоречия]

ВЫВОДЫ
[Ключевые выводы и рекомендации для дальнейшей проверки]
━━━━━━━━━━━━━━━━━━━━━━━
"""


class DossierService:
    """Service for dossier generation"""

    # Shared HTTP client for connection pooling
    _http_client: ClassVar[Optional[httpx.AsyncClient]] = None

    def __init__(self):
        self.ollama_url = settings.ollama_url
        self.model = settings.ollama_model
        self.max_tokens = settings.ollama_max_tokens
        self.num_ctx = settings.ollama_num_ctx
        self.timeout = settings.ollama_timeout

    @classmethod
    def get_http_client(cls, timeout: int) -> httpx.AsyncClient:
        """Get or create shared HTTP client instance with custom timeout."""
        if cls._http_client is None:
            cls._http_client = httpx.AsyncClient(
                timeout=timeout,
                limits=httpx.Limits(max_keepalive_connections=5, max_connections=10)
            )
        return cls._http_client

    @classmethod
    async def close_http_client(cls) -> None:
        """Close shared HTTP client."""
        if cls._http_client is not None:
            await cls._http_client.aclose()
            cls._http_client = None

    @staticmethod
    def _prepare_for_dossier(person_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Оставляет только человеко-читаемые поля для LLM.
        Убирает технические метаданные (entity_id, source_files[], cascade_metadata).
        Сплющивает additional_data из {"key": {"value": X, "sources": [...]}} → {"key": X}.
        """
        result = {}

        # Основные поля
        for field in ["first_name", "last_name", "middle_name", "age", "gender"]:
            val = person_data.get(field)
            if val not in (None, "", []):
                result[field] = val

        # Массивы идентификаторов и контактов
        for field in ["emails", "phones", "snils", "ipn", "driver_licenses", "birthdays", "addresses", "cities"]:
            val = person_data.get(field)
            if isinstance(val, list) and val:
                result[field] = val
            elif isinstance(val, str) and val:
                result[field] = [val]

        # Сплющиваем additional_data: {"key": {"value": X, "sources": [...]}} → {"key": X}
        additional_data = person_data.get("additional_data", {})
        if additional_data and isinstance(additional_data, dict):
            flat = {}
            for key, value in additional_data.items():
                if isinstance(value, dict) and "values" in value:
                    actual = value["values"]
                elif isinstance(value, dict) and "value" in value:
                    actual = [value["value"]]
                else:
                    actual = value
                if actual not in (None, "", []):
                    flat[key] = actual
            if flat:
                result["additional_data"] = flat

        # Информационно: количество источников
        total_sources = person_data.get("total_sources")
        if total_sources:
            result["total_sources"] = total_sources

        return result

    async def generate_dossier(
        self,
        person_data: Dict[str, Any],
        timeout_seconds: Optional[int] = None
    ) -> tuple[str, float]:
        """
        Generate dossier for a person using Ollama LLM.

        Args:
            person_data: Dictionary with person data
            timeout_seconds: Optional custom timeout

        Returns:
            Tuple of (dossier_text, generation_time)

        Raises:
            httpx.HTTPError: If Ollama request fails
            TimeoutError: If generation times out
        """
        start_time = time.time()

        if timeout_seconds is None:
            timeout_seconds = self.timeout

        # Prepare data: keep only human-readable fields, flatten additional_data
        clean_data = self._prepare_for_dossier(person_data)

        # Format data as JSON
        person_json = json.dumps(clean_data, ensure_ascii=False, indent=2)

        # Build prompt
        prompt = f"{DOSSIER_PROMPT}\n\n📂 Данные для анализа:\n{person_json}"

        logger.info(f"Generating dossier using Ollama model: {self.model}")
        logger.debug(f"Prompt length: {len(prompt)} characters")

        try:
            client = self.get_http_client(timeout_seconds)
            response = await client.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "num_predict": self.max_tokens,
                        "num_ctx": self.num_ctx
                    }
                }
            )

            response.raise_for_status()
            data = response.json()

            # Extract dossier text from response
            dossier_text = data.get("response") or data.get("completion") or ""

            if not dossier_text.strip():
                logger.error(f"Empty response from Ollama. Response data: {data}")
                raise ValueError("Empty response from LLM")

            # Strip markdown asterisks (bold **text**, italic *text*, bullet * item)
            dossier_text = re.sub(r'\*+', '', dossier_text)

            generation_time = time.time() - start_time
            logger.info(f"Dossier generated successfully in {generation_time:.2f} seconds")

            return dossier_text.strip(), generation_time

        except httpx.TimeoutException:
            logger.error(f"Ollama request timed out after {timeout_seconds} seconds")
            raise TimeoutError(f"Dossier generation timed out after {timeout_seconds} seconds")
        except httpx.HTTPStatusError as e:
            logger.error(f"Ollama returned error status {e.response.status_code}: {e.response.text}")
            raise
        except httpx.RequestError as e:
            logger.error(f"Ollama request failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error during dossier generation: {e}")
            raise

    @staticmethod
    def get_dossier_cost() -> Decimal:
        """
        Get cost for dossier generation.

        Returns:
            Cost in RUB
        """
        return Decimal(str(settings.search_cost_dossier))
