from abc import ABC, abstractmethod
from pathlib import Path
from typing import AsyncGenerator, Dict, Any, List, Optional
import logging
import re

logger = logging.getLogger(__name__)


class BaseParser(ABC):
    @abstractmethod
    def can_parse(self, filename: str) -> bool:
        """Check if parser can handle this file type"""
        pass

    @abstractmethod
    def parse_file(self, file_path: Path) -> AsyncGenerator[Dict[str, Any], None]:
        """Parse file and yield person records asynchronously"""
        ...

    @staticmethod
    def detect_preamble_rows(
        file_path: Path,
        encoding: str,
        delimiter: str = None,
        max_scan: int = 50,
    ) -> int:
        """
        Определяет количество строк-пролога перед реальными данными в файле.

        Некоторые файлы (особенно дампы утечек) начинаются с произвольного текста
        (реклама, ссылки, метаданные) перед настоящим заголовком CSV/TXT.
        Находит первую строку с максимальным числом разделителей — начало данных.

        Args:
            file_path: Путь к файлу
            encoding: Кодировка файла
            delimiter: Разделитель (None — подбирается автоматически из ',;|\\t')
            max_scan: Максимум строк для анализа

        Returns:
            Количество строк для пропуска (skiprows в pd.read_csv)
        """
        try:
            with open(file_path, 'r', encoding=encoding, errors='replace') as f:
                lines: List[str] = []
                for _ in range(max_scan):
                    line = f.readline()
                    if not line:
                        break
                    lines.append(line.rstrip('\n\r'))
            return BaseParser._preamble_from_lines(lines, delimiter)
        except Exception as e:
            logger.warning(f"[PREAMBLE] Detection failed for {file_path}: {e}")
            return 0

    @staticmethod
    def _preamble_from_lines(lines: List[str], delimiter: str = None) -> int:
        """
        Вычисляет смещение пролога из уже прочитанного списка строк.
        Используется когда строки уже в памяти (например, в TXT парсере).
        """
        if len(lines) < 2:
            return 0

        if delimiter is None:
            for delim in ['\t', ';', ',', '|']:
                if max((line.count(delim) for line in lines), default=0) > 0:
                    delimiter = delim
                    break

        if not delimiter:
            return 0

        counts = [line.count(delimiter) for line in lines]
        max_count = max(counts)

        if max_count == 0:
            return 0

        # Строка считается «мусорной» если не содержит реального контента:
        # только разделители, пробелы и знаки препинания — без букв/цифр/@/+
        _content_re = re.compile(r'[a-zA-Zа-яёА-ЯЁ0-9@+]')

        def _has_content(line: str) -> bool:
            return bool(_content_re.search(line))

        # Первая строка с числом разделителей >= 50% от максимума И реальным контентом — начало данных
        threshold = max(1, max_count * 0.5)
        for i, count in enumerate(counts):
            if count >= threshold and _has_content(lines[i]):
                if i > 0:
                    logger.info(
                        f"[PREAMBLE] Detected {i} preamble row(s), data starts at line {i + 1}"
                    )
                return i

        return 0
