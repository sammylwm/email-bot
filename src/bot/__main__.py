import asyncio
from argparse import ArgumentParser

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatType
from aiogram.types import BotCommandScopeChat

from bot.commands import collect_commands
from bot.core.mail.client import MailClient
from bot.core.mail.manager import MailManager
from bot.core.models import DatabaseHelper
from bot.handlers import router
from bot.middlewares.database import DatabaseMiddleware
from bot.settings import settings


async def run() -> None:
    db_helper = DatabaseHelper(url=settings.database.url)
    dispatcher = Dispatcher()
    dispatcher.update.outer_middleware(DatabaseMiddleware(db_helper.session_factory))
    dispatcher.message.filter(
        F.chat.type == ChatType.PRIVATE, F.from_user.id == settings.app.owner_id
    )
    dispatcher.include_router(router)

    async with Bot(token=settings.app.token.get_secret_value()) as bot:
        manager = MailManager(bot, db_helper.session_factory)
        dispatcher.startup.register(manager.start)
        dispatcher.shutdown.register(manager.stop)
        dispatcher.shutdown.register(db_helper.dispose)
        await bot.set_my_commands(
            collect_commands(dispatcher),
            scope=BotCommandScopeChat(chat_id=settings.app.owner_id),
        )
        await dispatcher.start_polling(
            bot, mail_manager=manager, close_bot_session=False
        )


async def watch_mail() -> None:
    async with MailClient(
        "imap.gmail.com", "lednevdosa@gmail.com", "dbij pqvi cowl uucu"
    ) as mail:
        await mail.select()
        print(await mail.unseen())
        async for events in mail.listen():
            print(events)


def main() -> None:
    parser = ArgumentParser()
    parser.add_argument("--mail", action="store_true", help="Проверить IMAP IDLE")
    args = parser.parse_args()
    asyncio.run(watch_mail() if args.mail else run())


if __name__ == "__main__":
    main()
