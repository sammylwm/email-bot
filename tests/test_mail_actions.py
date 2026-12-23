from email.message import EmailMessage
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.types import CallbackQuery, Message
from aioimaplib import Response
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from bot.core.mail.client import MailActionError, MailClient
from bot.core.mail.content import Letter
from bot.core.mail.view import MailAction, render_mail
from bot.core.models import MailAccount
from bot.handlers.mail_actions import confirmation, mail_action, update_mail
from bot.settings import settings


class ActionTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        key = Fernet.generate_key()
        self.enterContext(
            patch.object(settings.app, "mail_key", SecretStr(key.decode()))
        )
        self.enterContext(patch.object(settings.app, "owner_id", 42))
        self.account = MailAccount(
            id=1,
            email="owner@example.org",
            host="imap.example.org",
            port=993,
            password=Fernet(key).encrypt(b"test"),
            uid_validity=99,
        )
        self.session = AsyncMock(spec=AsyncSession)
        self.session.get.return_value = self.account
        self.session.scalar.return_value = None
        self.ref = MailAction(account=1, validity=99, uid=123)
        self.raw = b"From: Hello <A@example.org>\r\nSubject: <b>News</b>\r\nList-Unsubscribe: <https://example.org/remove>\r\nContent-Type: text/html\r\n\r\n<style>hidden</style><p>Hello &amp; welcome</p><script>hidden</script>"
        self.letter = Letter.parse(self.raw)
        self.ms = AsyncMock()
        factory = self.enterContext(
            patch("bot.handlers.mail_actions.MailClient", autospec=True)
        )
        self.client = factory.return_value
        self.client.__aenter__.return_value = self.client
        self.client.uid_validity = 99
        self.client.fetch_message.return_value = self.raw

    async def test_render_and_navigation(self) -> None:
        self.assertEqual(self.letter.address, "a@example.org")
        self.assertEqual(self.letter.body, "Hello & welcome")
        self.letter.body += "x" * 3200
        rich, markup = render_mail(self.account.email, self.letter, self.ref)
        self.assertIn("<b>News</b>", rich.model_dump_json())
        assert markup is not None
        self.assertEqual([len(row) for row in markup.inline_keyboard], [2, 2])
        for row in markup.inline_keyboard:
            for button in row:
                ref = MailAction.unpack(button.callback_data or "")
                self.assertEqual((ref.account, ref.validity, ref.uid), (1, 99, 123))
        self.ref.page = 1
        _, expanded = render_mail(self.account.email, self.letter, self.ref)
        assert expanded is not None
        self.assertIn("Далее", expanded.inline_keyboard[0][0].text)
        await update_mail(self.ms, self.ref, self.session)
        self.client.fetch_message.assert_awaited_once_with(123, expanded=True)
        self.client.mark_seen.assert_not_awaited()

    async def test_confirm_and_move(self) -> None:
        self.ref.action = "trash"
        await update_mail(self.ms, self.ref, self.session)
        self.client.move_message.assert_not_awaited()
        markup = self.ms.edit_text.await_args.kwargs["reply_markup"]
        confirm = MailAction.unpack(markup.inline_keyboard[0][0].callback_data)
        await update_mail(self.ms, confirm, self.session)
        self.client.move_message.assert_awaited_once_with(123, trash=True)
        self.assertIsNone(self.ms.edit_text.await_args.kwargs["reply_markup"])

    async def test_reject_stale_uid(self) -> None:
        self.client.uid_validity = 100
        self.ref.action = "delete"
        with self.assertRaises(MailActionError):
            await update_mail(self.ms, self.ref, self.session)
        self.client.fetch_message.assert_not_awaited()
        self.client.move_message.assert_not_awaited()

    async def test_owner_and_current_keyboard_required(self) -> None:
        query = CallbackQuery.model_validate(
            {
                "id": "1",
                "from": {"id": 43, "is_bot": False, "first_name": "test"},
                "chat_instance": "test",
                "data": self.ref.pack(),
                "message": {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"type": "private", "id": 42},
                },
            }
        )
        with patch.object(CallbackQuery, "answer", new_callable=AsyncMock) as answer:
            await mail_action(query, self.ref, self.session)
            answer.assert_awaited_once_with("Нет доступа", show_alert=True)
            query = query.model_copy(
                update={"from_user": query.from_user.model_copy(update={"id": 42})}
            )
            await mail_action(query, self.ref, self.session)
            answer.assert_awaited_with("Кнопка устарела", show_alert=True)
        self.session.get.assert_not_awaited()

    async def test_unsubscribe(self) -> None:
        self.ref.action = "unsubscribe"
        prompt, keyboard = confirmation(self.ref, self.letter)
        self.assertIn("example.org", prompt)
        self.assertEqual(
            keyboard.inline_keyboard[0][0].url, "https://example.org/remove"
        )
        bad = Letter()
        bad.read_unsubscribe("<javascript:bad>, <https://example.org@bad.invalid/>")
        with self.assertRaises(MailActionError):
            confirmation(self.ref, bad)
        bad.read_unsubscribe("<mailto:list@example.org?subject=remove>")
        with self.assertRaisesRegex(MailActionError, "list@example.org"):
            confirmation(self.ref, bad)

    async def test_imap_flags_and_special_use_folders(self) -> None:
        client = MailClient("imap.example.org", "test", "test")
        imap = MagicMock()
        client._client = imap
        imap.timeout = 2
        imap.uid = AsyncMock(
            return_value=Response("OK", [rb"7 FETCH (UID 123 FLAGS (\Seen))"])
        )
        imap.list = AsyncMock(
            return_value=Response(
                "OK", [rb'(\Trash) "/" "Deleted Items"', rb'(\Archive) "/" "Saved"']
            )
        )
        await client.mark_seen(123)
        imap.uid.assert_awaited_with("STORE", "123", "+FLAGS", r"(\Seen)")
        await client.move_message(123, trash=False)
        imap.uid.assert_awaited_with("MOVE", "123", '"Saved"')
        await client.move_message(123, trash=True)
        imap.uid.assert_awaited_with("MOVE", "123", '"Deleted Items"')
        imap.has_capability.return_value = False
        with self.assertRaises(MailActionError):
            await client.move_message(123, trash=True)
        self.assertEqual(imap.uid.await_count, 3)

    async def test_html_links_and_plain_urls(self) -> None:
        message = EmailMessage()
        message.set_content("Plain alternative")
        message.add_alternative(
            '<p>https://example.org</p><p>См. <a href="https://example.org/?a=1&amp;b=2"><b>Отчёт</b></a> и <a href="javascript:bad()">текст</a></p>',
            subtype="html",
        )
        letter = Letter.parse(message.as_bytes())
        self.assertEqual(letter.body, "https://example.org\n\nСм. Отчёт и текст")
        rich, _ = render_mail(self.account.email, letter, self.ref)
        self.assertFalse(rich.skip_entity_detection)
        self.assertEqual(
            rich.model_dump(mode="json")["blocks"][-1]["text"],
            [
                "См. ",
                {"type": "url", "text": "Отчёт", "url": "https://example.org/?a=1&b=2"},
                " и текст",
            ],
        )

    async def test_forwarded_letter_preview(self) -> None:
        message = EmailMessage()
        message["Subject"] = "Fwd: Calendar"
        message["From"] = "Иван <sender@example.org>"
        message["Date"] = "Thu, 10 Dec 2026 19:45:00 +0000"
        forwarded = (
            "---------- Forwarded message ---------\n"
            "От: Sarah from Example <sarah@example.org>\n"
            "Date: чт, 10 дек. 2026 г., 10:00\n"
            "Subject: Calendar\n"
            "To: <sender@example.org>\n\n"
        )
        for header in (forwarded, " ".join(forwarded.split()) + " "):
            message.set_content(
                header + "Hello,\n\nFirst paragraph.\n\nSecond paragraph."
            )
            letter = Letter.parse(message.as_bytes())
            self.assertEqual(letter.address, "sender@example.org")
            self.assertEqual(letter.sent, "10 декабря 2026  ·  22:45 МСК")
            rich, _ = render_mail(self.account.email, letter, self.ref)
            blocks = rich.model_dump(mode="json")["blocks"]
            self.assertEqual(blocks[0]["text"], "Calendar")
            self.assertEqual(blocks[1]["text"][1]["text"], "Иван")
            self.assertEqual(blocks[4]["type"], "details")
            self.assertEqual(blocks[4]["summary"][1]["text"], "Sarah from Example")
            self.assertIn("10:00", blocks[5]["text"])
            self.assertEqual(
                [block["text"] for block in blocks[-3:]],
                ["Hello,", "First paragraph.", "Second paragraph."],
            )

    async def test_more_menu_without_imap(self) -> None:
        self.ref.page = 1
        self.letter.body = "a" * 4000
        _, markup = render_mail(self.account.email, self.letter, self.ref, blocked=True)
        assert markup is not None
        query = CallbackQuery.model_validate(
            {
                "id": "1",
                "from": {"id": 42, "is_bot": False, "first_name": "test"},
                "chat_instance": "test",
                "data": markup.inline_keyboard[-1][-1].callback_data,
                "message": {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"type": "private", "id": 42},
                    "reply_markup": markup,
                },
            }
        )
        with (
            patch.object(CallbackQuery, "answer", new_callable=AsyncMock),
            patch.object(Message, "edit_reply_markup", new_callable=AsyncMock) as edit,
        ):
            await mail_action(query, MailAction.unpack(query.data or ""), self.session)
        assert edit.await_args is not None
        rows = edit.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(rows[0], markup.inline_keyboard[0])
        self.assertEqual(
            [
                [MailAction.unpack(b.callback_data).action for b in row]
                for row in rows[1:]
            ],
            [["unsubscribe", "unblock"], ["back_b", "trash"]],
        )
        self.client.select.assert_not_awaited()
        self.session.get.assert_not_awaited()
