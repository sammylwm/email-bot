import asyncio
import re
from collections.abc import AsyncIterator
from types import TracebackType
from typing import Self

from aioimaplib import IMAP4_SSL, STOP_WAIT_SERVER_PUSH, quoted

MAX_MESSAGE_SIZE = 75 * 1024 * 1024


class MailActionError(Exception):
    pass


class MailAuthenticationError(ConnectionError):
    pass


class MailClient:
    def __init__(
        self, host: str, username: str, password: str, port: int = 993
    ) -> None:
        self.host = host
        self.username = username
        self.password = password
        self.port = port
        self.uid_validity: int | None = None
        self.uid_next: int | None = None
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
        if exc_type is None:
            await self.disconnect()
        elif self._client is not None:
            self._close_transport(self._client)
            self._client = None

    async def connect(self) -> None:
        if self._client is not None:
            raise RuntimeError("IMAP уже подключён")

        client = IMAP4_SSL(host=self.host, port=self.port, timeout=30)
        try:
            await client.wait_hello_from_server()
            protocol = client.protocol
            if protocol is None:
                raise ConnectionError("Нет подключения к IMAP")
            queue = protocol.idle_queue
            protocol.conn_lost_cb = lambda _: queue.put_nowait([b"BYE"])
            response = await client.login(self.username, self.password)
            if response.result == "NO" and not any(
                b"[UNAVAILABLE]" in line.upper() for line in response.lines
            ):
                raise MailAuthenticationError("Ошибка авторизации IMAP")
            if response.result != "OK":
                raise ConnectionError("Ошибка входа на IMAP-сервер")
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

        metadata = b" ".join(response.lines)
        validity = re.search(rb"\[UIDVALIDITY (\d+)\]", metadata, re.IGNORECASE)
        next_uid = re.search(rb"\[UIDNEXT (\d+)\]", metadata, re.IGNORECASE)
        self.uid_validity = int(validity[1]) if validity else None
        self.uid_next = int(next_uid[1]) if next_uid else None

    async def uids_after(self, last_uid: int) -> list[int]:
        response = await self.client.uid_search(
            "UID", f"{last_uid + 1}:*", charset=None
        )
        if response.result != "OK":
            raise ConnectionError("Ошибка поиска новых писем")
        uids = (int(value) for value in response.lines[0].split())
        return sorted(uid for uid in uids if uid > last_uid)

    async def fetch_message(
        self, uid: int, *, expanded: bool = False, full: bool = False
    ) -> bytes | None:
        limit = MAX_MESSAGE_SIZE + 1 if full else (2_097_152 if expanded else 65_536)
        response = await self.client.uid("FETCH", str(uid), f"(BODY.PEEK[]<0.{limit}>)")
        if response.result != "OK":
            raise ConnectionError("Ошибка получения письма")
        for index, line in enumerate(response.lines):
            if re.search(rb"BODY\[\](?:<0>)? \{\d+\}$", line, re.IGNORECASE):
                return bytes(response.lines[index + 1])
        if any(b"BODY[" in line.upper() for line in response.lines):
            raise ConnectionError("Не удалось прочитать ответ FETCH")
        return None

    async def mark_seen(self, uid: int) -> None:
        response = await self.client.uid("STORE", str(uid), "+FLAGS", r"(\Seen)")
        if response.result != "OK" or not any(
            b"\\seen" in line.lower() and b"FETCH" in line.upper()
            for line in response.lines
        ):
            raise MailActionError("Сервер не подтвердил прочтение письма.")

    async def move_message(self, uid: int, *, trash: bool) -> None:
        client = self.client
        if not client.has_capability("MOVE"):
            raise MailActionError(
                "Этот сервер не поддерживает перенос писем через IMAP MOVE."
            )
        response = await asyncio.wait_for(
            client.list('""', '"*"'), timeout=client.timeout
        )
        if response.result != "OK":
            raise MailActionError("Не удалось получить список папок.")
        flags = [b"\\trash"] if trash else [b"\\archive", b"\\all"]
        names = (
            {b"trash", b"deleted items", b"deleted messages"}
            if trash
            else {b"archive", b"archives"}
        )
        folders: dict[bytes, str] = {}
        for line in response.lines:
            match = re.fullmatch(rb'\(([^)]*)\) (?:NIL|"[^"]*") (.+)', line)
            if not match:
                continue
            attrs = match[1].lower().split()
            name = match[2].removeprefix(b'"').removesuffix(b'"')
            if (
                b"\\noselect" in attrs
                or name.lower() == b"inbox"
                or any(c in name for c in (b"\r", b"\n", b"\0"))
            ):
                continue
            for flag in flags:
                if flag in attrs:
                    folders[flag] = name.decode()
            if name.lower() in names:
                folders[b"default"] = name.decode()
        folder = next(
            (folders[key] for key in [*flags, b"default"] if key in folders), None
        )
        if folder is None:
            raise MailActionError(
                "Не найдена папка «Корзина»." if trash else "Не найдена папка «Архив»."
            )
        response = await self.client.uid("MOVE", str(uid), quoted(folder))
        if response.result != "OK":
            raise MailActionError("Сервер отклонил перенос письма.")

    async def unseen(self) -> list[int]:
        response = await self.client.uid_search("UNSEEN", charset=None)
        if response.result != "OK":
            raise RuntimeError("Ошибка поиска писем")
        return [int(uid) for uid in response.lines[0].split()]

    async def listen(
        self, *, sync_on_timeout: bool = False
    ) -> AsyncIterator[list[bytes]]:
        client = self.client
        if not client.has_capability("IDLE"):
            while self._client is client:
                await asyncio.sleep(60)
                yield []
            return
        while self._client is client:
            async with asyncio.timeout(client.timeout):
                idle = await client.idle_start(timeout=300)
            try:
                events = await client.wait_server_push(timeout=330)
                if any(event.upper().startswith(b"BYE") for event in events):
                    raise ConnectionError("IMAP закрыл соединение")
            except BaseException:
                idle.cancel()
                client.idle_done()
                raise
            client.idle_done()
            response = await asyncio.wait_for(idle, timeout=client.timeout)
            if response.result != "OK":
                raise ConnectionError("Ошибка IMAP IDLE")
            if events != STOP_WAIT_SERVER_PUSH:
                yield list(events)
            elif sync_on_timeout:
                yield []
