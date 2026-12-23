import asyncio
from email.message import EmailMessage
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram import Bot
from aiogram.types import Message
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from bot.core.mail.client import MailAuthenticationError, MailClient
from bot.core.mail.listener import MailListener
from bot.core.mail.manager import MailManager
from bot.core.models import MailAccount
from bot.handlers.mail import router
from bot.settings import settings


class MailManagerTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.bot = AsyncMock(spec=Bot)
        self.factory = MagicMock()
        self.session = AsyncMock(spec=AsyncSession)
        self.factory.return_value.__aenter__.return_value = self.session
        self.factory.begin.return_value.__aenter__.return_value = self.session
        self.listener = MailListener(1, self.bot, self.factory)
        key = Fernet.generate_key()
        self.enterContext(
            patch.object(settings.app, "mail_key", SecretStr(key.decode()))
        )
        self.account = MailAccount(
            id=1,
            email="a@example.org",
            host="imap.example.org",
            port=993,
            is_active=True,
            password=Fernet(key).encrypt(b"test"),
            last_uid=0,
        )
        self.session.scalar.return_value = None
        self.session.get.return_value = self.account
        self.client = MagicMock(spec=MailClient)
        self.client.uid_validity = 5
        self.client.uid_next = 12
        self.client.fetch_message.return_value = b"From: Sender <b@example.org>\r\nSubject: =?utf-8?b?0KLQtdGB0YI=?=\r\n\r\nHello"

    async def test_initial_sync_events_and_reconnect(self) -> None:
        self.client.listen.return_value.__aiter__.return_value = [
            [b"3 EXISTS"],
            [b"3 EXISTS"],
        ]
        self.client.uids_after.side_effect = [[], [12], [], [15]]
        await self.listener.listen(self.client, self.account)
        self.client.uids_after.assert_any_await(11)
        self.bot.send_rich_message.assert_awaited_once()
        text = self.bot.send_rich_message.await_args.args[1].model_dump_json()
        for fragment in ("a@example.org", "b@example.org", "Тест", "Hello"):
            self.assertIn(fragment, text)
        self.assertEqual(self.account.last_uid, 12)
        self.client.listen.return_value.__aiter__.return_value = []
        await self.listener.listen(self.client, self.account)
        self.client.uids_after.assert_awaited_with(12)
        self.assertEqual(self.account.last_uid, 15)
        self.assertEqual(self.bot.send_rich_message.await_count, 2)

    async def test_files_follow_notification(self) -> None:
        message = EmailMessage()
        message.set_content("Hello")
        message.add_related(
            b"logo",
            maintype="image",
            subtype="png",
            cid="<logo>",
            disposition="inline",
            filename="logo.png",
        )
        payload = bytes(range(256)) * 300
        message.add_attachment(
            payload, maintype="application", subtype="pdf", filename="Отчёт.pdf"
        )
        message.add_attachment("Notes", filename="notes.txt")
        self.account.uid_validity = 5
        self.client.uids_after.return_value = [1]
        self.client.fetch_message.return_value = message.as_bytes()
        self.bot.send_rich_message.return_value.message_id = 123
        await self.listener.sync(self.client, self.account)
        self.client.fetch_message.assert_awaited_once_with(1, full=True)
        self.assertEqual(
            [call[0] for call in self.bot.method_calls],
            ["send_rich_message", "send_document", "send_document"],
        )
        first, second = self.bot.send_document.await_args_list
        self.assertEqual(first.args[1].filename, "Отчёт.pdf")
        self.assertEqual(first.args[1].data, payload)
        self.assertEqual(second.args[1].filename, "notes.txt")
        self.assertEqual(second.kwargs["reply_parameters"].message_id, 123)
        self.assertEqual(self.account.last_uid, 1)

    async def test_related_logos_are_skipped_but_ticket_and_photo_are_sent(
        self,
    ) -> None:
        message = EmailMessage()
        message.set_content('<img src="cid:logo">', subtype="html")
        for cid in ("logo", "duplicate"):
            message.add_related(
                b"logo",
                maintype="image",
                subtype="png",
                cid=f"<{cid}>",
                disposition="attachment",
                filename="name",
            )
        message.add_attachment(
            b"ticket",
            maintype="application",
            subtype="pdf",
            cid="<ticket>",
            filename="ticket.pdf",
        )
        message.add_attachment(
            b"photo",
            maintype="image",
            subtype="png",
            cid="<photo>",
            filename="photo.png",
        )
        self.account.uid_validity = 5
        self.client.uids_after.return_value = [1]
        self.client.fetch_message.return_value = message.as_bytes()
        self.bot.send_rich_message.return_value.message_id = 123
        await self.listener.sync(self.client, self.account)
        self.assertEqual(
            [call.args[1].filename for call in self.bot.send_document.await_args_list],
            ["ticket.pdf", "photo.png"],
        )

    async def test_oversized_message_does_not_send_partial_file(self) -> None:
        message = EmailMessage()
        message.set_content("Hello")
        message.add_attachment("Notes", filename="notes.txt")
        self.account.uid_validity = 5
        self.client.uids_after.return_value = [1]
        self.client.fetch_message.return_value = message.as_bytes()
        self.bot.send_rich_message.return_value.message_id = 123
        with patch("bot.core.mail.listener.MAX_MESSAGE_SIZE", 128):
            await self.listener.sync(self.client, self.account)
        self.bot.send_document.assert_not_awaited()
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(self.account.last_uid, 1)

    async def test_validity_change_skips_old_messages(self) -> None:
        self.account.uid_validity = 4
        self.account.last_uid = 40
        self.client.uids_after.return_value = []
        await self.listener.listen(self.client, self.account)
        self.assertEqual(self.account.uid_validity, 5)
        self.assertEqual(self.account.last_uid, 11)
        self.bot.send_rich_message.assert_not_awaited()

    async def test_failed_delivery_does_not_advance_uid(self) -> None:
        self.account.uid_validity = 5
        self.client.uids_after.return_value = [1]
        self.bot.send_rich_message.side_effect = ConnectionError
        with self.assertRaises(ConnectionError):
            await self.listener.sync(self.client, self.account)
        self.session.execute.assert_not_awaited()
        self.assertEqual(self.account.last_uid, 0)

    async def test_retry_and_stop_on_auth_error(self) -> None:
        with (
            patch("bot.core.mail.listener.MailClient") as client,
            patch("bot.core.mail.listener.asyncio.sleep") as sleep,
        ):
            client.return_value.__aenter__.side_effect = [
                ConnectionError,
                TimeoutError,
                MailAuthenticationError,
            ]
            await self.listener.run()
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [5, 10])
        self.bot.send_message.assert_awaited_once()
        self.session.execute.assert_awaited_once()

    async def test_independent_tasks_and_shutdown(self) -> None:
        manager = MailManager(self.bot, self.factory)
        result = MagicMock()
        result.all.return_value = [1, 2]
        self.session.scalars.return_value = result
        with patch.object(MailListener, "run", asyncio.Event().wait):
            await manager.start()
            first, second = manager.tasks.values()
            manager.add(1)
            self.assertIs(manager.tasks[1], first)
            await manager.restart(1)
            self.assertTrue(first.cancelled())
            self.assertFalse(second.done())
            self.assertIsNot(manager.tasks[1], first)
            await manager.remove(1)
            self.assertNotIn(1, manager.tasks)
            await manager.stop()
            self.assertTrue(second.cancelled())
            self.assertFalse(manager.tasks)

    async def test_invalid_key_does_not_attempt_imap_login(self) -> None:
        self.account.password = b"invalid"
        with patch("bot.core.mail.listener.MailClient") as client:
            await self.listener.run()
        client.assert_not_called()
        self.bot.send_message.assert_awaited_once()
        self.assertIn("APP__APP__MAIL_KEY", self.bot.send_message.await_args.args[1])

    async def test_management_commands(self) -> None:
        manager = AsyncMock(spec=MailManager)
        self.session.scalar.return_value = self.account
        answer = self.enterContext(
            patch.object(Message, "answer", new_callable=AsyncMock)
        )
        async with Bot("123:test") as bot:

            async def send(text: str) -> None:
                message = Message.model_validate(
                    {
                        "message_id": 1,
                        "date": 1,
                        "chat": {"id": 42, "type": "private"},
                        "text": text,
                    }
                )
                await router.propagate_event(
                    "message",
                    message,
                    bot=bot,
                    session=self.session,
                    mail_manager=manager,
                )

            await send("/mail_delete")
            self.session.delete.assert_not_awaited()
            await send("/mail_stop a@example.org")
            self.assertFalse(self.account.is_active)
            manager.remove.assert_awaited_once_with(1)
            await send("/mail_restart a@example.org")
            self.assertTrue(self.account.is_active)
            manager.restart.assert_awaited_once_with(1)
            await send("/mail_delete a@example.org")
            self.session.delete.assert_awaited_once_with(self.account)
            self.assertEqual(manager.remove.await_count, 2)
            self.assertEqual(self.session.commit.await_count, 3)
            self.session.scalar.return_value = None
            await send("/mail_restart missing@example.org")
            answer.assert_awaited_with("Аккаунт не найден.")
            manager.restart.assert_awaited_once()

    async def test_blocked_sender_skipped_and_uid_saved(self) -> None:
        self.session.scalar.return_value = 10
        self.account.uid_validity = 5
        self.client.uids_after.return_value = [17]
        await self.listener.sync(self.client, self.account)
        self.bot.send_rich_message.assert_not_awaited()
        self.assertEqual(self.account.last_uid, 17)
