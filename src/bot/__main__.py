import asyncio

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatType
from aiogram.types import BotCommandScopeChat

from bot.commands import collect_commands
from bot.handlers import router
from bot.settings import Settings


async def run() -> None:
    config = Settings.model_validate({}).app
    dispatcher = Dispatcher()
    dispatcher.message.filter(
        F.chat.type == ChatType.PRIVATE, F.from_user.id == config.owner_id
    )
    dispatcher.include_router(router)

    async with Bot(token=config.token.get_secret_value()) as bot:
        await bot.set_my_commands(
            collect_commands(dispatcher),
            scope=BotCommandScopeChat(chat_id=config.owner_id),
        )
        await dispatcher.start_polling(bot, close_bot_session=False)


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
