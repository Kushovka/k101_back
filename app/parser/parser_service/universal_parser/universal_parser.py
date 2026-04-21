from pathlib import Path

from .parsers.csv_parse.csv_parser import CSVParser
from .parsers.excel_parse.excel_parser import ExcelParser
from .parsers.txt_parse.txt_parser import TXTParser
from .parsers.json_parse.json_parser import JSONParser
from .parsers.pdf_parse.pdf_parser import PDFParser
from .parsers.sql_parse.sql_parser import SQLParser
from .parsers.xml_parse.xml_parser import XMLParser
from ..exceptions import (
    ParserError,
    UnsupportedFileTypeError,
    InvalidFileFormatError,
    EmptyFileError,
    CorruptedFileError,
)

# Ordered list: (magic_prefix, detected_type_name)
# Longer / more specific prefixes must come before shorter ones.
_MAGIC_SIGNATURES = [
    (b'SQLite format 3\x00', 'sqlite'),
    (b'\x89PNG\r\n\x1a\n', 'png'),
    (b'GIF87a', 'gif'),
    (b'GIF89a', 'gif'),
    (b'Rar!\x1a\x07', 'rar'),
    (b"7z\xbc\xaf'", '7z'),
    (b'\x00\x00\x01\x00', 'ico'),
    (b'%PDF', 'pdf'),
    (b'\xd0\xcf\x11\xe0', 'ole2'),   # OLE2 compound: legacy .xls, .doc, .ppt
    (b'\x50\x4b\x03\x04', 'zip'),    # ZIP-based: .xlsx, .xlsb, .ods, .docx …
    (b'\x50\x4b\x05\x06', 'zip'),    # Empty ZIP
    (b'\xff\xd8\xff', 'jpeg'),
    (b'\x1f\x8b', 'gz'),
    (b'BZh', 'bz2'),
    (b'\x4d\x5a', 'exe'),            # Windows PE executable / DLL
    (b'\x7fELF', 'elf'),             # Linux ELF binary
    (b'RIFF', 'riff'),               # WAV / AVI
    (b'ID3', 'mp3'),
    (b'BM', 'bmp'),
]

# File types that are NEVER acceptable as parseable data files
_ALWAYS_INVALID_TYPES = frozenset({
    'png', 'jpeg', 'gif', 'bmp', 'ico',
    'gz', 'bz2', 'rar', '7z',
    'exe', 'elf',
    'riff', 'mp3',
    'sqlite',
})

# Extensions that are ZIP-based Office formats (so zip magic is expected)
_ZIP_BASED_EXTENSIONS = frozenset({'.xlsx', '.xlsb', '.ods', '.docx', '.pptx'})

# Extensions that are OLE2-based Office formats
_OLE2_BASED_EXTENSIONS = frozenset({'.xls', '.doc', '.ppt'})

# Text-based extensions that must NOT contain binary content
_TEXT_EXTENSIONS = frozenset({'.csv', '.txt', '.sql', '.json'})


