from __future__ import annotations

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, PlainSerializer, StringConstraints

from deskconn_share import helpers, models

DateTimeStr = Annotated[AwareDatetime, PlainSerializer(lambda v: v.isoformat(), return_type=str)]
# 16 random bytes, base64url without padding.
ShareId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{22}$")]
Sha256Hex = Annotated[str, StringConstraints(to_lower=True, pattern=r"^[0-9a-f]{64}$")]


class ShareCreate(BaseModel):
    id: ShareId
    desktop_authid: str
    kind: models.ShareKind
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    size: int | None = Field(None, ge=0)
    # Named recipients log in to download, and are emailed the link. Without any, the share is
    # for anyone with the link, which carries a secret: auth_token_hash is required then.
    recipients: list[EmailStr] = Field(default_factory=list, max_length=50)
    auth_token_hash: Sha256Hex | None = None
    not_before: AwareDatetime | None = None
    # Defaults to 7 days after not_before, or after now.
    not_after: AwareDatetime | None = None
    # None: unlimited, except for secrets, which default to 1.
    max_downloads: int | None = Field(None, ge=1)


class ShareGet(BaseModel):
    """A share as its owner sees it."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    name: str
    size: int | None
    desktop_name: str
    recipients: list[str]
    # Only for named recipients: links to anyone-with-link shares carry a secret we never had.
    link: str | None
    not_before: DateTimeStr | None
    not_after: DateTimeStr
    max_downloads: int | None
    downloads: int
    status: str
    created_at: DateTimeStr
    revoked_at: DateTimeStr | None


class ShareInfo(BaseModel):
    """What a recipient sees before downloading."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    status: str
    kind: str
    name: str
    size: int | None
    sender_name: str
    sender_email: str
    # The machine realm to join for share.open, and the machine's key, which signs its side of
    # the key exchange for named recipients.
    realm: str
    machine_public_key: str
    # Whether the machine's daemon is connected; None when that couldn't be checked.
    online: bool | None
    link: str | None
    not_before: DateTimeStr | None
    not_after: DateTimeStr
    max_downloads: int | None
    downloads: int


def _link(share: models.Share) -> str | None:
    return helpers.share_link(share.id) if share.recipients else None


def share_get(share: models.Share, status: str) -> ShareGet:
    return ShareGet(
        id=share.id,
        kind=share.kind.value,
        name=share.name,
        size=share.size,
        desktop_name=share.desktop.name,
        recipients=list(share.recipients),
        link=_link(share),
        not_before=share.not_before,
        not_after=share.not_after,
        max_downloads=share.max_downloads,
        downloads=share.downloads,
        status=status,
        created_at=share.created_at,
        revoked_at=share.revoked_at,
    )


def share_info(share: models.Share, status: str, online: bool | None) -> ShareInfo:
    return ShareInfo(
        id=share.id,
        status=status,
        kind=share.kind.value,
        name=share.name,
        size=share.size,
        sender_name=share.owner.name,
        sender_email=share.owner.email,
        realm=share.desktop.realm,
        machine_public_key=share.desktop.public_key,
        online=online,
        link=_link(share),
        not_before=share.not_before,
        not_after=share.not_after,
        max_downloads=share.max_downloads,
        downloads=share.downloads,
    )
