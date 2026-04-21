"""
Unit tests for file preview encoding and CSV delimiter detection.
Covers the fixes in s3_storage.py (encoding) and file_service.py (CSV delimiter).
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from io import BytesIO

from services.s3_storage import S3Storage
from services.file_service import FileService


# ============================================================================
# CSV Delimiter Detection Tests (_parse_preview_lines)
# ============================================================================

@pytest.mark.unit
@pytest.mark.asyncio
class TestParsePreviewLines:
    """Test _parse_preview_lines with different delimiters and encodings."""

    def _make_service(self):
        db = AsyncMock()
        return FileService(db)

    async def test_semicolon_csv_parsed_correctly(self):
        """Semicolon-delimited CSV (common in Russian files) must be split into columns."""
        service = self._make_service()
        lines = [
            'Number;"Serial";"FullName";"Phone_Number"',
            '759650;"9709";"Зайцев Илья";"79196755692"',
            '196919;"0708";"Чуденцова Маргарита";"79187510393"',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 2
        # Fields must be split — not one big string
        assert 'Number' in records[0] or 'Number;"Serial";"FullName";"Phone_Number"' not in records[0]
        assert records[0].get('Number') == '759650' or records[0].get('Number;"Serial";"FullName";"Phone_Number"') is None

    async def test_semicolon_csv_columns_correctly_named(self):
        """Column names come from the header row when delimiter is ';'."""
        service = self._make_service()
        lines = [
            'Number;FullName;Phone',
            '1;Иванов Иван;79001234567',
            '2;Петров Пётр;79007654321',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 2
        assert records[0]['Number'] == '1'
        assert records[0]['FullName'] == 'Иванов Иван'
        assert records[0]['Phone'] == '79001234567'

    async def test_comma_csv_still_works(self):
        """Comma-delimited CSV must continue to work after the fix."""
        service = self._make_service()
        lines = [
            'id,name,email',
            '1,Alice,alice@example.com',
            '2,Bob,bob@example.com',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 2
        assert records[0]['id'] == '1'
        assert records[0]['name'] == 'Alice'
        assert records[0]['email'] == 'alice@example.com'

    async def test_tab_delimited_csv(self):
        """Tab-delimited file should be detected and split correctly."""
        service = self._make_service()
        lines = [
            'id\tname\tphone',
            '1\tИванов\t79001234567',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 1
        assert records[0]['id'] == '1'
        assert records[0]['name'] == 'Иванов'

    async def test_limit_respected(self):
        """Parser must not return more rows than limit."""
        service = self._make_service()
        header = 'a;b;c'
        rows = [f'{i};val;x' for i in range(20)]
        records = await service._parse_preview_lines([header] + rows, 'csv', 5)

        assert len(records) == 5

    async def test_empty_lines_skipped(self):
        """Empty lines in the middle of CSV must be skipped."""
        service = self._make_service()
        lines = [
            'id;name',
            '1;Alice',
            '',
            '2;Bob',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 2

    async def test_quoted_fields_with_semicolon(self):
        """Quoted fields containing the delimiter itself must be kept intact."""
        service = self._make_service()
        lines = [
            'id;address',
            '1;"Москва; ул. Ленина 1"',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 1
        assert 'Москва' in records[0]['address']

    # ------------------------------------------------------------------
    # Pipe-delimited file without headers (Name||email|phone format)
    # ------------------------------------------------------------------

    async def test_pipe_no_header_all_rows_returned(self):
        """Все строки должны попасть в preview, первая не теряется как заголовок."""
        service = self._make_service()
        lines = [
            'Николай||nikolaytolstikhin@gmail.com|79138804207',
            'Андрей||andrej.bogdanov1967@gmail.ru|79235417840',
            'ЯКОВЛЕВА ОЛЕСЯ||viktorias8@rambitr.ru|79225351984',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 3, f"Ожидали 3 записи, получили {len(records)}"

    async def test_pipe_no_header_generated_column_names(self):
        """Для файла без заголовков колонки называются col_1, col_2, ..."""
        service = self._make_service()
        lines = [
            'Николай||nikolaytolstikhin@gmail.com|79138804207',
            'Андрей||andrej.bogdanov1967@gmail.ru|79235417840',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert 'col_1' in records[0], f"Ожидали col_1, ключи: {list(records[0].keys())}"
        assert 'col_3' in records[0]
        assert 'col_4' in records[0]
        assert records[0]['col_1'] == 'Николай'
        assert records[0]['col_3'] == 'nikolaytolstikhin@gmail.com'
        assert records[0]['col_4'] == '79138804207'

    async def test_pipe_no_header_second_row_data(self):
        """Данные второй строки не смешиваются с именами колонок первой."""
        service = self._make_service()
        lines = [
            'яковлев александр||yakovlevs81@mail.ru|79225351984',
            'ЯКОВЛЕВА ОЛЕСЯ||viktorias8@rambitr.ru|79225351984',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 2
        names = [r['col_1'] for r in records]
        assert 'яковлев александр' in names
        assert 'ЯКОВЛЕВА ОЛЕСЯ' in names

    async def test_pipe_with_header_backward_compatible(self):
        """Pipe-файл С заголовками продолжает работать корректно."""
        service = self._make_service()
        lines = [
            'first_name|email|phone',
            'Иван|ivan@example.com|79001234567',
            'Мария|maria@test.com|79009876543',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 2
        assert records[0]['first_name'] == 'Иван'
        assert records[0]['email'] == 'ivan@example.com'
        assert records[0]['phone'] == '79001234567'

    async def test_phone_in_first_row_triggers_no_header(self):
        """Длинный номер телефона в первой строке → нет заголовка."""
        service = self._make_service()
        lines = [
            'Иванов|79001234567',
            'Петров|79009876543',
        ]
        records = await service._parse_preview_lines(lines, 'csv', 10)

        assert len(records) == 2
        assert records[0]['col_2'] == '79001234567'


# ============================================================================
# Encoding Detection Tests (download_file_lines)
# ============================================================================

@pytest.mark.unit
@pytest.mark.asyncio
class TestDownloadFileLinesEncoding:
    """Test that download_file_lines decodes various encodings correctly."""

    def _make_storage(self):
        return S3Storage(
            endpoint_url='http://minio:9000',
            access_key='test',
            secret_key='test',
            bucket='raw-files'
        )

    def _mock_s3_response(self, content_bytes: bytes):
        """Build a mock S3 get_object response returning the given bytes."""
        body_mock = AsyncMock()
        body_mock.read = AsyncMock(return_value=content_bytes)
        response = {'Body': body_mock}

        client_mock = AsyncMock()
        client_mock.get_object = AsyncMock(return_value=response)

        ctx_mock = AsyncMock()
        ctx_mock.__aenter__ = AsyncMock(return_value=client_mock)
        ctx_mock.__aexit__ = AsyncMock(return_value=False)
        return ctx_mock

    async def test_utf8_cyrillic_decoded_correctly(self):
        """UTF-8 Cyrillic text must not produce box-drawing garbage."""
        storage = self._make_storage()
        russian_text = 'Амирханов Руслан Анварович;Мусаева Марина'
        content_bytes = russian_text.encode('utf-8')

        ctx = self._mock_s3_response(content_bytes)
        with patch.object(storage.session, 'client', return_value=ctx):
            lines = await storage.download_file_lines('test/file.csv')

        assert lines[0] == russian_text
        # Must not contain box-drawing characters (CP437 misread indicator)
        assert '╨' not in lines[0]
        assert '╤' not in lines[0]

    async def test_utf8_bom_decoded_correctly(self):
        """UTF-8 with BOM (common in Excel exports) must be decoded without BOM prefix."""
        storage = self._make_storage()
        text = 'ФИО;Телефон'
        content_bytes = b'\xef\xbb\xbf' + text.encode('utf-8')  # UTF-8 BOM

        ctx = self._mock_s3_response(content_bytes)
        with patch.object(storage.session, 'client', return_value=ctx):
            lines = await storage.download_file_lines('test/file.csv')

        # BOM should be stripped by utf-8-sig
        assert 'ФИО' in lines[0]
        assert '\ufeff' not in lines[0]

    async def test_windows1251_decoded_correctly(self):
        """Windows-1251 encoded file (common legacy Russian encoding) must decode properly."""
        storage = self._make_storage()
        russian_text = 'Иванов Иван Иванович'
        content_bytes = russian_text.encode('windows-1251')

        ctx = self._mock_s3_response(content_bytes)
        with patch.object(storage.session, 'client', return_value=ctx):
            lines = await storage.download_file_lines('test/file.csv')

        assert lines[0] == russian_text

    async def test_pure_ascii_decoded_correctly(self):
        """Pure ASCII content must always decode without issues."""
        storage = self._make_storage()
        text = 'id,name,phone\n1,Alice,+1234567890'
        content_bytes = text.encode('ascii')

        ctx = self._mock_s3_response(content_bytes)
        with patch.object(storage.session, 'client', return_value=ctx):
            lines = await storage.download_file_lines('test/file.csv')

        assert lines[0] == 'id,name,phone'
        assert lines[1] == '1,Alice,+1234567890'

    async def test_utf8_preferred_over_chardet_misdetection(self):
        """
        UTF-8 must be tried before chardet to prevent misidentification.
        chardet sometimes classifies Cyrillic UTF-8 bytes as CP437/CP866.
        This test simulates that scenario by checking that valid UTF-8 is
        always read correctly regardless of chardet's guess.
        """
        storage = self._make_storage()
        # Multi-word Russian text — chardet has been observed to misidentify this
        russian_text = 'Зайцев Илья Николаевич;79196755692;null'
        content_bytes = russian_text.encode('utf-8')

        # Force chardet to return a wrong encoding by patching it
        with patch('services.s3_storage.detect_encoding', return_value={'encoding': 'CP437', 'confidence': 0.99}):
            ctx = self._mock_s3_response(content_bytes)
            with patch.object(storage.session, 'client', return_value=ctx):
                lines = await storage.download_file_lines('test/file.csv')

        # Despite chardet's wrong answer, UTF-8 must be used first
        assert lines[0] == russian_text
        assert '╨' not in lines[0]

    async def test_line_count_limited(self):
        """download_file_lines must return at most max_lines lines."""
        storage = self._make_storage()
        lines_text = '\n'.join(f'line {i}' for i in range(100))
        content_bytes = lines_text.encode('utf-8')

        ctx = self._mock_s3_response(content_bytes)
        with patch.object(storage.session, 'client', return_value=ctx):
            lines = await storage.download_file_lines('test/file.csv', max_lines=5)

        assert len(lines) == 5
        assert lines[0] == 'line 0'
        assert lines[4] == 'line 4'
