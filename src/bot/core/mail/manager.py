import asyncio

from aiogram import Bot
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.core.mail.listener import MailListener
from bot.core.models import MailAccount


class MailManager:
    def __init__(
        self, bot: Bot, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        self.bot = bot
        self.session_factory = session_factory
        self.tasks: dict[int, asyncio.Task[None]] = {}
        self.stopping = False

    async def start(self) -> None:
        self.stopping = False
        async with self.session_factory() as session:
            ids = (
                await session.scalars(
                    select(MailAccount.id).where(MailAccount.is_active)
                )
            ).all()
        for account_id in ids:
            self.add(account_id)

    def add(self, account_id: int) -> None:
        if self.stopping or account_id in self.tasks:
            return
        listener = MailListener(account_id, self.bot, self.session_factory)
        task = asyncio.create_task(listener.run(), name=f"mail-{account_id}")
        self.tasks[account_id] = task
        task.add_done_callback(lambda _: self.tasks.pop(account_id, None))

    async def remove(self, account_id: int) -> None:
        task = self.tasks.get(account_id)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def restart(self, account_id: int) -> None:
        await self.remove(account_id)
        self.add(account_id)

    async def stop(self) -> None:
        self.stopping = True
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
