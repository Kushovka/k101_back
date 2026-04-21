import json
from pathlib import Path
from typing import AsyncGenerator, Dict, Any

class JSONParser:
    async def parse_file(self, file_path: Path) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Поддержка JSON с массивом объектов:
        [{...}, {...}, ...]
        Или один объект на строку (JSONL)
        """
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            try:
                data = json.load(f)
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict):
                            yield item
                elif isinstance(data, dict):
                    yield data
            except json.JSONDecodeError:
                f.seek(0)
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            yield obj
                    except json.JSONDecodeError:
                        continue