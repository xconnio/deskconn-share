import enum

from sqlalchemy import UUID, BigInteger, Boolean, DateTime, Enum, ForeignKey, Integer, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import declarative_base, mapped_column, relationship

from deskconn_share import helpers

# All tables belong to deskconn-account-service, which migrates them. Mapped here with only the
# columns this service uses; it only writes shares.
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
    """deskconn.shares. Created and migrated by deskconn-account-service; we read and write rows."""

    __tablename__ = "shares"
    __table_args__ = {"schema": ACCOUNT_SCHEMA}

    id = mapped_column(Text, primary_key=True)
    kind = mapped_column(Enum(ShareKind, name="share_kind", schema=ACCOUNT_SCHEMA, create_type=False), nullable=False)
    name = mapped_column(Text, nullable=False)
    size = mapped_column(BigInteger)
    # sha256 of the token in a public share's link. The link itself never reaches us.
    auth_token_hash = mapped_column(Text)
    # Lowercased emails of the users the share is for. Empty: a public share.
    recipients = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    not_before = mapped_column(DateTime(timezone=True))
    not_after = mapped_column(DateTime(timezone=True), nullable=False)
    # None: unlimited.
    max_downloads = mapped_column(Integer)
    downloads = mapped_column(Integer, nullable=False, server_default="0")
    revoked_at = mapped_column(DateTime(timezone=True))
    created_at = mapped_column(DateTime(timezone=True), nullable=False, default=helpers.utcnow)

    owner_id = mapped_column(UUID(as_uuid=True), ForeignKey(f"{ACCOUNT_SCHEMA}.users.id"), nullable=False)
    desktop_id = mapped_column(UUID(as_uuid=True), ForeignKey(f"{ACCOUNT_SCHEMA}.desktops.id"), nullable=False)

    owner = relationship(User)
    desktop = relationship(Desktop)
