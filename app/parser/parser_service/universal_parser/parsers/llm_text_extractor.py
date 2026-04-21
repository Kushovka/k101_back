"""
Smart Text Extractor с Template Learning

Использует LLM для анализа выборки данных и создания шаблона извлечения.
Шаблон затем применяется ко всему файлу через быстрый regex.
"""

import logging
import json
import os
import re
from typing import Dict, Optional, List, Any
import httpx

logger = logging.getLogger(__name__)


class LLMTextExtractor:
    """
    Извлекает структурированные данные из неструктурированного текста.

    Стратегия:
    1. LLM анализирует выборку (20-50 строк)
    2. Создает шаблон извлечения
    3. Применяет шаблон к остальному файлу (быстро, без LLM)
    """

    def __init__(
        self,
        ollama_url: str = None,
        model: str = "gemma3:4b",
        timeout: int = 30,
        enabled: bool = True,
        sample_size: int = 50
    ):
        self.ollama_url = ollama_url or os.getenv("OLLAMA_URL", "http://ollama:11434")
        self.model = model
        self.timeout = timeout
        self.sample_size = sample_size
        self.enabled = enabled and self._check_ollama_available()

        if not self.enabled:
            logger.warning("LLM text extraction is disabled or Ollama is not available")

    def _check_ollama_available(self) -> bool:
        """Проверяет доступность Ollama сервера"""
        try:
            response = httpx.get(f"{self.ollama_url}/api/tags", timeout=5)
            available = response.status_code == 200
            if available:
                logger.info(f"Ollama is available at {self.ollama_url}")
            return available
        except Exception as e:
            logger.warning(f"Ollama not available at {self.ollama_url}: {e}")
            return False

    def learn_template(self, sample_lines: List[str]) -> Optional[Dict[str, Any]]:
        """
        Анализирует выборку строк и создает шаблон извлечения

        Args:
            sample_lines: Первые 20-50 строк файла

        Returns:
            Шаблон извлечения или None при ошибке
        """
        if not self.enabled:
            return None

        try:
            # Берем только первые 20 строк для анализа
            sample_text = "\n".join(sample_lines[:20])

            # Создаем промпт для template learning
            prompt = self._create_template_prompt(sample_text)

            # Вызываем LLM
            response = self._call_ollama(prompt)

            # Парсим шаблон
            template = self._parse_template(response)

            if template:
                logger.info(f"✅ LLM learned template: structure={template.get('structure')}, "
                          f"fields={len(template.get('fields', []))}")
                return template
            else:
                logger.warning("LLM template learning failed")
                return None

        except Exception as e:
            logger.error(f"LLM template learning error: {e}", exc_info=True)
            return None

    def _create_template_prompt(self, sample_text: str) -> str:
        """Создает промпт для template learning"""

        prompt = f"""Analyze these sample lines from a text file and determine the data structure.

Sample lines (first 20):
{sample_text}

Your task:
1. Determine if data is TABULAR (consistent separator) or FREE_TEXT (unstructured)
2. If tabular - identify the separator (tab, comma, semicolon, pipe, space)
3. Identify what data fields are present in the text
4. For each field, provide a regex pattern to extract it

Common fields:
- email: email addresses
- phone: phone numbers (any format)
- first_name, last_name, middle_name: person names
- full_name: complete name
- company: company/organization name
- address: postal address
- city: city name
- snils: SNILS number (XXX-XXX-XXX XX format)
- inn: INN number (10-12 digits)
- birthday: birth date
- age: age in years

Return ONLY JSON (no markdown, no explanation):
{{
  "structure": "tabular" or "free_text",
  "separator": "\\t" or "," or ";" or "|" or " " or null,
  "fields": [
    {{
      "name": "email",
      "position": 2,
      "pattern": "[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\\.[a-zA-Z]{{2,}}"
    }},
    {{
      "name": "phone",
      "position": 3,
      "pattern": "[\\+\\d][\\d\\(\\)\\-\\s]{{6,}}"
    }}
  ]
}}

Notes:
- "position" is only for tabular data (0-indexed column number)
- "pattern" is a regex pattern to extract the field
- If free_text, position can be null
- Escape special regex characters with backslash

JSON:"""

        return prompt

    def _call_ollama(self, prompt: str) -> str:
        """Вызывает Ollama API"""
        try:
            logger.info(f"Calling Ollama for template learning")

            response = httpx.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.1,
                        "num_predict": 800,
                    }
                },
                timeout=self.timeout
            )

            response.raise_for_status()
            result = response.json()
            llm_response = result.get("response", "")

            logger.debug(f"Ollama response: {llm_response[:300]}")
            return llm_response

        except Exception as e:
            logger.error(f"Ollama API call failed: {e}")
            raise

    def _parse_template(self, response: str) -> Optional[Dict[str, Any]]:
        """Парсит ответ LLM и извлекает шаблон"""
        try:
            # Убираем markdown если есть
            response = response.strip()

            # Ищем JSON в ответе
            json_start = response.find("{")
            json_end = response.rfind("}") + 1

            if json_start == -1 or json_end == 0:
                logger.warning(f"No JSON found in LLM response: {response[:200]}")
                return None

            json_str = response[json_start:json_end]

            # Парсим JSON
            template = json.loads(json_str)

            # Валидация
            if not isinstance(template, dict):
                logger.warning(f"Template is not a dict: {type(template)}")
                return None

            if "structure" not in template:
                logger.warning("Template missing 'structure' field")
                return None

            if template["structure"] not in ["tabular", "free_text"]:
                logger.warning(f"Invalid structure: {template['structure']}")
                return None

            if "fields" not in template or not isinstance(template["fields"], list):
                logger.warning("Template missing or invalid 'fields'")
                return None

            # Валидация полей
            for field in template["fields"]:
                if "name" not in field or "pattern" not in field:
                    logger.warning(f"Field missing name or pattern: {field}")
                    continue

                # Компилируем regex для проверки
                try:
                    re.compile(field["pattern"])
                except re.error as e:
                    logger.warning(f"Invalid regex pattern for {field['name']}: {e}")
                    field["pattern"] = None

            # Фильтруем поля с невалидными паттернами
            template["fields"] = [f for f in template["fields"] if f.get("pattern")]

            logger.info(f"Template parsed successfully: {len(template['fields'])} fields")
            return template

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse template JSON: {e}")
            logger.debug(f"Response was: {response[:500]}")
            return None
        except Exception as e:
            logger.error(f"Error parsing template: {e}", exc_info=True)
            return None

    def apply_template_to_line(self, line: str, template: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Применяет шаблон к одной строке

        Args:
            line: Строка текста
            template: Шаблон извлечения

        Returns:
            Извлеченные данные или None
        """
        if not template:
            return None

        try:
            record = {}
            structure = template.get("structure")
            fields = template.get("fields", [])

            if structure == "tabular":
                # Табличный формат - разбиваем по разделителю
                separator = template.get("separator", "\t")
                # Обрабатываем escape sequences
                if separator == "\\t":
                    separator = "\t"
                elif separator == "\\n":
                    separator = "\n"

                parts = line.strip().split(separator)

                for field in fields:
                    field_name = field.get("name")
                    position = field.get("position")
                    pattern = field.get("pattern")

                    if position is not None and position < len(parts):
                        value = parts[position].strip()

                        # Валидируем через regex если есть паттерн
                        if pattern and value:
                            try:
                                if re.search(pattern, value):
                                    record[field_name] = value
                            except re.error:
                                # Если regex невалиден, берем значение как есть
                                record[field_name] = value
                        elif value:
                            record[field_name] = value

            else:
                # Free text - ищем паттерны по всей строке
                for field in fields:
                    field_name = field.get("name")
                    pattern = field.get("pattern")

                    if pattern:
                        try:
                            match = re.search(pattern, line)
                            if match:
                                record[field_name] = match.group(0)
                        except re.error as e:
                            logger.debug(f"Regex error for {field_name}: {e}")
                            continue

            return record if record else None

        except Exception as e:
            logger.debug(f"Error applying template to line: {e}")
            return None


def create_llm_text_extractor(enabled: bool = None) -> LLMTextExtractor:
    """
    Фабрика для создания text extractor с настройками из окружения

    Переменные окружения:
    - USE_LLM_TEXT_EXTRACTION: включить/выключить (true/false)
    - TXT_LLM_SAMPLE_SIZE: размер выборки для template learning
    - OLLAMA_URL: URL Ollama сервера
    - LLM_MODEL: модель для использования
    - LLM_TIMEOUT: таймаут в секундах
    """
    if enabled is None:
        enabled = os.getenv("USE_LLM_TEXT_EXTRACTION", "true").lower() == "true"

    return LLMTextExtractor(
        ollama_url=os.getenv("OLLAMA_URL", "http://ollama:11434"),
        model=os.getenv("LLM_MODEL", "gemma3:4b"),
        timeout=int(os.getenv("LLM_TIMEOUT", "30")),
        enabled=enabled,
        sample_size=int(os.getenv("TXT_LLM_SAMPLE_SIZE", "50"))
    )
