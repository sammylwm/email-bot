import re
from email.utils import parseaddr

from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputRichBlockDetails,
    InputRichBlockDivider,
    InputRichBlockFooter,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockUnion,
    InputRichMessage,
    RichTextBold,
    RichTextUnion,
    RichTextUrl,
)
from pydantic import NonNegativeInt, PositiveInt

from bot.core.mail.content import Letter, Link

PAGE_SIZE = 2800


class MailAction(CallbackData, prefix="mail"):
    account: PositiveInt
    validity: PositiveInt
    uid: PositiveInt
    action: str = "view"
    page: NonNegativeInt = 0
    seen: bool = False

    def button(
        self, text: str, action: str, style: str | None = None, page: int | None = None
    ) -> InlineKeyboardButton:
        data = self.model_copy(
            update={"action": action, "page": self.page if page is None else page}
        )
        return InlineKeyboardButton(text=text, callback_data=data.pack(), style=style)


def headers(inbox: str, letter: Letter) -> list[InputRichBlockUnion]:
    original = letter.forwarded
    subject = letter.subject
    if original:
        subject = (
            re.sub(r"^(?:fwd?|пересылка):\s*", "", subject, flags=re.IGNORECASE)
            or subject
        )
    name = parseaddr(letter.sender)[0] or letter.sender
    sender: list[RichTextUnion] = [RichTextBold(text=name)]
    if letter.address and name.casefold() != letter.address:
        sender.append(f"  ‹{letter.address}›")
    blocks: list[InputRichBlockUnion] = [
        InputRichBlockSectionHeading(size=3, text=subject),
        InputRichBlockParagraph(text=["Отправитель  ", *sender]),
        InputRichBlockFooter(text="  ·  ".join(filter(None, (letter.sent, inbox)))),
        InputRichBlockDivider(),
    ]
    if original:
        if original.note:
            blocks.append(InputRichBlockParagraph(text=original.note[:1000]))
        author = parseaddr(original.sender)[0] or original.sender
        details: list[InputRichBlockUnion] = [
            InputRichBlockParagraph(
                text=[RichTextBold(text="От  "), original.sender[:400]]
            )
        ]
        if original.recipient:
            details.append(
                InputRichBlockParagraph(
                    text=[RichTextBold(text="Кому  "), original.recipient[:400]]
                )
            )
        if original.subject and original.subject != subject:
            details.append(
                InputRichBlockParagraph(
                    text=[RichTextBold(text="Тема  "), original.subject[:350]]
                )
            )
        blocks.append(
            InputRichBlockDetails(
                summary=["↪  Оригинал от ", RichTextBold(text=author[:200])],
                blocks=details,
            )
        )
        if original.date:
            blocks.append(InputRichBlockFooter(text=original.date[:100]))
    return blocks


def menu(
    ref: MailAction, *, blocked: bool, more: bool
) -> list[list[InlineKeyboardButton]]:
    button = ref.button
    if more:
        return [
            [
                button("Отписаться", "unsubscribe"),
                button(
                    "Разблокировать" if blocked else "Заблокировать",
                    "unblock" if blocked else "block",
                ),
            ],
            [
                button("‹ Назад", "back_b" if blocked else "back"),
                button("В корзину", "trash", "danger"),
            ],
        ]
    return [
        [
            button(
                "Свернуть" if ref.page else "Раскрыть",
                "view",
                "primary",
                page=0 if ref.page else 1,
            ),
            button("✓ Прочитано", "seen", "success" if not ref.seen else None),
        ],
        [
            button("В архив", "archive"),
            button("Ещё  ⋯", "more_b" if blocked else "more"),
        ],
    ]


def linked_text(text: str, offset: int, links: list[Link]) -> RichTextUnion:
    parts: list[RichTextUnion] = []
    cursor = 0
    for link in links:
        if link.start >= offset + len(text):
            break
        if link.end <= offset:
            continue
        start = max(link.start - offset, 0)
        end = min(link.end - offset, len(text))
        if cursor < start:
            parts.append(text[cursor:start])
        parts.append(RichTextUrl(text=text[start:end], url=link.url))
        cursor = end
    if not parts:
        return text
    if cursor < len(text):
        parts.append(text[cursor:])
    return parts


def render_mail(
    inbox: str,
    letter: Letter,
    ref: MailAction,
    *,
    blocked: bool = False,
    status: str = "",
) -> tuple[InputRichMessage, InlineKeyboardMarkup | None]:
    body = letter.body or "В письме нет доступного текста."
    pages = (len(body) + PAGE_SIZE - 1) // PAGE_SIZE
    start = 0
    if ref.page:
        start = (ref.page - 1) * PAGE_SIZE
        text = body[start : start + PAGE_SIZE]
    elif len(body) > 350:
        text = re.sub(r"\s+\S{1,32}$", "", body[:350]).rstrip() + "…"
    else:
        text = body

    blocks = headers(inbox, letter)
    for paragraph in text.split("\n\n", 12):
        if paragraph.strip():
            blocks.append(
                InputRichBlockParagraph(
                    text=linked_text(paragraph, start, letter.links)
                )
            )
        start += len(paragraph) + 2
    labels = []
    if ref.seen:
        labels.append("✓ Прочитано")
    if blocked:
        labels.append("Уведомления отключены")
    if ref.page and pages > 1:
        labels.append(f"{ref.page} / {pages}")
    if status:
        blocks.extend(
            [
                InputRichBlockDivider(),
                InputRichBlockParagraph(text=RichTextBold(text=status)),
            ]
        )
    elif labels:
        blocks.append(InputRichBlockFooter(text="  ·  ".join(labels)))
    rich = InputRichMessage(blocks=blocks)
    if status:
        return rich, None

    rows = menu(ref, blocked=blocked, more=False)
    if ref.page and pages > 1:
        navigation = []
        if ref.page > 1:
            navigation.append(ref.button("‹ Назад", "view", page=ref.page - 1))
        if ref.page < pages:
            navigation.append(ref.button("Далее ›", "view", page=ref.page + 1))
        rows.insert(0, navigation)
    return rich, InlineKeyboardMarkup(inline_keyboard=rows)
