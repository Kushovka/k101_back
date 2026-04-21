"""
Автоматическая классификация файлов через LLM (Ollama)

Определяет группу/категорию загруженного файла на основе анализа
первых 10-20 строк содержимого.

Использует локальный Ollama сервер с моделью gemma3:4b.
"""

import os
import json
import logging
from enum import Enum
from pathlib import Path
from typing import Optional, Dict, Any, List
from datetime import datetime

import httpx
import pandas as pd

logger = logging.getLogger(__name__)


class FileGroup(str, Enum):
    """Предустановленные группы файлов"""

    PERSONAL_INFO = "Личная информация"
    TELEGRAM_BASES = "Телеграм базы"
    DELIVERY_LOGISTICS = "Доставка/Логистика"
    HR_PERSONNEL = "HR/Кадры"
    FINANCIAL = "Финансовые данные"
    VEHICLE_DATA = "Автомобильные данные"
    COMPANY_DATA = "Компании и организации"
    UNCLASSIFIED = "Неклассифицировано"
    CUSTOM = "Пользовательская группа"

    @classmethod
    def get_description(cls, group: 'FileGroup') -> str:
        """Получить описание группы"""
        descriptions = {
            cls.PERSONAL_INFO: "ФИО, телефоны, email, адреса физических лиц",
            cls.TELEGRAM_BASES: "Данные пользователей Telegram (username, user_id, phone)",
            cls.DELIVERY_LOGISTICS: "Адреса доставки, треки, заказы, курьеры",
            cls.HR_PERSONNEL: "Сотрудники, зарплаты, должности, отделы",
            cls.FINANCIAL: "Платежи, счета, транзакции, балансы",
            cls.VEHICLE_DATA: "VIN, гос. номера, марки и модели автомобилей",
            cls.COMPANY_DATA: "ИНН, ОГРН, КПП, названия компаний",
            cls.UNCLASSIFIED: "Не удалось определить группу или смешанные данные",
            cls.CUSTOM: "Группа установлена администратором вручную"
        }
        return descriptions.get(group, "")

    @classmethod
    def get_all_for_prompt(cls) -> str:
        """Получить список всех групп для промпта LLM"""
        groups = [
            f'1. "{cls.PERSONAL_INFO.value}" - файлы с ФИО, телефонами, email, адресами физических лиц',
            f'2. "{cls.TELEGRAM_BASES.value}" - данные пользователей Telegram (username, user_id, phone, имена)',
            f'3. "{cls.DELIVERY_LOGISTICS.value}" - адреса доставки, треки, заказы, курьеры',
            f'4. "{cls.HR_PERSONNEL.value}" - сотрудники, зарплаты, должности, отделы',
            f'5. "{cls.FINANCIAL.value}" - платежи, счета, транзакции, балансы',
            f'6. "{cls.VEHICLE_DATA.value}" - VIN, гос. номера, марки, модели автомобилей',
            f'7. "{cls.COMPANY_DATA.value}" - ИНН, ОГРН, КПП, названия компаний',
            f'8. "{cls.UNCLASSIFIED.value}" - не удалось определить группу или смешанные данные'
        ]
        return '\n'.join(groups)


