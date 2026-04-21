import re
from typing import Dict, Any

class DataNormalizer:
    EMAIL_REGEX = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
    PHONE_REGEX = re.compile(r"\+?\d[\d\s\-\(\)\u2010-\u2015\u2212]{7,}\d")
    NAME_REGEX = re.compile(r"\b[A-ZА-ЯЁ][a-zа-яё]+(?: [A-ZА-ЯЁ][a-zа-яё]+)?")

    def normalize(self, record: Dict[str, Any]) -> Dict[str, Any]:
        text = " ".join(str(v) for v in record.values() if isinstance(v, str))

        record["emails"] = list(set(self.EMAIL_REGEX.findall(text)))
        record["phones"] = list(set(self.PHONE_REGEX.findall(text)))
        record["names"] = list(set(self.NAME_REGEX.findall(text)))

        return record