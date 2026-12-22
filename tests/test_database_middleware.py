import asyncio
from unittest import IsolatedAsyncioTestCase

from aiogram import Bot, Dispatcher
from aiogram.types import Message, Update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.middlewares.database import DatabaseMiddleware


class DatabaseMiddlewareTests(IsolatedAsyncioTestCase):
    async def test_concurrent_updates_close_independent_sessions(self) -> None:
        dispatcher = Dispatcher()
        dispatcher.update.outer_middleware(DatabaseMiddleware(async_sessionmaker()))
        sessions: dict[int, AsyncSession] = {}
        barrier = asyncio.Barrier(2)

        @dispatcher.message()
        async def handle(message: Message, session: AsyncSession) -> int:
            sessions[message.message_id] = session
            await session.begin()
            await barrier.wait()
            if message.message_id == 2:
                raise ValueError("handler failed")
            return message.message_id

        async with Bot("123:test") as bot, asyncio.timeout(5):
            results = await asyncio.gather(
                *(
                    dispatcher.feed_update(
                        bot,
                        Update.model_validate(
                            {
                                "update_id": index,
                                "message": {
                                    "message_id": index,
                                    "date": 1,
                                    "chat": {"id": 42, "type": "private"},
                                },
                            }
                        ),
                    )
                    for index in (1, 2)
                ),
                return_exceptions=True,
            )

        self.assertEqual(results[0], 1)
        self.assertIsInstance(results[1], ValueError)
        self.assertIsNot(sessions[1], sessions[2])
        for session in sessions.values():
            self.assertFalse(session.in_transaction())
