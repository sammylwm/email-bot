import re
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from email import policy
from email.errors import MessageError
from email.message import MIMEPart
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlsplit


@dataclass
class Attachment:
    name: str
    data: bytes = field(repr=False)


def read_attachments(message: MIMEPart) -> list[Attachment]:
    files = []
    related = message.get_content_type() == "multipart/related"
    for part in message.iter_parts():
        if (
            related
            and part.get_content_maintype() == "image"
            and (part["Content-ID"] or part["Content-Location"])
        ):
            continue
        name = part.get_filename()
        if part.is_attachment() or (
            name
            and part.get_content_disposition() != "inline"
            and not part["Content-ID"]
        ):
            if part.get_content_type() == "message/rfc822":
                nested = next(part.iter_parts(), None)
                if nested is None:
                    continue
                data = nested.as_bytes(policy=policy.SMTP)
                name = name or "message.eml"
            else:
                data = part.get_payload(decode=True)
            if isinstance(data, bytes):
                filename = clean(
                    (name or "").replace("\\", "/").split("/")[-1]
                ).replace("\n", "")[:255]
                files.append(Attachment(filename or "attachment", data))
        elif part.get_content_maintype() == "multipart":
            files.extend(read_attachments(part))
    return files


@dataclass
class Link:
    start: int
    end: int
    url: str


def web_url(value: str) -> bool:
    if len(value) > 2048 or re.search(r"[\s\\]", value) or clean(value) != value:
        return False
    try:
        url = urlsplit(value)
        return (
            url.scheme in {"http", "https"}
            and bool(url.hostname)
            and url.username is None
            and url.port != 0
        )
    except ValueError:
        return False


class PlainText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.urls: list[str] = []
        self.anchor: int | None = None
        self.hidden = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"style", "script", "head"}:
            self.hidden = True
        if self.hidden:
            return
        if tag == "a":
            self.handle_endtag("a")
            href = (dict(attrs).get("href") or "").strip()
            if web_url(href):
                self.urls.append(href)
                self.parts.append("\0")
                self.anchor = len(self.parts)
        if tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3"}:
            self.parts.append("\n" if tag == "br" else "\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"style", "script", "head"}:
            self.hidden = False
        if tag == "a" and self.anchor is not None:
            label = " ".join("".join(self.parts[self.anchor :]).split())
            self.parts[self.anchor :] = [label or self.urls[-1], "\0"]
            self.anchor = None

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data.replace("\0", ""))

    def extract(self) -> tuple[str, list[Link]]:
        self.close()
        self.handle_endtag("a")
        parts = normalize("".join(self.parts)).split("\0")
        links = []
        offset = 0
        for index, part in enumerate(parts):
            if index % 2:
                links.append(Link(offset, offset + len(part), self.urls[index // 2]))
            offset += len(part)
        return "".join(parts), links


def normalize(text: str) -> str:
    lines = (" ".join(line.split()) for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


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
    attachments: list[Attachment] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    unsubscribe_url: str = ""
    unsubscribe_email: str = ""

    @classmethod
    def parse(cls, raw: bytes, *, attachments: bool = False) -> "Letter":
        letter = cls()
        try:
            message = BytesParser(policy=policy.default).parsebytes(raw)
            if attachments:
                letter.attachments = read_attachments(message)
            letter.subject = (
                clean(str(message.get("Subject", "")))[:350] or letter.subject
            )
            letter.sender = clean(str(message.get("From", "")))[:400] or letter.sender
            letter.sent = sent_date(str(message.get("Date", "")))
            address = parseaddr(letter.sender)[1]
            if re.fullmatch(r"[^@\s]+@[^@\s]+", address):
                letter.address = address.casefold()
            body = message.get_body(preferencelist=("html", "plain"))
            if body is not None:
                text = clean(body.get_content())
                links = []
                if body.get_content_type() == "text/html":
                    parser = PlainText()
                    parser.feed(text)
                    body_text, links = parser.extract()
                    if not body_text:
                        plain = message.get_body(preferencelist=("plain",))
                        if plain is not None:
                            body_text = normalize(clean(plain.get_content()))
                else:
                    body_text = normalize(text)
                letter.forwarded, letter.body = split_forward(body_text)
                offset = len(body_text) - len(letter.body)
                letter.links = [
                    Link(link.start - offset, link.end - offset, link.url)
                    for link in links
                    if link.start >= offset
                ]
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
