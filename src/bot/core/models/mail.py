from sqlalchemy import LargeBinary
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
