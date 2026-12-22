"""Track inbox UID validity and last UID."""

import sqlalchemy as sa
from alembic import op

revision = "0c926fbbcf28"
down_revision = "0f0b9d1a3cbf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("mailaccounts", sa.Column("uid_validity", sa.BigInteger()))
    op.add_column(
        "mailaccounts",
        sa.Column("last_uid", sa.BigInteger(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("mailaccounts", "last_uid")
    op.drop_column("mailaccounts", "uid_validity")
