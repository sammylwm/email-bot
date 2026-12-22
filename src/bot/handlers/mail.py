from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.core.models import MailAccount

router = Router()


@router.message(Command("mail_list"))
async def mail_list(ms: Message, session: AsyncSession) -> None:
    """Список почтовых аккаунтов."""
    accounts = (await session.scalars(select(MailAccount))).all()

    if not accounts:
        await ms.answer(
            "У вас ещё нет почтовых аккаунтов.\n"
            "Чтобы добавить почту, отправьте /mail_add"
        )
        return

    text = "\n\n".join(
        f"{'🟢' if mail.is_active else '🔴'} {mail.name}\n"
        f"📧 {mail.email}\n"
        f"🌐 {mail.host}"
        for mail in accounts
    )

    await ms.answer(f"Ваши почтовые аккаунты:\n\n{text}")
