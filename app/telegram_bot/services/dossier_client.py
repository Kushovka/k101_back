import asyncio
import aiohttp
import json
import os
import logging
from typing import Any, Dict, Optional

from services.prompt import prompt as lm_prompt

logger = logging.getLogger(__name__)

class DossierClient:
    def __init__(self) -> None:
        self.ollama_url: str = os.getenv("OLLAMA_URL", "http://ollama:11434")
        self.model: str = os.getenv("LLM_MODEL", "gemma3:4b")
        self.max_tokens: int = int(os.getenv("OLLAMA_MAX_TOKENS", "15000"))
        self.num_ctx: int = int(os.getenv("OLLAMA_NUM_CTX", "32768"))
        self.stream: bool = os.getenv("OLLAMA_STREAM", "False").lower() == "true"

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
        for field in ["emails", "phones", "snils", "ipn", "birthdays", "addresses", "cities"]:
            val = person_data.get(field)
            if isinstance(val, list) and val:
                result[field] = val
            elif isinstance(val, str) and val:
                result[field] = [val]

        # Сплющиваем additional_data: {"key": {"value": X, "sources": [...]}} → {"key": X}
        # Также обрабатываем отдельные ключи из additional_data, попавшие в person_data напрямую
        SYSTEM_FIELDS = {
            "entity_id", "entity_type", "source_files", "cascade_metadata",
            "first_seen", "last_updated", "additional_data", "relevance_score",
            "is_dynamic_entity", "grouped_data", "grouped_sources",
            "emails", "phones", "snils", "ipn", "birthdays", "addresses", "cities",
            "first_name", "last_name", "middle_name", "age", "gender", "total_sources"
        }
        flat = {}
        for key, value in person_data.items():
            if key in SYSTEM_FIELDS:
                continue
            if isinstance(value, dict) and "values" in value and "sources" in value:
                actual = value["values"]
            elif isinstance(value, dict) and "value" in value and "sources" in value:
                actual = [value["value"]]
            else:
                actual = value
            if actual not in (None, "", []):
                flat[key] = actual
        if flat:
            result["additional_data"] = flat

        # additional_data с entity уровня (старый формат)
        entity_additional = person_data.get("additional_data", {})
        if entity_additional and isinstance(entity_additional, dict):
            ad = result.setdefault("additional_data", {})
            for key, value in entity_additional.items():
                if isinstance(value, dict) and "value" in value:
                    actual = value["value"]
                else:
                    actual = value
                if actual not in (None, "", []) and key not in ad:
                    ad[key] = actual

        # Информационно: количество источников
        total_sources = person_data.get("total_sources")
        if total_sources:
            result["total_sources"] = total_sources

        return result

    async def generate_dossier(
        self,
        person_data: Dict[str, Any],
        timeout_seconds: int = 300
    ) -> str:
        """
        Генерация досье с помощью Ollama.
        - person_data: словарь с данными человека
        - timeout_seconds: таймаут для запроса к модели
        """
        # Подготавливаем данные: только человеко-читаемые поля, без технических метаданных
        prepared = self._prepare_for_dossier(person_data)

        # Минимизируем JSON для экономии токенов
        person_json = json.dumps(
            prepared,
            ensure_ascii=False,
            separators=(",", ":")
        )
        prompt = f"{lm_prompt}\n\n📂 Данные для анализа:\n{person_json}"

        logger.info("DossierClient: sending request to Ollama: %s (model=%s)", self.ollama_url, self.model)
        logger.debug("Prompt length: %d chars", len(prompt))

        try:
            timeout = aiohttp.ClientTimeout(total=timeout_seconds)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"{self.ollama_url}/api/generate",
                    json={
                        "model": self.model,
                        "prompt": prompt,
                        "stream": self.stream,
                        "options": {
                            "num_predict": self.max_tokens,
                            "num_ctx": self.num_ctx
                        }
                    }
                ) as resp:
                    raw = await resp.text()
                    logger.info("Ollama response status=%s", resp.status)
                    logger.debug("Ollama raw response (truncated 2000 chars): %s", raw[:2000])

                    if resp.status != 200:
                        logger.error("Non-200 status from Ollama: %s", resp.status)
                        return f"❌ Ошибка генерации досье (код {resp.status})"

                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError as e:
                        logger.exception("Failed to parse JSON from Ollama: %s", e)
                        return "❌ Ошибка генерации досье (не удалось распарсить ответ модели)."

                    # Поддержка разных форматов ответа
                    content = data.get("response") or data.get("completion") or ""
                    if content.strip():
                        return content.strip()

                    logger.error("Unexpected payload format: %s", json.dumps(data)[:2000])
                    return "❌ Ошибка генерации досье (неожиданный формат ответа модели)."

        except asyncio.TimeoutError:
            logger.exception("Timeout while calling Ollama")
            return "❌ Ошибка генерации досье (превышен таймаут модели)."
        except aiohttp.ClientError as e:
            logger.exception("HTTP error calling Ollama: %s", e)
            return f"❌ Ошибка при обращении к модели: {e}"
        except Exception as e:
            logger.exception("Unexpected exception calling Ollama: %s", e)
            return f"❌ Внутренняя ошибка при генерации досье: {e}"