class FileClassifier:
    """
    Классификатор файлов через LLM

    Анализирует первые N строк файла и определяет его группу/категорию.
    """

    def __init__(
        self,
        ollama_url: str = None,
        model: str = None,
        timeout: int = None,
        sample_size: int = None,
        max_bytes: int = None,
        min_confidence: float = None
    ):
        """
        Инициализация классификатора

        Args:
            ollama_url: URL Ollama сервера (по умолчанию из env)
            model: Название модели LLM (по умолчанию gemma3:4b)
            timeout: Таймаут запроса в секундах (по умолчанию 180)
            sample_size: Количество строк для анализа (по умолчанию 15)
            max_bytes: Максимум байт для чтения (по умолчанию 100KB)
            min_confidence: Минимальная уверенность (по умолчанию 0.7)
        """
        self.ollama_url = ollama_url or os.getenv("OLLAMA_URL", "http://ollama:11434")
        self.model = model or os.getenv("LLM_MODEL", "gemma3:4b")
        self.timeout = timeout or int(os.getenv("CLASSIFICATION_TIMEOUT", "180"))
        self.sample_size = sample_size or int(os.getenv("CLASSIFICATION_SAMPLE_SIZE", "15"))
        self.max_bytes = max_bytes or int(os.getenv("CLASSIFICATION_MAX_BYTES", "100000"))
        self.min_confidence = min_confidence or float(os.getenv("MIN_CLASSIFICATION_CONFIDENCE", "0.7"))

        self.enabled = self._check_ollama_available()

        if not self.enabled:
            logger.warning(f"[CLASSIFIER] Ollama недоступен по адресу {self.ollama_url}")
        else:
            logger.info(f"[CLASSIFIER] Инициализирован: model={self.model}, timeout={self.timeout}s, sample={self.sample_size}")

    def _check_ollama_available(self) -> bool:
        """Проверить доступность Ollama сервера"""
        try:
            response = httpx.get(f"{self.ollama_url}/api/tags", timeout=5)
            return response.status_code == 200
        except Exception as e:
            logger.error(f"[CLASSIFIER] Ошибка проверки Ollama: {e}")
            return False

    async def classify_file(
        self,
        file_path: Path = None,
        s3_key: str = None,
        s3_bucket: str = None,
        file_type: str = None,
        raw_file_id: str = None
    ) -> Optional[Dict[str, Any]]:
        """
        Классифицировать файл через LLM

        Args:
            file_path: Путь к локальному файлу (если уже скачан)
            s3_key: Ключ файла в S3 (если не скачан)
            s3_bucket: Bucket S3
            file_type: Тип файла (csv, xlsx, pdf, sql, txt)
            raw_file_id: UUID файла в БД (для логирования)

        Returns:
            {
                'group': 'Личная информация',
                'confidence': 0.95,
                'reasoning': 'Файл содержит ФИО, телефоны и email',
                'classified_at': '2025-01-15T10:00:00Z',
                'sample_size': 15
            }

            Или None если классификация не удалась
        """
        if not self.enabled:
            logger.warning(f"[CLASSIFIER] Ollama отключен, пропускаем классификацию")
            return None

        try:
            logger.info(f"[CLASSIFIER] Начало классификации: raw_file_id={raw_file_id}, type={file_type}")

            # Шаг 1: Прочитать sample из файла
            sample_data = await self._read_file_sample(
                file_path=file_path,
                s3_key=s3_key,
                s3_bucket=s3_bucket,
                file_type=file_type
            )

            if not sample_data:
                logger.error(f"[CLASSIFIER] Не удалось прочитать sample из файла")
                return None

            logger.debug(f"[CLASSIFIER] Прочитано {len(sample_data)} символов sample")

            # Шаг 2: Создать промпт для LLM
            prompt = self._create_classification_prompt(sample_data, file_type or "unknown")

            # Шаг 3: Вызвать Ollama API
            llm_response = await self._call_ollama(prompt)

            if not llm_response:
                logger.error(f"[CLASSIFIER] LLM не вернул ответ")
                return None

            # Шаг 4: Распарсить JSON ответ
            result = self._parse_classification_response(llm_response)

            if not result:
                logger.error(f"[CLASSIFIER] Не удалось распарсить ответ LLM")
                return None

            # Шаг 5: Проверить confidence
            if result['confidence'] < self.min_confidence:
                logger.warning(
                    f"[CLASSIFIER] Низкая уверенность {result['confidence']:.2f} < {self.min_confidence}, "
                    f"устанавливаем группу '{FileGroup.UNCLASSIFIED.value}'"
                )
                result['group'] = FileGroup.UNCLASSIFIED.value

            # Добавить метаданные
            result['classified_at'] = datetime.utcnow().isoformat() + 'Z'
            result['sample_size'] = self.sample_size

            logger.info(
                f"[CLASSIFIER] ✅ Классификация завершена: group='{result['group']}', "
                f"confidence={result['confidence']:.2f}"
            )

            return result

        except Exception as e:
            logger.error(f"[CLASSIFIER] ❌ Ошибка классификации: {e}", exc_info=True)
            return None

    async def _read_file_sample(
        self,
        file_path: Path = None,
        s3_key: str = None,
        s3_bucket: str = None,
        file_type: str = None
    ) -> Optional[str]:
        """
        Прочитать первые N строк файла для классификации

        Args:
            file_path: Локальный путь к файлу
            s3_key: Ключ S3
            s3_bucket: Bucket S3
            file_type: Тип файла

        Returns:
            Строка с sample данными или None
        """
        if file_path:
            # Читаем из локального файла (быстро, файл уже на SSD)
            return await self._read_local_file_sample(file_path, file_type)
        elif s3_key and s3_bucket:
            # Читаем из S3 с Range Request
            return await self._read_s3_file_sample(s3_key, s3_bucket, file_type)
        else:
            logger.error("[CLASSIFIER] Нужен file_path ИЛИ s3_key+s3_bucket")
            return None

    async def _read_local_file_sample(
        self,
        file_path: Path,
        file_type: str = None
    ) -> Optional[str]:
        """
        Прочитать sample из локального файла

        Стратегии по типу файла:
        - CSV/TXT: Первые N строк
        - Excel: Первые N строк первого листа
        - PDF: Первые 2 страницы (текст)
        - SQL: Первые N INSERT statements
        """
        try:
            file_path = Path(file_path)

            if not file_path.exists():
                logger.error(f"[CLASSIFIER] Файл не найден: {file_path}")
                return None

            file_type = file_type or file_path.suffix.lower().lstrip('.')

            # CSV/TXT файлы
            if file_type in ['csv', 'txt']:
                return await self._read_csv_txt_sample(file_path)

            # Excel файлы
            elif file_type in ['xlsx', 'xls', 'xlsb']:
                return await self._read_excel_sample(file_path)

            # PDF файлы
            elif file_type == 'pdf':
                return await self._read_pdf_sample(file_path)

            # SQL файлы
            elif file_type == 'sql':
                return await self._read_sql_sample(file_path)

            # Неизвестный тип - пробуем как текст
            else:
                logger.warning(f"[CLASSIFIER] Неизвестный тип файла '{file_type}', пробуем как текст")
                return await self._read_csv_txt_sample(file_path)

        except Exception as e:
            logger.error(f"[CLASSIFIER] Ошибка чтения локального файла: {e}", exc_info=True)
            return None

    async def _read_csv_txt_sample(self, file_path: Path) -> Optional[str]:
        """Прочитать первые N строк CSV/TXT файла"""
        try:
            # Попробуем разные кодировки
            for encoding in ['utf-8', 'windows-1251', 'cp1252', 'latin-1']:
                try:
                    with open(file_path, 'r', encoding=encoding) as f:
                        lines = []
                        for i, line in enumerate(f):
                            if i >= self.sample_size:
                                break
                            lines.append(line.strip())

                        if lines:
                            logger.debug(f"[CLASSIFIER] Прочитано {len(lines)} строк с кодировкой {encoding}")
                            return '\n'.join(lines)

                except UnicodeDecodeError:
                    continue

            logger.error(f"[CLASSIFIER] Не удалось декодировать файл ни с одной кодировкой")
            return None

        except Exception as e:
            logger.error(f"[CLASSIFIER] Ошибка чтения CSV/TXT: {e}")
            return None

    async def _read_excel_sample(self, file_path: Path) -> Optional[str]:
        """Прочитать первые N строк Excel файла"""
        try:
            # Читаем первые N строк первого листа
            df = pd.read_excel(file_path, nrows=self.sample_size, sheet_name=0)

            # Конвертируем в текст (с заголовками)
            lines = [','.join(map(str, df.columns))]  # Заголовки
            for _, row in df.iterrows():
                lines.append(','.join(map(str, row.values)))

            logger.debug(f"[CLASSIFIER] Прочитано {len(df)} строк из Excel")
            return '\n'.join(lines)

        except Exception as e:
            logger.error(f"[CLASSIFIER] Ошибка чтения Excel: {e}")
            return None

    async def _read_pdf_sample(self, file_path: Path) -> Optional[str]:
        """Прочитать первые страницы PDF"""
        try:
            import PyPDF2

            with open(file_path, 'rb') as f:
                pdf_reader = PyPDF2.PdfReader(f)

                # Читаем первые 2 страницы
                pages_to_read = min(2, len(pdf_reader.pages))
                text_parts = []

                for i in range(pages_to_read):
                    page = pdf_reader.pages[i]
                    text = page.extract_text()
                    if text:
                        text_parts.append(text)

                if text_parts:
                    full_text = '\n'.join(text_parts)
                    # Ограничим длину
                    lines = full_text.split('\n')[:self.sample_size]
                    logger.debug(f"[CLASSIFIER] Прочитано {len(lines)} строк из PDF")
                    return '\n'.join(lines)

            return None

        except Exception as e:
            logger.error(f"[CLASSIFIER] Ошибка чтения PDF: {e}")
            return None

    async def _read_sql_sample(self, file_path: Path) -> Optional[str]:
        """Прочитать первые INSERT statements из SQL"""
        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                lines = []
                insert_count = 0

                for line in f:
                    line = line.strip()
                    if line.upper().startswith('INSERT'):
                        lines.append(line)
                        insert_count += 1

                        if insert_count >= self.sample_size:
                            break

                if lines:
                    logger.debug(f"[CLASSIFIER] Прочитано {len(lines)} INSERT statements")
                    return '\n'.join(lines)

            return None

        except Exception as e:
            logger.error(f"[CLASSIFIER] Ошибка чтения SQL: {e}")
            return None

    async def _read_s3_file_sample(
        self,
        s3_key: str,
        s3_bucket: str,
        file_type: str = None
    ) -> Optional[str]:
        """
        Прочитать sample из S3 используя Range Request

        Для CSV/TXT: Range Request (первые max_bytes)
        Для Excel/PDF: Придется скачать файл целиком (временно)
        """
        # TODO: Реализовать если нужно читать напрямую из S3
        # Пока что предполагается, что файл уже скачан на SSD cache
        logger.warning("[CLASSIFIER] Чтение из S3 напрямую не реализовано, используйте file_path")
        return None

    def _create_classification_prompt(self, sample_data: str, file_type: str) -> str:
        """
        Создать промпт для LLM классификации

        Args:
            sample_data: Выборка данных (первые строки)
            file_type: Тип файла

        Returns:
            Текст промпта на русском языке
        """
        groups_list = FileGroup.get_all_for_prompt()

        prompt = f"""Проанализируй выборку данных из файла и определи его группу/категорию.

Выборка данных (первые {self.sample_size} строк, тип файла: {file_type}):
```
{sample_data}
```

Доступные группы:
{groups_list}

Инструкции:
- Проанализируй содержимое данных (названия колонок, типы значений, паттерны)
- Выбери ОДНУ наиболее подходящую группу из списка выше
- Укажи уровень уверенности (0.0 - 1.0)
- Если не уверен или данные смешанные - выбирай "Неклассифицировано"
- Если в файле несколько типов данных - выбирай преобладающий тип

Верни ТОЛЬКО JSON (без markdown, без пояснений):
{{
  "group": "название группы из списка выше",
  "confidence": 0.95,
  "reasoning": "краткое объяснение выбора (1-2 предложения на русском)"
}}

JSON:"""

        return prompt

    async def _call_ollama(self, prompt: str) -> Optional[str]:
        """
        Вызвать Ollama API для генерации ответа

        Args:
            prompt: Промпт для LLM

        Returns:
            Текст ответа от LLM или None
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.ollama_url}/api/generate",
                    json={
                        "model": self.model,
                        "prompt": prompt,
                        "stream": False,
                        "options": {
                            "temperature": 0.2,  # Низкая температура для детерминированности
                            "num_predict": 500,  # Максимум токенов
                        }
                    },
                    timeout=self.timeout
                )

                response.raise_for_status()

                data = response.json()
                llm_response = data.get('response', '').strip()

                logger.debug(f"[CLASSIFIER] LLM ответ: {llm_response[:200]}...")

                return llm_response

        except httpx.TimeoutException:
            logger.error(f"[CLASSIFIER] Таймаут Ollama запроса ({self.timeout}s)")
            return None
        except Exception as e:
            logger.error(f"[CLASSIFIER] Ошибка вызова Ollama: {e}", exc_info=True)
            return None

    def _parse_classification_response(self, llm_response: str) -> Optional[Dict[str, Any]]:
        """
        Распарсить JSON ответ от LLM

        Args:
            llm_response: Текст ответа от LLM

        Returns:
            {
                'group': 'Личная информация',
                'confidence': 0.95,
                'reasoning': '...'
            }

            Или None если не удалось распарсить
        """
        try:
            # Убираем markdown код блоки если есть
            cleaned_response = llm_response.strip()
            if cleaned_response.startswith('```json'):
                cleaned_response = cleaned_response[7:]
            if cleaned_response.startswith('```'):
                cleaned_response = cleaned_response[3:]
            if cleaned_response.endswith('```'):
                cleaned_response = cleaned_response[:-3]

            cleaned_response = cleaned_response.strip()

            # Парсим JSON
            data = json.loads(cleaned_response)

            # Валидация
            if 'group' not in data or 'confidence' not in data:
                logger.error(f"[CLASSIFIER] Отсутствуют обязательные поля в ответе LLM")
                return None

            # Проверяем что группа существует
            group_name = data['group']
            valid_groups = [g.value for g in FileGroup]

            if group_name not in valid_groups:
                logger.warning(
                    f"[CLASSIFIER] Группа '{group_name}' не найдена в списке, "
                    f"устанавливаем '{FileGroup.UNCLASSIFIED.value}'"
                )
                group_name = FileGroup.UNCLASSIFIED.value

            # Нормализуем confidence
            confidence = float(data['confidence'])
            confidence = max(0.0, min(1.0, confidence))  # Clamp to [0.0, 1.0]

            return {
                'group': group_name,
                'confidence': confidence,
                'reasoning': data.get('reasoning', 'Нет объяснения'),
                'raw_response': llm_response  # Сохраняем сырой ответ
            }

        except json.JSONDecodeError as e:
            logger.error(f"[CLASSIFIER] Ошибка парсинга JSON: {e}, ответ: {llm_response[:200]}")
            return None
        except Exception as e:
            logger.error(f"[CLASSIFIER] Ошибка обработки ответа LLM: {e}", exc_info=True)
            return None


def create_file_classifier(**kwargs) -> FileClassifier:
    """
    Фабрика для создания FileClassifier с настройками из env

    Usage:
        classifier = create_file_classifier()
        result = await classifier.classify_file(file_path="/path/to/file.csv")
    """
    return FileClassifier(**kwargs)
