"""
Value Tracker - отслеживает где встречаются значения (телефоны, email, имена и т.д.)
Позволяет ответить на вопрос: "Этот номер телефона встречается в каких документах?"
"""

import re
import json
from typing import List, Dict, Any, Optional
from datetime import datetime
import logging
import psycopg2
from psycopg2 import pool
from psycopg2.extras import RealDictCursor, Json
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


class ValueNormalizer:
    """Нормализация значений для точного сопоставления"""

    @staticmethod
    def normalize_phone(phone: str) -> Optional[str]:
        """
        Нормализует телефон к единому формату +7XXXXXXXXXX

        Examples:
            8-999-123-45-67 -> +79991234567
            +7 (999) 123-45-67 -> +79991234567
            89991234567 -> +79991234567
        """
        if not phone:
            return None

        # Убираем все кроме цифр и +
        digits = re.sub(r'[^\d+]', '', phone)

        # Убираем + в начале для обработки
        if digits.startswith('+'):
            digits = digits[1:]

        # Если начинается с 8, заменяем на 7
        if digits.startswith('8') and len(digits) == 11:
            digits = '7' + digits[1:]

        # Если начинается с 7 и 11 цифр - это российский номер
        if digits.startswith('7') and len(digits) == 11:
            return '+' + digits

        # Если 10 цифр, добавляем +7
        if len(digits) == 10:
            return '+7' + digits

        # Если не подходит ни под что - возвращаем как есть (международный номер)
        if len(digits) >= 10:
            return '+' + digits

        return None

    @staticmethod
    def normalize_email(email: str) -> Optional[str]:
        """Нормализует email (lowercase, trim, удаление пробелов)"""
        if not email:
            return None
        # Удаляем все пробелы (в том числе внутри) и приводим к lowercase
        normalized = email.strip().lower().replace(" ", "")
        # Базовая валидация: должен содержать @ и хотя бы одну точку после @
        if "@" not in normalized or "." not in normalized.split("@")[-1]:
            return None
        return normalized

    @staticmethod
    def normalize_name(name: str) -> Optional[str]:
        """Нормализует ФИО (trim, title case, убирает лишние пробелы)"""
        if not name:
            return None
        # Убираем лишние пробелы
        normalized = ' '.join(name.strip().split())
        # Title case для каждого слова
        return normalized.title()

    @staticmethod
    def normalize_inn(inn: str) -> Optional[str]:
        """Нормализует ИНН (только цифры)"""
        if not inn:
            return None
        digits = re.sub(r'\D', '', inn)
        # ИНН: 10 цифр для организаций, 12 для физлиц
        if len(digits) in [10, 12]:
            return digits
        return None

    @staticmethod
    def normalize_license_plate(plate: str) -> Optional[str]:
        """Нормализует гос.номер (uppercase, без пробелов)"""
        if not plate:
            return None
        # Убираем пробелы и приводим к верхнему регистру
        return re.sub(r'\s', '', plate.upper())

    @staticmethod
    def normalize_value(value: str, value_type: str) -> Optional[str]:
        """Универсальный нормализатор по типу значения"""
        if not value:
            return None

        normalizers = {
            'phone': ValueNormalizer.normalize_phone,
            'email': ValueNormalizer.normalize_email,
            'name': ValueNormalizer.normalize_name,
            'full_name': ValueNormalizer.normalize_name,
            'inn': ValueNormalizer.normalize_inn,
            'license_plate': ValueNormalizer.normalize_license_plate,
        }

        normalizer = normalizers.get(value_type)
        if normalizer:
            return normalizer(value)

        # По умолчанию - просто trim и lowercase
        return value.strip().lower()


