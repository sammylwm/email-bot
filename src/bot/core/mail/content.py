import re
from dataclasses import dataclass
from datetime import timedelta, timezone
from email import policy
from email.errors import MessageError
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlsplit


class PlainText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"style", "script", "head"}:
            self.hidden = True
        if tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3"}:
            self.parts.append("\n" if tag == "br" else "\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"style", "script", "head"}:
            self.hidden = False

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def clean(text: str) -> str:
    return re.sub(
        r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", text
    ).strip()


@dataclass
class Forwarded:
    sender: str
    date: str = ""
    subject: str = ""
    recipient: str = ""
    note: str = ""


_FORWARD = re.compile(
    r"^-{3,}\s*(?:Forwarded message|Пересылаемое сообщение|Пересланное сообщение|Исходное сообщение)\s*-{3,}\s*",
    re.IGNORECASE | re.MULTILINE,
)
_FIELDS = {
    "от": "sender",
    "from": "sender",
    "дата": "date",
    "date": "date",
    "тема": "subject",
    "subject": "subject",
    "кому": "recipient",
    "to": "recipient",
}


def split_forward(text: str) -> tuple[Forwarded | None, str]:
    marker = _FORWARD.search(text)
    if not marker:
        return None, text
    lines = text[marker.end() :].splitlines()
    if lines:
        inline = re.fullmatch(
            r"((?:От|From): .{1,400}?) ((?:Дата|Date): .{1,100}?) "
            r"((?:Тема|Subject): .{1,350}?) ((?:Кому|To): [^<>]*<[^<>]+>)(?: (.*))?",
            lines[0],
            re.IGNORECASE,
        )
        if inline:
            lines = [*inline.groups(""), *lines[1:]]
    fields: dict[str, str] = {}
    consumed = 0
    for index, line in enumerate(lines[:8]):
        if not line:
            continue
        label, _, value = line.partition(":")
        field = _FIELDS.get(label.casefold())
        if not field or field in fields or not value.strip():
            break
        fields[field] = value.strip()
        consumed = index + 1
        if len(fields) == 4:
            break
    if "sender" not in fields or len(fields) < 2:
        return None, text
    original = Forwarded(**fields, note=text[: marker.start()].strip())
    return original, "\n".join(lines[consumed:]).strip()


def sent_date(value: str) -> str:
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            date = date.astimezone(timezone(timedelta(hours=3)))
    except (ValueError, TypeError, OverflowError):
        return ""
    month = (
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    )[date.month - 1]
    zone = " МСК" if date.tzinfo else ""
    return f"{date.day} {month} {date.year}  ·  {date:%H:%M}{zone}"


@dataclass
class Letter:
    subject: str = "Без темы"
    sender: str = "Неизвестный отправитель"
    address: str = ""
    sent: str = ""
    forwarded: Forwarded | None = None
    body: str = ""
    unsubscribe_url: str = ""
    unsubscribe_email: str = ""

    @classmethod
    def parse(cls, raw: bytes) -> "Letter":
        letter = cls()
        try:
            message = BytesParser(policy=policy.default).parsebytes(raw)
            letter.subject = (
                clean(str(message.get("Subject", "")))[:350] or letter.subject
            )
            letter.sender = clean(str(message.get("From", "")))[:400] or letter.sender
            letter.sent = sent_date(str(message.get("Date", "")))
            address = parseaddr(letter.sender)[1]
            if re.fullmatch(r"[^@\s]+@[^@\s]+", address):
                letter.address = address.casefold()
            body = message.get_body(preferencelist=("plain", "html"))
            if body is not None:
                text = body.get_content()
                if body.get_content_type() == "text/html":
                    parser = PlainText()
                    parser.feed(text)
                    text = "".join(parser.parts)
                lines = (" ".join(line.split()) for line in clean(text).splitlines())
                body_text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
                letter.forwarded, letter.body = split_forward(body_text)
            letter.read_unsubscribe(str(message.get("List-Unsubscribe", "")))
        except (
            MessageError,
            ValueError,
            LookupError,
            TypeError,
            RecursionError,
            AttributeError,
        ):
            return letter
        return letter

    def read_unsubscribe(self, header: str) -> None:
        for target in re.findall(r"<([^<>\s]+)>", header):
            if len(target) > 2048 or "\\" in target or clean(target) != target:
                continue
            url = urlsplit(target)
            if (
                url.scheme == "https"
                and url.hostname
                and url.username is None
                and target.isascii()
            ):
                self.unsubscribe_url = target
                return
            if url.scheme == "mailto" and re.fullmatch(
                r"[\w.+-]+@[\w.-]+", unquote(url.path)
            ):
                subject = parse_qs(url.query).get("subject", ["unsubscribe"])[0]
                self.unsubscribe_email = (
                    f"{unquote(url.path)}\nТема: {clean(subject)[:200]}"
                )
