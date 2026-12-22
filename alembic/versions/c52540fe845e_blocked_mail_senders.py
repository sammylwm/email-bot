"""Blocked mail senders."""

import sqlalchemy as sa
from alembic import op

revision = "c52540fe845e"
down_revision = "0c926fbbcf28"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "blockedsenders",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("mailaccounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sender", sa.String(), nullable=False),
        sa.UniqueConstraint("account_id", "sender"),
    )


def downgrade() -> None:
    op.drop_table("blockedsenders")
