from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    csv_parser_url: str
    exl_parser_url: str
    request_timeout: int = 30  # таймаут в секундах
    max_file_size_mb: int = 10  # ограничение размера файла

    class Config:
        env_file = ".env"  

settings = Settings() # type: ignore