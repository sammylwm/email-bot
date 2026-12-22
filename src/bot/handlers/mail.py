from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.core.mail.manager import MailManager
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


@router.message(Command("mail_stop"))
async def mail_stop(
    ms: Message,
    command: CommandObject,
    session: AsyncSession,
    mail_manager: MailManager,
) -> None:
    """Остановить прослушивание
    /mail_stop user@example.com
    """
    await change_account(ms, command, session, mail_manager)


@router.message(Command("mail_restart"))
async def mail_restart(
    ms: Message,
    command: CommandObject,
    session: AsyncSession,
    mail_manager: MailManager,
) -> None:
    """Возобновить прослушивание
    /mail_restart user@example.com
    """
    await change_account(ms, command, session, mail_manager)


@router.message(Command("mail_delete"))
async def mail_delete(
    ms: Message,
    command: CommandObject,
    session: AsyncSession,
    mail_manager: MailManager,
) -> None:
    """Удалить аккаунт из бота
    /mail_delete user@example.com
    """
    await change_account(ms, command, session, mail_manager)


async def change_account(
    ms: Message,
    command: CommandObject,
    session: AsyncSession,
    mail_manager: MailManager,
) -> None:
    if not command.args:
        await ms.answer(
            f"Укажите адрес почты, например /{command.command} user@example.com"
        )
        return
    account = await session.scalar(
        select(MailAccount).where(MailAccount.email == command.args.strip())
    )
    if account is None:
        await ms.answer("Аккаунт не найден.")
        return
    account_id = account.id
    if command.command == "mail_delete":
        await session.delete(account)
        reply = "Аккаунт удалён из бота."
    else:
        account.is_active = command.command == "mail_restart"
        reply = (
            "Прослушивание запущено."
            if account.is_active
            else "Прослушивание остановлено."
        )
    await session.commit()
    if command.command == "mail_restart":
        await mail_manager.restart(account_id)
    else:
        await mail_manager.remove(account_id)
    await ms.answer(reply)