class UniversalParser:

    def __init__(self):
        self.parsers = {
            ".csv": CSVParser(),
            ".xls": ExcelParser(),
            ".xlsx": ExcelParser(),
            ".json": JSONParser(),
            ".txt": TXTParser(),
            ".pdf": PDFParser(),
            ".sql": SQLParser(),
            ".xml": XMLParser(),
            ".xlm": XMLParser(),
        }

    def get_parser(self, file_path: Path):
        if file_path is None:
            raise ValueError("file_path cannot be None")
        ext = file_path.suffix.lower()
        return self.parsers.get(ext)

    # ------------------------------------------------------------------
    # File validation helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _detect_magic_type(header: bytes) -> str:
        """Return a short type label based on the file's magic bytes."""
        for prefix, type_name in _MAGIC_SIGNATURES:
            if header.startswith(prefix):
                return type_name
        return 'unknown'

    @staticmethod
    def _is_binary_text(header: bytes) -> bool:
        """
        Heuristic: returns True if the byte sequence looks like binary data
        rather than human-readable text.

        Criteria:
        - Contains null bytes (strongest indicator)
        - OR more than 30% of bytes are non-printable control characters
          (below 0x09 or in the range 0x0E–0x1F, excluding ESC)
        """
        if b'\x00' in header:
            return True
        non_printable = sum(
            1 for b in header
            if b < 0x09 or (0x0E <= b <= 0x1F and b != 0x1B)
        )
        return len(header) > 0 and (non_printable / len(header)) > 0.30

    def _validate_file(self, file_path: Path) -> None:
        """
        Pre-parse validation. Raises a ParserError subclass on any problem.

        Checks (in order):
        1. File exists
        2. File is not empty
        3. Extension is supported
        4. Magic bytes match the declared extension
        5. Text-based files do not contain binary data
        """
        # 1. Existence
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        # 2. Non-empty
        try:
            file_size = file_path.stat().st_size
        except OSError as e:
            raise CorruptedFileError(f"Cannot stat file '{file_path.name}': {e}") from e

        if file_size == 0:
            raise EmptyFileError(f"File '{file_path.name}' is empty (0 bytes).")

        # 3. Supported extension
        ext = file_path.suffix.lower()
        if ext not in self.parsers:
            supported = ", ".join(sorted(self.parsers.keys()))
            raise UnsupportedFileTypeError(
                f"Unsupported file extension '{ext}'. "
                f"Supported formats: {supported}."
            )

        # 4. Read magic bytes (up to 512 bytes is sufficient for all checks)
        try:
            with open(file_path, 'rb') as fh:
                header = fh.read(512)
        except (IOError, OSError, PermissionError) as e:
            raise CorruptedFileError(
                f"Cannot read file '{file_path.name}' (possibly corrupted or locked): {e}"
            ) from e

        if len(header) < 4 and file_size > 0:
            raise EmptyFileError(
                f"File '{file_path.name}' has only {file_size} bytes — "
                "too small to contain any parseable data."
            )

        detected = self._detect_magic_type(header)

        # 5a. Binary formats that are never valid for any parseable extension
        if detected in _ALWAYS_INVALID_TYPES:
            raise InvalidFileFormatError(
                f"File '{file_path.name}' appears to be a {detected.upper()} file "
                f"but has extension '{ext}'. This file cannot be parsed."
            )

        # 5b. PDF is only valid for .pdf
        if detected == 'pdf' and ext != '.pdf':
            raise InvalidFileFormatError(
                f"File '{file_path.name}' is a PDF document "
                f"but has extension '{ext}'. Expected '.pdf'."
            )

        # 5c. OLE2 (legacy Office) is valid only for .xls/.doc/.ppt
        if detected == 'ole2' and ext not in _OLE2_BASED_EXTENSIONS:
            raise InvalidFileFormatError(
                f"File '{file_path.name}' is a legacy OLE2/Office document "
                f"but has extension '{ext}'. "
                f"Expected one of: {', '.join(sorted(_OLE2_BASED_EXTENSIONS))}."
            )

        # 5d. ZIP magic is valid for xlsx/xlsb/ods, but NOT for csv/txt/sql/pdf
        if detected == 'zip' and ext not in _ZIP_BASED_EXTENSIONS:
            raise InvalidFileFormatError(
                f"File '{file_path.name}' is a ZIP/Office archive "
                f"but has extension '{ext}'. "
                f"Expected one of: {', '.join(sorted(_ZIP_BASED_EXTENSIONS))}."
            )

        # 5e. Text-based extensions must not contain binary content
        if ext in _TEXT_EXTENSIONS and self._is_binary_text(header):
            raise InvalidFileFormatError(
                f"File '{file_path.name}' contains binary data "
                f"but has extension '{ext}'. "
                "This does not appear to be a valid text file."
            )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    async def parse_file(self, file_path: Path):
        # Validate before handing off to the individual parser.
        # Raises UnsupportedFileTypeError / InvalidFileFormatError /
        # EmptyFileError / CorruptedFileError on problems.
        self._validate_file(file_path)

        ext = file_path.suffix.lower()
        individual_parser = self.parsers[ext]  # guaranteed by _validate_file

        try:
            async for record in individual_parser.parse_file(file_path):
                yield record
        except ParserError:
            # Already a typed parser error — let it propagate unchanged.
            raise
        except (IOError, OSError, PermissionError) as e:
            raise CorruptedFileError(
                f"I/O error while reading '{file_path.name}': {e}"
            ) from e
        except Exception as e:
            # Try to identify known corruption symptoms from third-party libs
            # (pandas, openpyxl, xlrd, etc.).
            err_lower = str(e).lower()
            corruption_keywords = (
                'corrupt', 'invalid', 'not a valid', 'truncated',
                'bad magic', 'unexpected end', 'cannot read', 'zip file',
                'no such sheet', 'workbook',
            )
            if any(kw in err_lower for kw in corruption_keywords):
                raise CorruptedFileError(
                    f"File '{file_path.name}' appears to be corrupted: {e}"
                ) from e
            raise
