import asyncio

from sqlalchemy.ext.asyncio import AsyncSession
from xconn import Component
from xconn.exception import ApplicationError
from xconn.types import CallDetails, Depends, Result

from deskconn_share import backend, helpers, models, schemas, uris
from deskconn_share.database import AsyncSessionLocal, get_database

component = Component()


async def verified_user(db: AsyncSession, authid: str | None) -> models.User:
    user = await backend.get_user_by_email(db, authid) if authid else None
    if user is None:
        raise ApplicationError(uris.ERROR_USER_NOT_FOUND, f"User with authid '{authid}' not found")
    if not user.is_verified:
        raise ApplicationError(uris.ERROR_USER_NOT_VERIFIED, f"User with authid '{authid}' is not verified")
    return user


def machine_authid(details: CallDetails) -> str:
    """The caller's machine authid, when the caller is a machine's daemon."""
    role = details.authrole or ""
    if not role.startswith(helpers.ROLE_DESKTOP_PREFIX) or role.removeprefix(helpers.ROLE_DESKTOP_PREFIX) != (
        details.authid
    ):
        raise ApplicationError(uris.ERROR_NOT_AUTHORIZED, "Only a machine's daemon may call this")
    return details.authid


async def machine_share(db: AsyncSession, share_id: str, details: CallDetails) -> models.Share:
    """The share, locked, when the caller is the daemon of the machine that serves it."""
    authid = machine_authid(details)
    share = await backend.get_share(db, share_id, for_update=True)
    if share is None or share.desktop.authid != authid:
        raise ApplicationError(uris.ERROR_SHARE_NOT_FOUND, f"Share '{share_id}' not found")
    return share


async def machine_online(machine_authid: str) -> bool | None:
    # The daemon holds its machine's own role on com.deskconn while it is connected.
    try:
        reply = await (
            component.session.call("wamp.session.count").args([helpers.ROLE_DESKTOP_PREFIX + machine_authid]).execute()
        )
        return reply.args[0] > 0
    except Exception:
        return None


@component.register("com.deskconn.share.create", response_model=schemas.ShareGet, allowed_roles=[helpers.ROLE_USER])
async def create(rs: schemas.ShareCreate, details: CallDetails, db: AsyncSession = Depends(get_database)):
    user = await verified_user(db, details.authid)

    desktop = await backend.get_desktop_by_authid(db, rs.desktop_authid)
    if desktop is None:
        raise ApplicationError(uris.ERROR_DESKTOP_NOT_FOUND, f"Desktop '{rs.desktop_authid}' not found")
    if not await backend.can_share(db, desktop.id, user.id):
        raise ApplicationError(uris.ERROR_NOT_AUTHORIZED, "Only the machine's owner and admins may share its files")

    now = helpers.utcnow()
    not_after = rs.not_after or (rs.not_before or now) + helpers.DEFAULT_TTL
    if not_after <= max(now, rs.not_before or now):
        raise ApplicationError(uris.ERROR_INVALID_ARGUMENT, "not_after must be later than now and not_before")

    recipients = sorted({str(email).lower() for email in rs.recipients})
    if bool(recipients) == (rs.auth_token_hash is not None):
        raise ApplicationError(
            uris.ERROR_INVALID_ARGUMENT, "Give auth_token_hash for a public share, or recipients for named users"
        )

    # ponytail: concurrent creates can pass the cap together by a few; a per-user lock if that matters.
    if await backend.count_active_shares(db, user.id, now) >= helpers.MAX_ACTIVE_SHARES:
        raise ApplicationError(uris.ERROR_SHARE_LIMIT, f"At most {helpers.MAX_ACTIVE_SHARES} active shares per user")

    if await backend.share_exists(db, rs.id):
        raise ApplicationError(uris.ERROR_SHARE_EXISTS, f"Share '{rs.id}' already exists")

    max_downloads = rs.max_downloads
    if max_downloads is None and rs.kind == models.ShareKind.secret:
        max_downloads = 1

    share = await backend.create_share(
        db,
        models.Share(
            id=rs.id,
            kind=rs.kind,
            name=rs.name,
            size=rs.size,
            auth_token_hash=rs.auth_token_hash,
            recipients=recipients,
            not_before=rs.not_before,
            not_after=not_after,
            max_downloads=max_downloads,
            owner_id=user.id,
            desktop_id=desktop.id,
        ),
    )

    return schemas.share_get(share, helpers.share_status(share, now))


_purging = False


async def purge_forever():
    """Deletes old expired and revoked shares every PURGE_EVERY. Started once, on the first connect."""
    global _purging
    if _purging:  # the startup handler runs again on every reconnect
        return
    _purging = True
    while True:
        try:
            async with AsyncSessionLocal() as db:
                await backend.purge_shares(db, helpers.utcnow() - helpers.PURGE_AFTER)
        except Exception as e:
            print(f"share purge failed: {e}")
        await asyncio.sleep(helpers.PURGE_EVERY.total_seconds())


@component.register("com.deskconn.share.list", response_model=schemas.ShareGet, allowed_roles=[helpers.ROLE_USER])
async def list_shares(details: CallDetails, db: AsyncSession = Depends(get_database)):
    user = await verified_user(db, details.authid)
    now = helpers.utcnow()
    sharing = await backend.sharing_desktop_ids(db, user.id)
    return [
        schemas.share_get(share, helpers.share_status(share, now, share.desktop_id in sharing))
        for share in await backend.list_owned_shares(db, user.id)
    ]


