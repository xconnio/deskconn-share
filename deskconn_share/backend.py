from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, exists, func, or_, select, text, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from deskconn_share import helpers, models


async def get_user_by_email(db: AsyncSession, email: str) -> models.User | None:
    result = await db.execute(select(models.User).where(models.User.email == email))
    return result.scalar_one_or_none()


async def get_desktop_by_authid(db: AsyncSession, authid: str) -> models.Desktop | None:
    result = await db.execute(select(models.Desktop).where(models.Desktop.authid == authid))
    return result.scalar_one_or_none()


def _can_share(desktop_id, user_id):
    access = models.DesktopUserAccess
    return exists().where(
        access.desktop_id == desktop_id, access.user_id == user_id, access.role.in_(helpers.SHARING_ROLES)
    )


async def can_share(db: AsyncSession, desktop_id: UUID, user_id: UUID) -> bool:
    """Whether the user is the machine's owner or an admin: only they may share its files."""
    return bool((await db.execute(select(_can_share(desktop_id, user_id)))).scalar())


async def sharing_desktop_ids(db: AsyncSession, user_id: UUID) -> set[UUID]:
    access = models.DesktopUserAccess
    stmt = select(access.desktop_id).where(access.user_id == user_id, access.role.in_(helpers.SHARING_ROLES))
    return set((await db.execute(stmt)).scalars().all())


async def get_user_public_keys(db: AsyncSession, email: str, now: datetime) -> list[str]:
    """The CryptoSign keys a user can log in with: unexpired principals and devices."""
    user = select(models.User.id).where(models.User.email == email).scalar_subquery()
    stmt = union(
        select(models.Principal.public_key).where(models.Principal.user_id == user, models.Principal.expires_at > now),
        select(models.Device.public_key).where(models.Device.user_id == user),
    )
    return sorted((await db.execute(stmt)).scalars().all())


def _shares():
    return select(models.Share).options(
        joinedload(models.Share.owner, innerjoin=True), joinedload(models.Share.desktop, innerjoin=True)
    )


async def get_share(db: AsyncSession, share_id: str, for_update: bool = False) -> models.Share | None:
    stmt = _shares().where(models.Share.id == share_id)
    if for_update:
        stmt = stmt.with_for_update(of=models.Share)
    return (await db.execute(stmt)).scalar_one_or_none()


async def share_exists(db: AsyncSession, share_id: str) -> bool:
    return bool((await db.execute(select(exists().where(models.Share.id == share_id)))).scalar())


async def create_share(db: AsyncSession, share: models.Share) -> models.Share:
    db.add(share)
    await db.commit()
    return await get_share(db, share.id)


async def lock_user(db: AsyncSession, user_id: UUID) -> None:
    """Serializes a user's share creations until the transaction ends. An advisory lock: we may
    only read the account service's users table."""
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"share:{user_id}"})


async def emails_sent_since(db: AsyncSession, user_id: UUID, since: datetime) -> int:
    stmt = select(func.coalesce(func.sum(func.cardinality(models.Share.recipients)), 0)).where(
        models.Share.owner_id == user_id, models.Share.created_at >= since
    )
    return int((await db.execute(stmt)).scalar())


async def purge_shares(db: AsyncSession, before: datetime) -> None:
    """Deletes shares that expired or were revoked before `before`."""
    await db.execute(delete(models.Share).where(or_(models.Share.not_after < before, models.Share.revoked_at < before)))
    await db.commit()


async def list_owned_shares(db: AsyncSession, user_id: UUID) -> Sequence[models.Share]:
    stmt = _shares().where(models.Share.owner_id == user_id).order_by(models.Share.created_at.desc())
    return (await db.execute(stmt)).scalars().all()


async def list_received_shares(db: AsyncSession, email: str) -> Sequence[tuple[models.Share, bool]]:
    """Shares naming this email, not revoked, newest first, with whether their owner may still share."""
    stmt = (
        _shares()
        .add_columns(_can_share(models.Share.desktop_id, models.Share.owner_id))
        .where(models.Share.recipients.contains([email]), models.Share.revoked_at.is_(None))
        .order_by(models.Share.created_at.desc())
    )
    return (await db.execute(stmt)).all()


async def list_machine_shares(db: AsyncSession, desktop_id: UUID, now: datetime) -> Sequence[models.Share]:
    """A machine's shares that are neither revoked nor expired, with whether their owner may still share."""
    stmt = select(models.Share, _can_share(models.Share.desktop_id, models.Share.owner_id)).where(
        models.Share.desktop_id == desktop_id, models.Share.revoked_at.is_(None), models.Share.not_after > now
    )
    return (await db.execute(stmt)).all()
