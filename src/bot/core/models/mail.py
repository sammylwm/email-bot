from sqlalchemy import BigInteger, ForeignKey, LargeBinary, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from bot.core.models.base import Base


class MailAccount(Base):
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    email: Mapped[str] = mapped_column(unique=True)
    password: Mapped[bytes] = mapped_column(LargeBinary)
    host: Mapped[str]
    port: Mapped[int] = mapped_column(default=993)
    is_active: Mapped[bool] = mapped_column(default=True)
    uid_validity: Mapped[int | None] = mapped_column(BigInteger)
    last_uid: Mapped[int] = mapped_column(BigInteger, server_default="0")


class BlockedSender(Base):
    __table_args__ = (UniqueConstraint("account_id", "sender"),)

    account_id: Mapped[int] = mapped_column(
        ForeignKey("mailaccounts.id", ondelete="CASCADE")
    )
    sender: Mapped[str]
