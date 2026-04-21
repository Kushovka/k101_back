import os 

from dotenv import load_dotenv

load_dotenv() 

class Config:
    DB_URL : str | None= os.getenv("DB_URL")
    BOT_TOKEN : str | None = os.getenv("BOT_TOKEN")
    BOT_USERNAME : str = os.getenv("TELEGRAM_BOT_USERNAME", "your_bot")  # Username бота без @
    ADMINS_ENV : str | None = os.getenv("ADMINS")
    GATEWAY_URL : str = os.getenv("GATEWAY_URL", "http://gateway:18000")

    # Web API integration (for Telegram auth & linking)
    WEB_API_URL : str = os.getenv("WEB_API_URL", "http://web_api:8000")
    INTERNAL_API_KEY : str = os.getenv("INTERNAL_API_KEY", "change-this-in-production-to-secure-random-key")

    # Реферальная система
    REFERRAL_BONUS_INVITER : int = int(os.getenv("REFERRAL_BONUS_INVITER", "2"))  # Бонус пригласившему
    REFERRAL_BONUS_INVITEE : int = int(os.getenv("REFERRAL_BONUS_INVITEE", "3"))  # Бонус приглашенному (доп. к 5)

    # Прокси для подключения к Telegram API (опционально)
    # Форматы: socks5://user:pass@host:port  |  http://host:port
    PROXY_URL : str | None = os.getenv("PROXY_URL")


config = Config()