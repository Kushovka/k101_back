"""
Генератор заголовков для файлов без заголовков используя LLM (Ollama)

Используется ТОЛЬКО для файлов, где detect_has_header() вернул False.
Анализирует небольшую выборку данных и генерирует осмысленные названия колонок.
"""

import logging
import json
import os
from typing import List, Optional
import pandas as pd
import httpx

logger = logging.getLogger(__name__)


class LLMHeaderGenerator:
    """
    Генерирует заголовки для файлов без заголовков используя LLM (Ollama).

    Преимущества:
    - Работает на маленькой выборке (10-15 строк)
    - Один вызов на файл, а не на каждый chunk
    - Понимает контекст данных
    - Не требует тяжелой feature extraction
    """

    def __init__(
        self,
        ollama_url: str = None,
        model: str = "gemma3:4b",
        timeout: int = 30,
        enabled: bool = True
    ):
        self.ollama_url = ollama_url or os.getenv("OLLAMA_URL", "http://ollama:11434")
        self.model = model
        self.timeout = timeout
        self.enabled = enabled and self._check_ollama_available()

        if not self.enabled:
            logger.warning("LLM header generation is disabled or Ollama is not available")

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

    def generate_headers(self, df: pd.DataFrame, sample_size: int = 15) -> Optional[List[str]]:
        """
        Генерирует заголовки для DataFrame без заголовков

        Args:
            df: DataFrame с числовыми названиями колонок (0, 1, 2...)
            sample_size: количество строк для анализа (по умолчанию 15)

        Returns:
            Список названий колонок или None если генерация не удалась
        """
        if not self.enabled:
            logger.info("LLM header generation is disabled")
            return None

        try:
            # Берем небольшую выборку
            sample = df.head(sample_size)

            # Подготавливаем данные для LLM
            sample_data = []
            for idx, col in enumerate(sample.columns):
                # Берем первые 10 непустых значений
                values = sample[col].dropna().head(10).tolist()
                # Обрезаем длинные значения
                values_str = [str(v)[:100] for v in values]
                sample_data.append({
                    "column_index": idx,
                    "sample_values": values_str
                })

            # Создаем промпт
            prompt = self._create_prompt(sample_data)

            # Вызываем Ollama
            response = self._call_ollama(prompt)

            # Парсим ответ
            headers = self._parse_response(response, len(df.columns))

            if headers and len(headers) == len(df.columns):
                logger.info(f"LLM generated headers: {headers}")
                return headers
            else:
                logger.warning(f"LLM header generation failed or returned wrong number of headers")
                return None

        except Exception as e:
            logger.error(f"LLM header generation error: {e}", exc_info=True)
            return None

    def _create_prompt(self, sample_data: List[dict]) -> str:
        """Создает промпт для генерации заголовков"""

        # Формируем примеры данных
        data_examples = []
        for item in sample_data:
            idx = item["column_index"]
            values = item["sample_values"][:7]  # Первые 7 значений для лучшего контекста
            values_str = ", ".join([f'"{v}"' for v in values])
            data_examples.append(f"Column {idx}: {values_str}")

        data_str = "\n".join(data_examples)

        prompt = f"""You are analyzing a data file WITHOUT headers. Your task is to generate meaningful column names based on the data content.

Data sample (first 10-15 rows):
{data_str}

IMPORTANT INSTRUCTIONS:

1. ANALYZE THE DATA CONTENT, not just patterns. Understand what each column represents.

2. Use standard English column names with snake_case format (e.g., first_name, not firstName or FirstName).

3. Common column types you might encounter:
   - Personal data: first_name, last_name, middle_name (or patronymic for Russian names), full_name
   - Contact info: email, phone, mobile_phone, work_phone, home_phone
   - Identity: passport_number, passport_serial, snils, inn, driver_license
   - Demographics: age, gender, birthday, birth_date
   - Location: country, region, city, address, street, postal_code, zip_code
   - Work: company, company_name, organization, position, job_title, salary, department
   - Vehicle: car_brand, car_model, license_plate, vin, year
   - Dates: registration_date, created_at, updated_at, start_date, end_date, hire_date
   - Finance: price, amount, balance, payment, cost
   - Other: id, user_id, comment, notes, description, status, category, type

4. CONTEXT MATTERS:
   - If you see "@" and "." - it's likely email
   - If you see 7+ digits (especially starting with +7, 8, or formatted) - it's likely phone
   - If you see several Cyrillic words together - it might be full_name
   - If you see single Cyrillic words in separate columns - likely first_name, last_name, middle_name
   - If you see dates (DD.MM.YYYY or similar) - identify what type of date
   - If you see М/Ж or male/female - it's gender
   - If you see numbers 1-120 - could be age
   - If you see XXX-XXX-XXX XX (11 digits) - it's snils
   - If you see 10-12 digits - could be inn
   - Car brands (Toyota, Lada, etc.) - car_brand or vehicle_make

5. BE SPECIFIC but REASONABLE:
   - Don't just name columns "data1", "value2" - analyze the content
   - If it's clearly a phone but not sure which type - use "phone"
   - If it's clearly a name but can't determine which part - use "name" or "full_name"
   - If truly unclear - use descriptive names like "numeric_value", "text_data", "identifier"

6. AVOID RUSSIAN TRANSLITERATION:
   - Use "first_name" NOT "imya"
   - Use "last_name" NOT "familiya"
   - Use "middle_name" or "patronymic" NOT "otchestvo"

7. Return ONLY a JSON array with column names, nothing else:
["column_name_1", "column_name_2", ...]

Example outputs:
["last_name", "first_name", "middle_name", "phone", "email", "city", "age"]
["company_name", "contact_person", "phone", "email", "address", "registration_date"]
["license_plate", "car_brand", "car_model", "year", "owner_name", "owner_phone"]

Now analyze the data and return the JSON array:"""

        return prompt

    def _call_ollama(self, prompt: str) -> str:
        """Вызывает Ollama API"""
        try:
            logger.info(f"Calling Ollama at {self.ollama_url} with model {self.model}")

            response = httpx.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.2,  # Немного повышаем для креативности в названиях
                        "num_predict": 400,  # Увеличиваем лимит для большего количества колонок
                    }
                },
                timeout=self.timeout
            )

            response.raise_for_status()
            result = response.json()
            llm_response = result.get("response", "")

            logger.debug(f"Ollama response: {llm_response[:200]}")
            return llm_response

        except httpx.TimeoutException:
            logger.error(f"Ollama request timed out after {self.timeout}s")
            raise
        except httpx.HTTPStatusError as e:
            logger.error(f"Ollama HTTP error: {e.response.status_code} - {e.response.text}")
            raise
        except Exception as e:
            logger.error(f"Ollama API call failed: {e}")
            raise

    def _parse_response(self, response: str, expected_count: int) -> Optional[List[str]]:
        """Парсит ответ LLM и извлекает названия колонок"""
        try:
            # Убираем markdown форматирование если есть
            response = response.strip()

            # Ищем JSON массив в ответе
            # Иногда LLM может добавить текст до/после JSON
            json_start = response.find("[")
            json_end = response.rfind("]") + 1

            if json_start == -1 or json_end == 0:
                logger.warning(f"No JSON array found in LLM response: {response[:200]}")
                return None

            json_str = response[json_start:json_end]

            # Парсим JSON
            headers = json.loads(json_str)

            # Валидация
            if not isinstance(headers, list):
                logger.warning(f"LLM returned non-list response: {type(headers)}")
                return None

            if len(headers) != expected_count:
                logger.warning(
                    f"LLM returned {len(headers)} headers, expected {expected_count}. "
                    f"Will pad or truncate."
                )
                # Если мало - дополняем
                while len(headers) < expected_count:
                    headers.append(f"column_{len(headers)}")
                # Если много - обрезаем
                headers = headers[:expected_count]

            # Очистка и валидация названий
            cleaned_headers = []
            for i, header in enumerate(headers):
                # Убираем пробелы, переводим в lower case
                cleaned = str(header).strip().lower()

                # Заменяем пробелы на подчеркивания
                cleaned = cleaned.replace(" ", "_")
                cleaned = cleaned.replace("-", "_")

                # Убираем недопустимые символы (оставляем только буквы, цифры, подчеркивания)
                cleaned = "".join(c for c in cleaned if c.isalnum() or c == "_")

                # Если пустое - генерируем fallback
                if not cleaned:
                    cleaned = f"column_{i}"

                # Проверяем, что не начинается с цифры
                if cleaned and cleaned[0].isdigit():
                    cleaned = f"col_{cleaned}"

                cleaned_headers.append(cleaned)

            return cleaned_headers

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse LLM response as JSON: {e}")
            logger.debug(f"Response was: {response[:500]}")
            return None
        except Exception as e:
            logger.error(f"Error parsing LLM response: {e}", exc_info=True)
            return None


def create_llm_header_generator(enabled: bool = None) -> LLMHeaderGenerator:
    """
    Фабрика для создания генератора заголовков с настройками из окружения

    Переменные окружения:
    - USE_LLM_HEADER_GENERATION: включить/выключить (true/false)
    - OLLAMA_URL: URL Ollama сервера (по умолчанию http://ollama:11434)
    - LLM_MODEL: модель для использования (по умолчанию gemma3:4b)
    - LLM_TIMEOUT: таймаут в секундах (по умолчанию 30)
    """
    if enabled is None:
        enabled = os.getenv("USE_LLM_HEADER_GENERATION", "true").lower() == "true"

    return LLMHeaderGenerator(
        ollama_url=os.getenv("OLLAMA_URL", "http://ollama:11434"),
        model=os.getenv("LLM_MODEL", "gemma3:4b"),
        timeout=int(os.getenv("LLM_TIMEOUT", "30")),
        enabled=enabled
    )
