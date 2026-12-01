"""create shares

Revision ID: 0001
Revises:
Create Date: 2026-12-01

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "shares",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Enum("file", "folder", "secret", name="share_kind", schema="share"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("auth_token_hash", sa.Text(), nullable=True),
        sa.Column("recipients", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("not_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("max_downloads", sa.Integer(), nullable=True),
        sa.Column("downloads", sa.Integer(), server_default="0", nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("desktop_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["deskconn.users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["desktop_id"], ["deskconn.desktops.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "(cardinality(recipients) = 0) = (auth_token_hash IS NOT NULL)", name="ck_shares_ticket_xor_recipients"
        ),
        schema="share",
    )
    op.create_index("ix_share_shares_owner_id", "shares", ["owner_id"], schema="share")
    op.create_index("ix_share_shares_desktop_id", "shares", ["desktop_id"], schema="share")
    # share.received looks shares up by recipient email.
    op.create_index("ix_share_shares_recipients", "shares", ["recipients"], schema="share", postgresql_using="gin")


def downgrade() -> None:
    op.drop_table("shares", schema="share")
    sa.Enum(name="share_kind", schema="share").drop(op.get_bind(), checkfirst=True)
