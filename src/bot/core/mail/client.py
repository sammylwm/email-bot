import asyncio
from collections.abc import AsyncIterator
from types import TracebackType
from typing import Self

from aioimaplib import IMAP4_SSL, STOP_WAIT_SERVER_PUSH, quoted


class MailClient:
    def __init__(
        self, host: str, username: str, password: str, port: int = 993
    ) -> None:
        self.host = host
        self.username = username
        self.password = password
        self.port = port
        self._client: IMAP4_SSL | None = None

    @property
    def client(self) -> IMAP4_SSL:
        if self._client is None:
            raise RuntimeError("Нет подключения к IMAP")
        return self._client

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.disconnect()

    async def connect(self) -> None:
        if self._client is not None:
            raise RuntimeError("IMAP уже подключён")

        client = IMAP4_SSL(host=self.host, port=self.port, timeout=30)
        try:
            await client.wait_hello_from_server()
            response = await client.login(self.username, self.password)
            if response.result != "OK":
                raise ConnectionError("Ошибка авторизации IMAP")
        except BaseException:
            self._close_transport(client)
            raise
        self._client = client

    async def disconnect(self) -> None:
        client, self._client = self._client, None
        if client is None:
            return
        try:
            await client.logout()
        finally:
            self._close_transport(client)

    @staticmethod
    def _close_transport(client: IMAP4_SSL) -> None:
        protocol = client.protocol
        if protocol is not None and protocol.transport is not None:
            protocol.transport.close()

    async def select(self, folder: str = "INBOX") -> None:
        if any(char in folder for char in "\r\n\0"):
            raise ValueError("Недопустимое имя папки")
        response = await self.client.select(quoted(folder))
        if response.result != "OK":
            raise ValueError(f"Ошибка открытия папки {folder}")

    async def unseen(self) -> list[int]:
        response = await self.client.uid_search("UNSEEN", charset=None)
        if response.result != "OK":
            raise RuntimeError("Ошибка поиска писем")
        return [int(uid) for uid in response.lines[0].split()]

    async def listen(self) -> AsyncIterator[list[bytes]]:
        client = self.client
        while self._client is client:
            async with asyncio.timeout(client.timeout):
                idle = await client.idle_start(timeout=1500)
            try:
                events = await client.wait_server_push()
            finally:
                client.idle_done()
                response = await asyncio.wait_for(idle, timeout=client.timeout)
            if response.result != "OK":
                raise ConnectionError("Ошибка IMAP IDLE")
            if events != STOP_WAIT_SERVER_PUSH:
                yield list(events)
