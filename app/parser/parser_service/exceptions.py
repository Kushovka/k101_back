"""
Parser-specific exception hierarchy.

All parser errors inherit from ParserError and carry an error_code
that is stored in the database for diagnostics.
"""


class ParserError(Exception):
    """Base class for all parser errors."""
    error_code = "PARSER_ERROR"

    def __init__(self, message: str):
        super().__init__(message)


class UnsupportedFileTypeError(ParserError):
    """File extension is not supported by any available parser."""
    error_code = "UNSUPPORTED_FILE_TYPE"


class InvalidFileFormatError(ParserError):
    """
    File content does not match its declared extension.
    Examples:
      - A file named .csv that contains binary / ZIP / PDF data
      - A file named .xlsx that contains a raw OLE2 blob with wrong magic
    """
    error_code = "INVALID_FILE_FORMAT"


class EmptyFileError(ParserError):
    """File is empty (0 bytes) or too small to contain any meaningful data."""
    error_code = "EMPTY_FILE"


class CorruptedFileError(ParserError):
    """
    File could not be read or is structurally corrupted.
    Examples:
      - Truncated archive header
      - Pandas/openpyxl raises during read
      - IOError / OSError on open
    """
    error_code = "CORRUPTED_FILE"


class NoValidDataError(ParserError):
    """
    File was opened and iterated successfully but produced zero valid records.
    Examples:
      - CSV with only a header row and no data rows
      - All rows failed validation
      - Completely blank spreadsheet
    """
    error_code = "NO_VALID_DATA"


class FileSizeLimitError(ParserError):
    """File exceeds the maximum allowed size configured for this service."""
    error_code = "FILE_SIZE_LIMIT"
