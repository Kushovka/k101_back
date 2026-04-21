from aiogram.types import Message
from services.data_service import UserDataService
from db.database_manager import DatabaseManager

from config import config

def is_not_blocked(handler):
    async def wrapper(message: Message, *args, **kwargs):
        
        if not message.from_user or not message.from_user.username:
            await message.answer("❌ Не удалось определить пользователя")
            return
        
        username = message.from_user.username 

        db_url = config.DB_URL
        db_manager = DatabaseManager(db_url)
        await db_manager.connect()
        user_service = UserDataService(db_manager=db_manager)
    
        user = await user_service.get_user_data_by_username(username)
        if user and user.get("is_blocked"):
            await message.answer("❌ Вы заблокированы и не можете использовать бота.")
            return
        
        return await handler(message, *args, **kwargs)
    
    return wrapper