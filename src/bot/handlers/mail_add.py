import re

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message
from cryptography.fernet import Fernet
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bot.core.mail.manager import MailManager
from bot.core.models import MailAccount
from bot.settings import settings

router = Router()


class MailAdd(StatesGroup):
    imap = State()
    email = State()
    password = State()


@router.message(Command("mail_add"))
async def mail_add(ms: Message, state: FSMContext) -> None:
    """Добавить почтовый аккаунт
    Введите IMAP-сервер, почту и пароль приложения. Для отмены отправьте /cancel.
    """
    await state.clear()
    try:
        Fernet(settings.app.mail_key.get_secret_value())
    except ValueError:
        await ms.answer("Для добавления почты настройте APP__APP__MAIL_KEY.")
        return
    await state.set_state(MailAdd.imap)
    await ms.answer("Введите IMAP-сервер, например imap.gmail.com. Для отмены /cancel.")


@router.message(StateFilter(MailAdd), Command("cancel"))
async def cancel(ms: Message, state: FSMContext) -> None:
    """Отменить добавление почты"""
    await state.clear()
    await ms.answer("Добавление почты отменено.")


@router.message(MailAdd.imap)
async def receive_imap(ms: Message, state: FSMContext) -> None:
    host = (ms.text or "").strip().lower()
    if (
        len(host) > 253
        or "." not in host
        or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        )
    ):
        await ms.answer(
            "Введите имя IMAP-сервера без протокола и порта, например imap.gmail.com."
        )
        return
    await state.update_data(host=host)
    await state.set_state(MailAdd.email)
    await ms.answer("Введите адрес электронной почты.")


@router.message(MailAdd.email)
async def receive_email(ms: Message, state: FSMContext) -> None:
    email = (ms.text or "").strip()
    if not re.fullmatch(r"[^\s@/]+@[^\s@/]+\.[^\s@/.]+", email):
        await ms.answer("Введите адрес в формате user@example.com.")
        return
    await state.update_data(email=email)
    await state.set_state(MailAdd.password)
    await ms.answer(
        "Отправьте пароль приложения для IMAP. Я удалю сообщение с паролем."
    )


@router.message(MailAdd.password)
async def receive_password(
    ms: Message, state: FSMContext, session: AsyncSession, mail_manager: MailManager
) -> None:
    if not ms.text or not ms.text.strip() or ms.text.startswith("/"):
        await ms.answer(
            "Отправьте пароль приложения текстом или отмените через /cancel."
        )
        return
    try:
        await ms.delete()
    except TelegramAPIError:
        await ms.answer("Не удалось удалить сообщение с паролем. Удалите его вручную.")

    data = await state.get_data()
    await state.clear()
    cipher = Fernet(settings.app.mail_key.get_secret_value())
    statement = (
        insert(MailAccount)
        .values(
            host=data["host"],
            email=data["email"],
            name=data["email"].split("@")[0],
            password=cipher.encrypt(ms.text.encode()),
        )
        .on_conflict_do_nothing(index_elements=[MailAccount.email])
        .returning(MailAccount.id)
    )
    account_id = await session.scalar(statement)
    await session.commit()
    if account_id is not None:
        mail_manager.add(account_id)
    await ms.answer(
        "Почта добавлена." if account_id is not None else "Эта почта уже добавлена."
    )
