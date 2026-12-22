from urllib.parse import urlsplit

from aiogram import Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aioimaplib import AioImapException
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bot.core.mail.client import MailActionError, MailClient
from bot.core.mail.content import Letter
from bot.core.mail.view import MailAction, menu, render_mail
from bot.core.models import BlockedSender, MailAccount
from bot.settings import settings

router = Router()


def confirmation(ref: MailAction, letter: Letter) -> tuple[str, InlineKeyboardMarkup]:
    if ref.action == "trash":
        prompt = "Переместить письмо в корзину?"
        button = ref.button("В корзину", "delete", "danger")
    elif ref.action == "block":
        if not letter.address:
            raise MailActionError("Не удалось определить адрес отправителя.")
        prompt = f"Отключить уведомления от {letter.address} в этом ящике?"
        button = ref.button("Заблокировать", "mute", "danger")
    elif letter.unsubscribe_url:
        host = urlsplit(letter.unsubscribe_url).hostname
        prompt = f"Для отписки откройте ссылку из письма. Проверьте сайт: {host}"
        button = InlineKeyboardButton(
            text="Перейти к отписке ↗", url=letter.unsubscribe_url
        )
    elif letter.unsubscribe_email:
        raise MailActionError(
            f"Для отписки отправьте письмо на {letter.unsubscribe_email}"
        )
    else:
        raise MailActionError(
            "В письме нет ссылки для отписки в заголовке List-Unsubscribe."
        )
    return prompt, InlineKeyboardMarkup(
        inline_keyboard=[[button], [ref.button("Назад", "view")]]
    )


async def update_mail(message: Message, ref: MailAction, session: AsyncSession) -> None:
    account = await session.get(MailAccount, ref.account)
    if account is None or account.uid_validity != ref.validity:
        raise MailActionError("Ящик изменился или удалён. Эта кнопка устарела.")
    inbox = account.email
    cipher = Fernet(settings.app.mail_key.get_secret_value())
    client = MailClient(
        account.host, inbox, cipher.decrypt(account.password).decode(), account.port
    )
    await session.rollback()
    status = ""
    async with client:
        await client.select()
        if client.uid_validity != ref.validity:
            raise MailActionError(
                "Изменились идентификаторы писем. Эта кнопка устарела."
            )
        raw = await client.fetch_message(ref.uid, expanded=ref.page > 0)
        if raw is None:
            raise MailActionError("Письма уже нет во входящих.")
        letter = Letter.parse(raw)
        if ref.action == "seen":
            await client.mark_seen(ref.uid)
            ref.seen = True
        elif ref.action in {"archive", "delete"}:
            trash = ref.action == "delete"
            await client.move_message(ref.uid, trash=trash)
            status = "В корзине" if trash else "В архиве"

    if ref.action in {"block", "trash", "unsubscribe"}:
        prompt, keyboard = confirmation(ref, letter)
        rich, _ = render_mail(inbox, letter, ref, status=prompt)
        await message.edit_text(rich_message=rich, reply_markup=keyboard)
        return

    filters = (
        BlockedSender.account_id == ref.account,
        BlockedSender.sender == letter.address,
    )
    if ref.action in {"mute", "unblock"}:
        if not letter.address:
            raise MailActionError("Не удалось определить адрес отправителя.")
        blocked = ref.action == "mute"
        if blocked:
            await session.execute(
                insert(BlockedSender)
                .values(account_id=ref.account, sender=letter.address)
                .on_conflict_do_nothing()
            )
        else:
            await session.execute(delete(BlockedSender).where(*filters))
        await session.commit()
    else:
        blocked = (
            await session.scalar(select(BlockedSender.id).where(*filters)) is not None
        )
    rich, markup = render_mail(inbox, letter, ref, blocked=blocked, status=status)
    await message.edit_text(rich_message=rich, reply_markup=markup)


@router.callback_query(MailAction.filter())
async def mail_action(
    query: CallbackQuery, callback_data: MailAction, session: AsyncSession
) -> None:
    message = query.message
    if (
        not isinstance(message, Message)
        or message.chat.type != ChatType.PRIVATE
        or query.from_user.id != settings.app.owner_id
        or message.chat.id != settings.app.owner_id
    ):
        await query.answer("Нет доступа", show_alert=True)
        return
    if not message.reply_markup or not any(
        button.callback_data == query.data
        for row in message.reply_markup.inline_keyboard
        for button in row
    ):
        await query.answer("Кнопка устарела", show_alert=True)
        return
    if callback_data.action == "seen" and callback_data.seen:
        await query.answer("Уже отмечено прочитанным")
        return
    await query.answer()
    try:
        action = callback_data.action
        if action in {"more", "more_b", "back", "back_b"}:
            rows = menu(
                callback_data,
                blocked=action.endswith("_b"),
                more=action.startswith("more"),
            )
            navigation = message.reply_markup.inline_keyboard[:-2]
            await message.edit_reply_markup(
                reply_markup=InlineKeyboardMarkup(inline_keyboard=navigation + rows)
            )
            return
        await update_mail(message, callback_data, session)
    except MailActionError as error:
        await message.answer(str(error))
    except InvalidToken:
        await message.answer("Не удалось расшифровать пароль ящика.")
    except (OSError, AioImapException, ValueError):
        await message.answer(
            "Не удалось выполнить действие через IMAP. Проверьте подключение и настройки ящика."
        )
    except TelegramBadRequest as error:
        if "message is not modified" not in error.message:
            await message.answer(
                "Не удалось обновить карточку. Проверьте состояние письма в почтовом клиенте."
            )
