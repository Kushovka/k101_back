from typing import Callable, Dict, Any, Awaitable
from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, TelegramObject
from db.database_manager import DatabaseManager
from services.data_service import UserDataService

class DbSessionMiddleware(BaseMiddleware):
    def __init__(self, db_manager : DatabaseManager):
        super().__init__ 
        self.db_manager = db_manager

    async def __call__(self,
                    handler: Callable[[TelegramObject, Dict[str, Any]],
                    Awaitable[Any]],
                    event: TelegramObject,
                    data: Dict[str, Any]) -> Any:
        data["db_manager"] = self.db_manager
        data["user_service"] = UserDataService(db_manager=self.db_manager)
        return await handler(event, data)