@component.register("com.deskconn.share.received", response_model=schemas.ShareInfo, allowed_roles=[helpers.ROLE_USER])
async def received(details: CallDetails, db: AsyncSession = Depends(get_database)):
    user = await verified_user(db, details.authid)
    now = helpers.utcnow()
    # Online isn't checked here: a list would ask the router once per share.
    return [
        schemas.share_info(share, helpers.share_status(share, now, owner_can_share), None)
        for share, owner_can_share in await backend.list_received_shares(db, user.email.lower())
    ]


@component.register("com.deskconn.share.revoke", allowed_roles=[helpers.ROLE_USER])
async def revoke(share_id: str, details: CallDetails, db: AsyncSession = Depends(get_database)):
    user = await verified_user(db, details.authid)
    share = await backend.get_share(db, share_id, for_update=True)
    if share is None or share.owner_id != user.id:
        raise ApplicationError(uris.ERROR_SHARE_NOT_FOUND, f"Share '{share_id}' not found")

    if share.revoked_at is None:
        share.revoked_at = helpers.utcnow()
        await db.commit()

    # Sent again on a repeated revoke too, for a daemon that missed it.
    await (
        component.session.publish(helpers.TOPIC_SHARE_REVOKE.format(machine_id=share.desktop.authid))
        .args(share.id)
        .options(acknowledge=True)
        .execute()
    )


@component.register(
    "com.deskconn.share.info",
    response_model=schemas.ShareInfo,
    allowed_roles=[helpers.ROLE_USER, helpers.ROLE_SHARE_GUEST],
)
async def info(share_id: str, details: CallDetails, db: AsyncSession = Depends(get_database)):
    share = await backend.get_share(db, share_id)
    not_found = ApplicationError(uris.ERROR_SHARE_NOT_FOUND, f"Share '{share_id}' not found")
    if share is None:
        raise not_found

    if details.authrole == helpers.ROLE_SHARE_GUEST:
        # A ticket login for this share, so it holds the link.
        if details.authid != share.id:
            raise not_found
    else:
        user = await verified_user(db, details.authid)
        # Without the link, only the owner and the named recipients may look a share up.
        if user.id != share.owner_id and user.email.lower() not in share.recipients:
            raise not_found

    owner_can_share = await backend.can_share(db, share.desktop_id, share.owner_id)
    status = helpers.share_status(share, helpers.utcnow(), owner_can_share)
    return schemas.share_info(share, status, await machine_online(share.desktop.authid))


@component.register("com.deskconn.share.verify", allowed_roles=[helpers.ROLE_ROUTER])
async def verify(authid: str, ticket: str, realm: str, db: AsyncSession = Depends(get_database)):
    """Ticket login for public link holders: authid is the share id, the ticket comes from the link.

    Only public shares have a ticket: named users log in as themselves.
    """
    # ponytail: one primary-key lookup per attempt, unthrottled here. Tickets can't be guessed;
    # flooding is for the router's edge to limit, per client address.
    share = await backend.get_share(db, authid)
    if (
        share is None
        or share.auth_token_hash is None
        or not helpers.ticket_matches(ticket, share.auth_token_hash)
        # On com.deskconn a revoked share still logs in, so share.info can say it was revoked.
        or (realm != helpers.CLOUD_REALM and (realm != share.desktop.realm or share.revoked_at is not None))
    ):
        raise ApplicationError(uris.ERROR_AUTHENTICATION_FAILED, "Invalid share ticket")

    return Result(args=[{"authid": share.id, "authrole": helpers.ROLE_SHARE_GUEST}])


@component.register("com.deskconn.share.authorize")
async def authorize(share_id: str, recipient: str, details: CallDetails, db: AsyncSession = Depends(get_database)):
    """The daemon asks before a download starts. Counts the download if it may start.

    recipient is the downloader's authid on the machine realm: the share id for a ticket
    login, otherwise the user's email. For named recipients, returns the keys the recipient
    can log in with: the daemon checks their key exchange signature against them.
    """
    share = await machine_share(db, share_id, details)

    now = helpers.utcnow()
    owner_can_share = await backend.can_share(db, share.desktop_id, share.owner_id)
    status = helpers.share_status(share, now, owner_can_share)
    if status != helpers.STATUS_AVAILABLE:
        raise ApplicationError(helpers.STATUS_ERRORS[status], f"Share '{share_id}' is {status}")

    allowed = recipient.lower() in share.recipients if share.recipients else recipient == share.id
    if not allowed:
        raise ApplicationError(uris.ERROR_NOT_AUTHORIZED, f"'{recipient}' may not download share '{share_id}'")

    keys = await backend.get_user_public_keys(db, recipient.lower(), now) if share.recipients else []

    # Counted at the start, under the row lock, so concurrent downloads can't pass a limit.
    share.downloads += 1
    await db.commit()
    return Result(args=[{"recipient_keys": keys}])


@component.register("com.deskconn.share.release")
async def release(share_id: str, details: CallDetails, db: AsyncSession = Depends(get_database)):
    """The daemon gives back the download share.authorize counted, when the transfer failed."""
    share = await machine_share(db, share_id, details)
    if share.downloads > 0:
        share.downloads -= 1
        await db.commit()


@component.register("com.deskconn.share.sync")
async def sync(details: CallDetails, db: AsyncSession = Depends(get_database)):
    """The calling machine's shares that can still be downloaded, now or later.

    The daemon calls it when it connects, to drop shares revoked or expired while it was away.
    """
    desktop = await backend.get_desktop_by_authid(db, machine_authid(details))
    if desktop is None:
        return Result(args=[[]])

    now = helpers.utcnow()
    active = ("available", "not_yet")
    shares = await backend.list_machine_shares(db, desktop.id, now)
    return Result(args=[[share.id for share, can in shares if helpers.share_status(share, now, can) in active]])
