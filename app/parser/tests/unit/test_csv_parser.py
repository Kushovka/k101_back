"""
Unit tests for CSV parser — фокус на pipe-delimited файлах без заголовков.

Регрессионный тест: баг «не парсится» для формата Имя||email|phone
Корневая причина: ColumnDetector.map_columns возвращал целочисленные ключи
{0: 'full_name', 2: 'email', 3: 'phone'}, а _process_dataframe ищет по str(column).
Это приводило к тому, что все колонки падали в 'additional' и имена терялись.
"""
import asyncio
import sys
import os
import pytest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from parser_service.universal_parser.parsers.csv_parse.csv_parser import CSVParser
from parser_service.universal_parser.parsers.csv_parse.column_detector import ColumnDetector
from parser_service.universal_parser.parsers.header_detection import detect_has_header
import pandas as pd


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PIPE_CSV_CONTENT = """\
Николай||nikolaytolstikhin@gmail.com|79138804207
Андрей||andrej.bogdanov1967@gmail.ru|79235417840
Анастасия||redaqac1992@mail.ru|79689581243
артем||langepas1963@mail.ru|79825589314
Сальников Владимир||vs5457721@gmail.com|79225457721
Минаев ла||doktor17@rambler.ru|79689430494
косенкова татьяна||tanuhka-74@mail.ru|79225430077
Александр||igorsmilentejs@bk.ru|79689357848
шахин нихат||sahinihat@gmail.com|79689330472
яковлев александр||yakovlevs81@mail.ru|79225351984
ЯКОВЛЕВА ОЛЕСЯ||viktorias8@rambitr.ru|79225351984
"""


def parse_all(tmp_path: Path, content: str, encoding: str = "utf-8") -> list:
    """Запускает CSVParser и собирает все записи."""
    csv_file = tmp_path / "test.csv"
    csv_file.write_text(content, encoding=encoding)
    parser = CSVParser(use_ml_detection=False)

    async def _collect():
        records = []
        async for rec in parser.parse_file(csv_file):
            records.append(rec)
        return records

    return asyncio.run(_collect())


# ---------------------------------------------------------------------------
# 1. Регрессия: формат Имя||email|phone — файл без заголовков
# ---------------------------------------------------------------------------

class TestPipeDelimitedNoHeader:
    """Тесты pipe-разделённого файла без заголовков."""

    def test_records_count(self, tmp_path):
        records = parse_all(tmp_path, PIPE_CSV_CONTENT)
        assert len(records) == 11, f"Ожидали 11 записей, получили {len(records)}"

    def test_emails_extracted(self, tmp_path):
        records = parse_all(tmp_path, PIPE_CSV_CONTENT)
        emails = [r["email"] for r in records]
        assert all(e is not None for e in emails), f"Некоторые email не извлечены: {emails}"
        assert "nikolaytolstikhin@gmail.com" in emails
        assert "viktorias8@rambitr.ru" in emails
        # Почта с дефисом в локальной части
        assert "tanuhka-74@mail.ru" in emails

    def test_phones_extracted(self, tmp_path):
        records = parse_all(tmp_path, PIPE_CSV_CONTENT)
        phones = [r["phone"] for r in records]
        assert all(p is not None for p in phones), f"Некоторые phone не извлечены: {phones}"
        assert "+79138804207" in phones
        assert "+79225351984" in phones

    def test_names_extracted(self, tmp_path):
        """Регрессия: имена терялись из-за целочисленных ключей маппинга."""
        records = parse_all(tmp_path, PIPE_CSV_CONTENT)
        # Хотя бы одно поле имени должно быть заполнено
        names_found = sum(
            1 for r in records
            if r.get("first_name") or r.get("last_name")
        )
        assert names_found > 0, (
            "Ни одно имя не извлечено — возможно регрессия целочисленных ключей маппинга"
        )

    def test_two_word_names_parsed(self, tmp_path):
        records = parse_all(tmp_path, PIPE_CSV_CONTENT)
        # Ищем запись с ЯКОВЛЕВА ОЛЕСЯ
        yakovleva = next(
            (r for r in records if "ЯКОВЛЕВА" in str(r.get("last_name", "")).upper()
             or "ОЛЕСЯ" in str(r.get("first_name", "")).upper()),
            None,
        )
        assert yakovleva is not None, "Запись ЯКОВЛЕВА ОЛЕСЯ не найдена / имя не распознано"

    def test_singleword_name_records_still_valid(self, tmp_path):
        """Записи с однословными именами всё равно должны содержать email и phone."""
        records = parse_all(tmp_path, PIPE_CSV_CONTENT)
        # Записи с "Николай" / "Андрей" — однословные имена
        single_word_records = [
            r for r in records
            if r.get("first_name") in ("Николай", "Андрей", "Анастасия", "Александр")
            or r.get("last_name") in ("Николай", "Андрей", "Анастасия", "Александр")
        ]
        # Однословные имена могут оказаться в first_name или last_name;
        # главное — что у каждой записи есть email и phone
        for rec in records:
            assert rec.get("email") is not None, f"Нет email у записи: {rec}"
            assert rec.get("phone") is not None, f"Нет phone у записи: {rec}"


