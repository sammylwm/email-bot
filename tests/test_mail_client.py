import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from aioimaplib import STOP_WAIT_SERVER_PUSH, Response

from bot.core.mail.client import MailClient


class MailClientTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        factory = self.enterContext(
            patch("bot.core.mail.client.IMAP4_SSL", autospec=True)
        )
        self.imap = factory.return_value
        self.imap.timeout = 1
        self.imap.protocol = Mock()
        self.imap.login.return_value = Response("OK", [])
        self.imap.select.return_value = Response("OK", [])
        self.mail = MailClient("imap.example.org", "user", "password")

    async def test_unseen(self) -> None:
        async with self.mail as mail:
            await mail.select()
            self.imap.select.assert_awaited_once_with('"INBOX"')
            self.imap.uid_search.side_effect = [
                Response("OK", [b"12 42", b"SEARCH completed"]),
                Response("OK", [b"", b"SEARCH completed"]),
            ]
            self.assertEqual(await mail.unseen(), [12, 42])
            self.assertEqual(await mail.unseen(), [])
            self.imap.uid_search.assert_awaited_with("UNSEEN", charset=None)
        self.imap.logout.assert_awaited_once()

    async def test_failed_login_closes_connection(self) -> None:
        self.imap.login.return_value = Response("NO", [])
        with self.assertRaises(ConnectionError):
            await self.mail.connect()
        self.imap.protocol.transport.close.assert_called_once()

    async def test_idle_renews_and_finishes_before_yield(self) -> None:
        idle = asyncio.get_running_loop().create_future()
        idle.set_result(Response("OK", []))
        self.imap.idle_start.return_value = idle
        self.imap.wait_server_push.side_effect = [STOP_WAIT_SERVER_PUSH, [b"3 EXISTS"]]
        async with self.mail as mail:
            await mail.select()
            async for events in mail.listen():
                self.assertEqual(events, [b"3 EXISTS"])
                self.assertEqual(self.imap.idle_done.call_count, 2)
                break

    async def test_uid_search_filters_previous_uid_and_fetch_preserves_flags(
        self,
    ) -> None:
        self.imap.select.return_value = Response(
            "OK", [b"OK [UIDVALIDITY 4294967294]", b"OK [UIDNEXT 31]"]
        )
        self.imap.uid_search.return_value = Response("OK", [b"29 32 31"])
        self.imap.uid.return_value = Response(
            "OK", [b"2 FETCH (UID 31 BODY[]<0> {4}", b"body", b")"]
        )
        async with self.mail as mail:
            await mail.select()
            self.assertEqual(mail.uid_validity, 4294967294)
            self.assertEqual(mail.uid_next, 31)
            self.assertEqual(await mail.uids_after(30), [31, 32])
            self.imap.uid_search.assert_awaited_once_with("UID", "31:*", charset=None)
            self.assertEqual(await mail.fetch_message(31), b"body")
            self.imap.uid.assert_awaited_once_with(
                "FETCH", "31", "(BODY.PEEK[]<0.65536>)"
            )

    async def test_idle_disconnect(self) -> None:
        idle = asyncio.get_running_loop().create_future()
        self.imap.idle_start.return_value = idle
        self.imap.wait_server_push.return_value = [b"BYE server shutdown"]
        with self.assertRaises(ConnectionError):
            async with self.mail as mail:
                await anext(mail.listen())
        self.assertTrue(idle.cancelled())
        self.imap.protocol.transport.close.assert_called_once()