class ValueTracker:
    """Отслеживание вхождений значений в документах"""

    def __init__(self, db_url: str):
        # Парсим DATABASE_URL для psycopg2
        parsed = urlparse(db_url)
        self.conn_params = {
            'host': parsed.hostname,
            'port': parsed.port or 5432,
            'database': parsed.path[1:],  # убираем первый слэш
            'user': parsed.username,
            'password': parsed.password
        }
        # Создаем connection pool
        self.pool = pool.ThreadedConnectionPool(
            minconn=1,
            maxconn=10,
            **self.conn_params
        )
        logger.info("[ValueTracker] Created connection pool")

    def _get_connection(self):
        """Получить подключение из пула"""
        return self.pool.getconn()

    def _put_connection(self, conn):
        """Вернуть подключение в пул"""
        self.pool.putconn(conn)

    def track_value(
        self,
        value_type: str,
        value_original: str,
        raw_file_id: str,
        row_number: Optional[int] = None,
        column_name: Optional[str] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        field_name: Optional[str] = None,
        context_data: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Отслеживает одно вхождение значения

        Args:
            value_type: Тип значения ('phone', 'email', 'name', etc.)
            value_original: Оригинальное значение из файла
            raw_file_id: UUID файла
            row_number: Номер строки в файле
            column_name: Название колонки
            entity_type: Тип сущности ('person', 'vehicle', etc.)
            entity_id: ID сущности (SHA1)
            field_name: Название поля в сущности
            context_data: Дополнительный контекст (другие поля из той же строки)

        Returns:
            True если успешно добавлено, False если уже существует или ошибка
        """
        try:
            # Нормализуем значение
            value_normalized = ValueNormalizer.normalize_value(value_original, value_type)
            if not value_normalized:
                logger.debug(f"Failed to normalize {value_type}: {value_original}")
                return False

            conn = self._get_connection()
            try:
                with conn.cursor() as cur:
                    cur.execute("""
                        INSERT INTO value_occurrences (
                            value_type, value_normalized, value_original,
                            raw_file_id, row_number, column_name,
                            entity_type, entity_id, field_name, context_data
                        ) VALUES (
                            %s, %s, %s,
                            %s, %s, %s,
                            %s, %s, %s, %s
                        )
                        ON CONFLICT (value_normalized, value_type, raw_file_id, row_number, column_name)
                        DO NOTHING
                        RETURNING id
                    """, (
                        value_type,
                        value_normalized,
                        value_original,
                        raw_file_id,
                        row_number,
                        column_name,
                        entity_type,
                        entity_id,
                        field_name,
                        Json(context_data if context_data else {})
                    ))

                    conn.commit()
                    return cur.rowcount > 0

            finally:
                self._put_connection(conn)

        except Exception as e:
            logger.error(f"Error tracking value {value_type}={value_original}: {e}")
            return False

    def track_record(
        self,
        record: Dict[str, Any],
        raw_file_id: str,
        row_number: Optional[int] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None
    ) -> int:
        """
        Отслеживает все важные значения из одной записи

        Args:
            record: Словарь с данными записи
            raw_file_id: UUID файла
            row_number: Номер строки
            entity_type: Тип сущности
            entity_id: ID сущности

        Returns:
            Количество успешно добавленных значений
        """
        tracked_count = 0

        # Поля для отслеживания по типам
        tracking_fields = {
            'phone': ['phone', 'mobile', 'telephone', 'contact_phone', 'owner_phone'],
            'email': ['email', 'e-mail', 'contact_email', 'owner_email'],
            'name': ['full_name', 'name', 'owner_name', 'director_name'],
            'inn': ['inn', 'ИНН'],
            'license_plate': ['license_plate', 'госномер', 'номер', 'plate'],
        }

        # Собираем контекст (все остальные поля)
        context_data = {k: str(v) for k, v in record.items() if v is not None}

        # Отслеживаем каждый тип значения
        for value_type, field_names in tracking_fields.items():
            for field_name in field_names:
                # Ищем поле в record (case-insensitive)
                value = None
                actual_field_name = None

                for key in record.keys():
                    if key.lower() == field_name.lower():
                        value = record[key]
                        actual_field_name = key
                        break

                if value and str(value).strip():
                    success = self.track_value(
                        value_type=value_type,
                        value_original=str(value),
                        raw_file_id=raw_file_id,
                        row_number=row_number,
                        column_name=actual_field_name,
                        entity_type=entity_type,
                        entity_id=entity_id,
                        field_name=field_name,
                        context_data=context_data
                    )
                    if success:
                        tracked_count += 1

        return tracked_count

    def find_value(self, value: str, value_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Находит все вхождения значения

        Args:
            value: Значение для поиска (будет нормализовано)
            value_type: Тип значения (опционально, если не указан - ищет по всем типам)

        Returns:
            Список словарей с информацией о вхождениях
        """
        conn = self._get_connection()
        try:
            # Пробуем нормализовать по разным типам
            search_values = []

            if value_type:
                normalized = ValueNormalizer.normalize_value(value, value_type)
                if normalized:
                    search_values.append((value_type, normalized))
            else:
                # Пробуем все типы нормализации
                for vtype in ['phone', 'email', 'name', 'inn', 'license_plate']:
                    normalized = ValueNormalizer.normalize_value(value, vtype)
                    if normalized:
                        search_values.append((vtype, normalized))

            if not search_values:
                return []

            results = []
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                for vtype, normalized in search_values:
                    cur.execute("""
                        SELECT
                            vo.value_type,
                            vo.value_normalized,
                            vo.value_original,
                            vo.raw_file_id,
                            rf.file_name,
                            vo.row_number,
                            vo.column_name,
                            vo.entity_type,
                            vo.entity_id,
                            vo.field_name,
                            vo.context_data,
                            vo.extracted_at
                        FROM value_occurrences vo
                        LEFT JOIN raw_files rf ON vo.raw_file_id = rf.id
                        WHERE vo.value_normalized = %s
                        AND vo.value_type = %s
                        ORDER BY vo.extracted_at DESC
                    """, (normalized, vtype))

                    for row in cur.fetchall():
                        results.append({
                            'value_type': row['value_type'],
                            'value_normalized': row['value_normalized'],
                            'value_original': row['value_original'],
                            'file_id': str(row['raw_file_id']),
                            'file_name': row['file_name'],
                            'row_number': row['row_number'],
                            'column_name': row['column_name'],
                            'entity_type': row['entity_type'],
                            'entity_id': row['entity_id'],
                            'field_name': row['field_name'],
                            'context': row['context_data'],
                            'extracted_at': row['extracted_at'].isoformat() if row['extracted_at'] else None
                        })

            return results

        finally:
            self._put_connection(conn)

    def get_value_statistics(self, min_occurrences: int = 2) -> List[Dict[str, Any]]:
        """
        Получает статистику по значениям, встречающимся в нескольких документах

        Args:
            min_occurrences: Минимальное количество файлов с этим значением

        Returns:
            Список "подозрительных" значений с статистикой
        """
        conn = self._get_connection()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                # REMOVED: auto-refresh on every call (too slow with large datasets)
                # Call refresh_value_statistics() manually when needed
                # cur.execute("SELECT refresh_value_statistics()")
                # conn.commit()

                cur.execute("""
                    SELECT
                        value_type,
                        value_normalized,
                        files_count,
                        entities_count,
                        total_occurrences,
                        entity_types,
                        first_seen,
                        last_seen
                    FROM value_statistics
                    WHERE files_count >= %s
                    ORDER BY files_count DESC, total_occurrences DESC
                """, (min_occurrences,))

                return [
                    {
                        'value_type': row['value_type'],
                        'value': row['value_normalized'],
                        'files_count': row['files_count'],
                        'entities_count': row['entities_count'],
                        'total_occurrences': row['total_occurrences'],
                        'entity_types': row['entity_types'],
                        'first_seen': row['first_seen'].isoformat() if row['first_seen'] else None,
                        'last_seen': row['last_seen'].isoformat() if row['last_seen'] else None,
                    }
                    for row in cur.fetchall()
                ]

        finally:
            self._put_connection(conn)

    def raw_file_exists(self, raw_file_id: str) -> bool:
        """
        Проверяет существование файла в таблице raw_files

        Args:
            raw_file_id: UUID файла

        Returns:
            True если файл существует, False иначе
        """
        conn = self._get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM raw_files WHERE id = %s", (raw_file_id,))
                return cur.fetchone() is not None
        finally:
            self._put_connection(conn)

    def delete_file_values(self, raw_file_id: str) -> int:
        """
        Удаляет все значения из указанного файла (при удалении файла)

        Args:
            raw_file_id: UUID файла

        Returns:
            Количество удалённых записей
        """
        conn = self._get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM value_occurrences WHERE raw_file_id = %s", (raw_file_id,))
                conn.commit()
                return cur.rowcount
        finally:
            self._put_connection(conn)

    def close(self):
        """Закрыть connection pool"""
        if self.pool:
            self.pool.closeall()
            logger.info("[ValueTracker] Closed connection pool")