# ---------------------------------------------------------------------------
# 2. ColumnDetector.map_columns — типы колонок определяются корректно
# ---------------------------------------------------------------------------

class TestColumnDetectorMapping:
    """
    map_columns сохраняет нативные типы ключей (int для headerless df).
    Нормализация ключей в строки происходит в _process_chunks перед _process_dataframe.
    """

    def test_detects_email_column(self):
        df = pd.DataFrame({
            0: ["Николай", "Андрей", "ЯКОВЛЕВА ОЛЕСЯ", "Сальников Владимир",
                "косенкова татьяна", "шахин нихат"],
            1: [None, None, None, None, None, None],
            2: ["nikolaytolstikhin@gmail.com", "andrej@mail.ru",
                "viktorias8@rambitr.ru", "vs5457721@gmail.com",
                "tanuhka-74@mail.ru", "sahinihat@gmail.com"],
            3: ["79138804207", "79235417840", "79225351984",
                "79225457721", "79225430077", "79689330472"],
        })
        detector = ColumnDetector()
        mapping = detector.map_columns(df)
        # Ключи могут быть int или str в зависимости от типа df.columns
        email_col = mapping.get(2) or mapping.get("2")
        phone_col = mapping.get(3) or mapping.get("3")
        assert email_col == "email", f"Колонка 2 должна быть email, получили: {email_col}"
        assert phone_col == "phone", f"Колонка 3 должна быть phone, получили: {phone_col}"

    def test_detects_fullname_when_majority_multiword(self):
        df = pd.DataFrame({
            0: ["Сальников Владимир", "косенкова татьяна", "шахин нихат",
                "яковлев александр", "ЯКОВЛЕВА ОЛЕСЯ", "Николай"],
        })
        detector = ColumnDetector()
        mapping = detector.map_columns(df)
        name_col = mapping.get(0) or mapping.get("0")
        assert name_col == "full_name", f"Колонка 0 должна быть full_name, получили: {name_col}"


# ---------------------------------------------------------------------------
# 3. detect_has_header — файл без заголовков правильно распознаётся
# ---------------------------------------------------------------------------

class TestDetectHasHeader:
    def test_pipe_no_header_file_detected_correctly(self):
        """Когда первая строка — данные с email, has_header должен быть False."""
        df = pd.read_csv(
            __import__("io").StringIO(PIPE_CSV_CONTENT),
            sep="|",
            header=0,
            nrows=100,
            on_bad_lines="warn",
        )
        result = detect_has_header(df)
        assert result is False, (
            f"Ожидали has_header=False для файла без заголовков, получили {result}"
        )

    def test_with_header_file_detected_correctly(self):
        content = "first_name|email|phone\nИван|ivan@example.com|79001234567\nМария|maria@test.com|79009876543\n"
        df = pd.read_csv(
            __import__("io").StringIO(content),
            sep="|",
            header=0,
            nrows=100,
            on_bad_lines="warn",
        )
        result = detect_has_header(df)
        assert result is True, f"Ожидали has_header=True для файла с заголовками, получили {result}"


# ---------------------------------------------------------------------------
# 4. Граничные случаи
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_only_single_word_names(self, tmp_path):
        """Файл где все имена однословные — email и phone всё равно извлекаются."""
        content = (
            "Николай||nikolaytolstikhin@gmail.com|79138804207\n"
            "Андрей||andrej@mail.ru|79235417840\n"
            "Анастасия||anastasia@bk.ru|79689581243\n"
        )
        records = parse_all(tmp_path, content)
        assert len(records) == 3
        for rec in records:
            assert rec.get("email") is not None
            assert rec.get("phone") is not None

    def test_comma_delimiter_with_headers(self, tmp_path):
        """Обычный CSV с заголовками продолжает работать корректно."""
        content = "first_name,last_name,email,phone\nИван,Иванов,ivan@example.com,79001234567\n"
        records = parse_all(tmp_path, content)
        assert len(records) == 1
        assert records[0]["first_name"] == "Иван"
        assert records[0]["last_name"] == "Иванов"
        assert records[0]["email"] == "ivan@example.com"

    def test_email_with_dash_in_local_part(self, tmp_path):
        """Email с дефисом в локальной части валидируется корректно."""
        content = (
            "косенкова татьяна||tanuhka-74@mail.ru|79225430077\n"
            "test user||test-user@example.com|79001234567\n"
        )
        records = parse_all(tmp_path, content)
        emails = [r.get("email") for r in records]
        assert "tanuhka-74@mail.ru" in emails
        assert "test-user@example.com" in emails

    def test_duplicate_phones_both_records_parsed(self, tmp_path):
        """Две записи с одинаковым телефоном — обе должны быть распознаны."""
        content = (
            "яковлев александр||yakovlevs81@mail.ru|79225351984\n"
            "ЯКОВЛЕВА ОЛЕСЯ||viktorias8@rambitr.ru|79225351984\n"
        )
        records = parse_all(tmp_path, content)
        assert len(records) == 2
