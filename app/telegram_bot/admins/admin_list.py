from typing import List

from config import config

ADMINS: List[int] = []
if config.ADMINS_ENV:
    ADMINS = [int(x) for x in config.ADMINS_ENV.split(",") if x.strip().isdigit()]
