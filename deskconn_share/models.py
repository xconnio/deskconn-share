import enum

from sqlalchemy import UUID, BigInteger, Boolean, CheckConstraint, DateTime, Enum, ForeignKey, Index, Integer, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import declarative_base, mapped_column, relationship

from deskconn_share import helpers

SHARE_SCHEMA = "share"
# Owned by deskconn-account-service. Mapped here read-only, with only the columns this service
# uses; its migrations never touch this schema.
ACCOUNT_SCHEMA = "deskconn"

Base = declarative_base()


class User(Base):
    __tablename__ = "users"
    __table_args__ = {"schema": ACCOUNT_SCHEMA}

    id = mapped_column(UUID(as_uuid=True), primary_key=True)
    email = mapped_column(Text, nullable=False)
    name = mapped_column(Text, nullable=False)
    is_verified = mapped_column(Boolean)


class Desktop(Base):
    __tablename__ = "desktops"
    __table_args__ = {"schema": ACCOUNT_SCHEMA}

    id = mapped_column(UUID(as_uuid=True), primary_key=True)
    authid = mapped_column(Text, nullable=False)
    name = mapped_column(Text, nullable=False)
    # The machine's CryptoSign key: recipients check the daemon's key exchange signature with it.
    public_key = mapped_column(Text, nullable=False)
    realm = mapped_column(Text, nullable=False)


class DesktopUserAccess(Base):
    __tablename__ = "desktop_user_access"
    __table_args__ = {"schema": ACCOUNT_SCHEMA}

    id = mapped_column(UUID(as_uuid=True), primary_key=True)
    desktop_id = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id = mapped_column(UUID(as_uuid=True), nullable=False)
    # owner, admin or member.
    role = mapped_column(
        Enum("owner", "admin", "member", name="desktop_access_role", schema=ACCOUNT_SCHEMA, create_type=False),
        nullable=False,
    )


class Principal(Base):
    __tablename__ = "principals"
    __table_args__ = {"schema": ACCOUNT_SCHEMA}

    id = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_key = mapped_column(Text, nullable=False)
    expires_at = mapped_column(DateTime(timezone=True), nullable=False)
    user_id = mapped_column(UUID(as_uuid=True), nullable=False)


class Device(Base):
    __tablename__ = "devices"
    __table_args__ = {"schema": ACCOUNT_SCHEMA}

    id = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_key = mapped_column(Text, nullable=False)
    user_id = mapped_column(UUID(as_uuid=True), nullable=False)


class ShareKind(str, enum.Enum):
    file = "file"
    folder = "folder"
    secret = "secret"


class Share(Base):
    __tablename__ = "shares"
    __table_args__ = (
        # share.received looks shares up by recipient email.
        Index("ix_share_shares_recipients", "recipients", postgresql_using="gin"),
        # A link secret (ticket) for shares to anyone with the link; none for named recipients.
        CheckConstraint(
            "(cardinality(recipients) = 0) = (auth_token_hash IS NOT NULL)", name="ck_shares_ticket_xor_recipients"
        ),
        {"schema": SHARE_SCHEMA},
    )

    # Random, chosen by the sharing client so it can build the link before calling share.create.
    id = mapped_column(Text, primary_key=True)
    kind = mapped_column(Enum(ShareKind, name="share_kind", schema=SHARE_SCHEMA), nullable=False)
    name = mapped_column(Text, nullable=False)
    size = mapped_column(BigInteger)
    # sha256 of the ticket derived from the link's secret, for shares to anyone with the link.
    # The secret itself never reaches us.
    auth_token_hash = mapped_column(Text)
    # Lowercased emails. Empty: anyone with the link.
    recipients = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    not_before = mapped_column(DateTime(timezone=True))
    not_after = mapped_column(DateTime(timezone=True), nullable=False)
    # None: unlimited.
    max_downloads = mapped_column(Integer)
    downloads = mapped_column(Integer, nullable=False, server_default="0")
    revoked_at = mapped_column(DateTime(timezone=True))
    created_at = mapped_column(DateTime(timezone=True), nullable=False, default=helpers.utcnow)

    owner_id = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{ACCOUNT_SCHEMA}.users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    desktop_id = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{ACCOUNT_SCHEMA}.desktops.id", ondelete="CASCADE"), nullable=False, index=True
    )

    owner = relationship(User)
    desktop = relationship(Desktop)
