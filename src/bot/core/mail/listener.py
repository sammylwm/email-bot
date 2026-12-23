import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramEntityTooLarge,
)
from aiogram.types import BufferedInputFile, LinkPreviewOptions, ReplyParameters
from aioimaplib import AioImapException
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.core.mail.client import MAX_MESSAGE_SIZE, MailAuthenticationError, MailClient
from bot.core.mail.content import Letter
from bot.core.mail.view import MailAction, render_mail
from bot.core.models import BlockedSender, MailAccount
from bot.settings import settings

logger = logging.getLogger(__name__)


class MailListener:
    def __init__(
        self,
        account_id: int,
        bot: Bot,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self.account_id = account_id
        self.bot = bot
        self.session_factory = session_factory
        self.delay = 5

    async def notify(self, text: str) -> None:
        await self.bot.send_message(
            settings.app.owner_id,
            text,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )

    async def run(self) -> None:
        while True:
            try:
                async with self.session_factory() as session:
                    account = await session.get(MailAccount, self.account_id)
                if account is None or not account.is_active:
                    return
                try:
                    cipher = Fernet(settings.app.mail_key.get_secret_value())
                    password = cipher.decrypt(account.password).decode()
                except (ValueError, InvalidToken):
                    await self.notify(
                        f"Не удалось расшифровать пароль {account.email}. Проверьте APP__APP__MAIL_KEY и перезапустите бота."
                    )
                    return
                try:
                    async with MailClient(
                        account.host, account.email, password, account.port
                    ) as client:
                        await self.listen(client, account)
                except MailAuthenticationError:
                    await self.notify(
                        f"IMAP отклонил вход для {account.email}. Прослушивание остановлено. Проверьте пароль приложения."
                    )
                    async with self.session_factory.begin() as session:
                        await session.execute(
                            update(MailAccount)
                            .where(MailAccount.id == self.account_id)
                            .values(is_active=False)
                        )
                    return
            except (
                OSError,
                AioImapException,
                TelegramAPIError,
                SQLAlchemyError,
                ValueError,
            ) as error:
                logger.warning(
                    "Ящик %s: %s. Повтор через %s с.",
                    self.account_id,
                    type(error).__name__,
                    self.delay,
                )
                await asyncio.sleep(self.delay)
                self.delay = min(self.delay * 2, 300)

    async def listen(self, client: MailClient, account: MailAccount) -> None:
        await client.select()
        if client.uid_validity is None:
            raise ConnectionError("IMAP не вернул UIDVALIDITY")
        if account.uid_validity != client.uid_validity:
            account.uid_validity = client.uid_validity
            last_uid = (
                client.uid_next - 1
                if client.uid_next
                else max(await client.uids_after(0), default=0)
            )
            await self.checkpoint(account, last_uid)
        await self.sync(client, account)
        async for _ in client.listen(sync_on_timeout=True):
            await self.sync(client, account)
            self.delay = 5

    async def sync(self, client: MailClient, account: MailAccount) -> None:
        for uid in await client.uids_after(account.last_uid):
            raw = await client.fetch_message(uid, full=True)
            if raw is not None:
                oversized = len(raw) > MAX_MESSAGE_SIZE
                letter = await asyncio.to_thread(
                    Letter.parse,
                    raw[:65536] if oversized else raw,
                    attachments=not oversized,
                )
                del raw
                await self.deliver(account, uid, letter, oversized=oversized)
            await self.checkpoint(account, uid)

    async def deliver(
        self, account: MailAccount, uid: int, letter: Letter, *, oversized: bool = False
    ) -> None:
        if account.uid_validity is None:
            raise ConnectionError("Нет UIDVALIDITY")
        if letter.address:
            async with self.session_factory() as session:
                if (
                    await session.scalar(
                        select(BlockedSender.id).where(
                            BlockedSender.account_id == account.id,
                            BlockedSender.sender == letter.address,
                        )
                    )
                    is not None
                ):
                    return
        ref = MailAction(account=account.id, validity=account.uid_validity, uid=uid)
        rich, keyboard = render_mail(account.email, letter, ref)
        sent = await self.bot.send_rich_message(
            settings.app.owner_id, rich, reply_markup=keyboard
        )

        if not oversized and not letter.attachments:
            return
        reply = ReplyParameters(
            message_id=sent.message_id, allow_sending_without_reply=True
        )
        if oversized:
            await self.bot.send_message(
                settings.app.owner_id,
                "Письмо больше 75 МиБ. Проверьте вложения в почте.",
                reply_parameters=reply,
            )
        for file in letter.attachments:
            try:
                await self.bot.send_document(
                    settings.app.owner_id,
                    BufferedInputFile(file.data, filename=file.name),
                    reply_parameters=reply,
                )
            except (TelegramBadRequest, TelegramEntityTooLarge):
                await self.bot.send_message(
                    settings.app.owner_id,
                    f"Telegram не принял вложение «{file.name}». Откройте его в почте.",
                    reply_parameters=reply,
                )

    async def checkpoint(self, account: MailAccount, uid: int) -> None:
        async with self.session_factory.begin() as session:
            await session.execute(
                update(MailAccount)
                .where(MailAccount.id == self.account_id)
                .values(uid_validity=account.uid_validity, last_uid=uid)
            )
        account.last_uid = uid
