from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from aiogram import Bot, Dispatcher
from aiogram.types import Message
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from bot.core.mail.manager import MailManager
from bot.handlers.mail_add import MailAdd, router
from bot.settings import settings


class MailAddTests(IsolatedAsyncioTestCase):
    async def test_dialog(self) -> None:
        key = Fernet.generate_key()
        self.enterContext(
            patch.object(settings.app, "mail_key", SecretStr(key.decode()))
        )
        answer = self.enterContext(
            patch.object(Message, "answer", new_callable=AsyncMock)
        )
        delete = self.enterContext(
            patch.object(Message, "delete", new_callable=AsyncMock)
        )
        session = AsyncMock(spec=AsyncSession)
        manager = Mock(spec=MailManager)
        bot = await self.enterAsyncContext(Bot("123:test"))
        dispatcher = Dispatcher()
        state = dispatcher.fsm.get_context(bot, chat_id=42, user_id=42)

        async def send(text: str) -> None:
            message = Message.model_validate(
                {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"id": 42, "type": "private"},
                    "from": {"id": 42, "is_bot": False, "first_name": "Test"},
                    "text": text,
                }
            )
            await router.propagate_event(
                "message",
                message,
                bot=bot,
                state=state,
                raw_state=await state.get_state(),
                session=session,
                mail_manager=manager,
            )

        await send("/mail_add")
        await send("https://example.com")
        self.assertEqual(await state.get_state(), MailAdd.imap.state)
        await send("imap.example.com")
        await send("wrong")
        self.assertEqual(await state.get_state(), MailAdd.email.state)
        await send("test@example.com")
        self.assertEqual(await state.get_state(), MailAdd.password.state)
        await send("/cancel")
        self.assertIsNone(await state.get_state())
        self.assertEqual(await state.get_data(), {})
        session.scalar.assert_not_awaited()

        for result in (1, None):
            session.scalar.return_value = result
            await send("/mail_add")
            await send("imap.example.com")
            await send("test@example.com")
            await send("sample password")
            self.assertIsNone(await state.get_state())
            self.assertEqual(await state.get_data(), {})
            answer.assert_awaited_with(
                "Почта добавлена." if result else "Эта почта уже добавлена."
            )

        manager.add.assert_called_once_with(1)
        self.assertEqual(delete.await_count, 2)
        self.assertEqual(session.commit.await_count, 2)
        params = session.scalar.await_args.args[0].compile().params
        self.assertEqual(params["email"], "test@example.com")
        self.assertEqual(params["host"], "imap.example.com")
        self.assertEqual(Fernet(key).decrypt(params["password"]), b"sample password")
