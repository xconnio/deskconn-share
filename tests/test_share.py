import asyncio
import inspect
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from xconn._client.async_ import register_async
from xconn.exception import ApplicationError
from xconn.requests import RegisterRequest
from xconn.types import Invocation

from deskconn_share import api, helpers, models, uris
from main import app

NOW = helpers.utcnow()
SHARE_ID = "AAAAAAAAAAAAAAAAAAAAAA"
TICKET = "ticket-from-the-link"
MACHINE = "machine-1"
MACHINE_ROLE = helpers.ROLE_DESKTOP_PREFIX + MACHINE
AS_MACHINE = {"caller_authid": MACHINE, "caller_authrole": MACHINE_ROLE}
AS_ROUTER = {"caller_authrole": helpers.ROLE_ROUTER}


class RegistrationSession:
    def __init__(self):
        self.handlers = {}

    def register(self, uri, handler):
        return RegisterRequest(uri, handler, session=self)

    async def _execute_register(self, request):
        self.handlers[request.procedure] = request.handler


def make_share(**overrides):
    owner = SimpleNamespace(id=uuid.uuid4(), name="Owner", email="owner@example.com")
    desktop = SimpleNamespace(id=uuid.uuid4(), authid=MACHINE, name="laptop", realm="realm-1", public_key="ab" * 32)
    share = SimpleNamespace(
        id=SHARE_ID,
        kind=models.ShareKind.file,
        name="report.pdf",
        size=10,
        auth_token_hash=helpers.hash_ticket(TICKET),
        recipients=[],
        not_before=None,
        not_after=NOW + timedelta(days=1),
        max_downloads=None,
        downloads=0,
        revoked_at=None,
        created_at=NOW,
        owner=owner,
        owner_id=owner.id,
        desktop=desktop,
        desktop_id=desktop.id,
    )
    for key, value in overrides.items():
        setattr(share, key, value)
    if share.recipients:
        share.auth_token_hash = None
    return share


@pytest.fixture
def db():
    return MagicMock(commit=AsyncMock())


@pytest.fixture
def can_share(monkeypatch):
    can_share = AsyncMock(return_value=True)
    monkeypatch.setattr(api.backend, "can_share", can_share)
    return can_share


@pytest.fixture
def router_session(monkeypatch):
    session = MagicMock()
    session.call.return_value.args.return_value.execute = AsyncMock(return_value=SimpleNamespace(args=[1]))
    monkeypatch.setattr(api.component, "_session", session)
    return session


@pytest.fixture
def call(monkeypatch, db, can_share, router_session):
    """Registers a procedure as the router would, with the database dependency replaced by db."""

    async def call(uri, args, details, kwargs=None):
        handler = api.component.procedures[uri]

        @asynccontextmanager
        async def dependency():
            yield db

        monkeypatch.setattr(inspect.signature(handler).parameters["db"].default, "dependency", dependency)
        session = RegistrationSession()
        await register_async(session, uri, handler)
        return await session.handlers[uri](Invocation(args, kwargs or {}, details))

    return call


def use_share(monkeypatch, share):
    get_share = AsyncMock(return_value=share)
    monkeypatch.setattr(api.backend, "get_share", get_share)
    return get_share


async def raises(uri, call):
    with pytest.raises(ApplicationError) as error:
        await call
    assert error.value.uri == uri


def test_share_status():
    assert helpers.share_status(make_share(), NOW) == "available"
    assert helpers.share_status(make_share(revoked_at=NOW), NOW) == "revoked"
    assert helpers.share_status(make_share(), NOW, owner_can_share=False) == "revoked"
    assert helpers.share_status(make_share(not_before=NOW + timedelta(hours=1)), NOW) == "not_yet"
    assert helpers.share_status(make_share(not_after=NOW), NOW) == "expired"
    assert helpers.share_status(make_share(max_downloads=2, downloads=2), NOW) == "exhausted"
    assert helpers.share_status(make_share(max_downloads=2, downloads=1), NOW) == "available"
    # Revoked wins over every other reason.
    assert helpers.share_status(make_share(revoked_at=NOW, not_after=NOW), NOW) == "revoked"


@pytest.mark.asyncio
async def test_all_procedures_register():
    session = RegistrationSession()
    for uri, handler in app.procedures.items():
        await register_async(session, uri, handler)
    assert session.handlers.keys() == app.procedures.keys()


@pytest.mark.asyncio
async def test_verify_ticket(monkeypatch, call):
    share = make_share()
    use_share(monkeypatch, share)
    verify = "com.deskconn.share.verify"

    await raises(
        "wamp.error.not_authorized", call(verify, [SHARE_ID, TICKET, "com.deskconn"], {"caller_authrole": "x"})
    )

    for realm in ("com.deskconn", "realm-1"):
        result = await call(verify, [SHARE_ID, TICKET, realm], AS_ROUTER)
        assert result.args == [{"authid": SHARE_ID, "authrole": helpers.ROLE_SHARE_GUEST}]

    for ticket, realm in ((TICKET, "realm-2"), ("wrong", "com.deskconn")):
        await raises(uris.ERROR_AUTHENTICATION_FAILED, call(verify, [SHARE_ID, ticket, realm], AS_ROUTER))

    # Shares to named recipients have no ticket: they log in as themselves.
    use_share(monkeypatch, make_share(recipients=["a@example.com"]))
    await raises(uris.ERROR_AUTHENTICATION_FAILED, call(verify, [SHARE_ID, TICKET, "com.deskconn"], AS_ROUTER))

    # A revoked share still logs in on com.deskconn, so share.info can say so; never on the machine.
    use_share(monkeypatch, make_share(revoked_at=NOW))
    await call(verify, [SHARE_ID, TICKET, "com.deskconn"], AS_ROUTER)
    await raises(uris.ERROR_AUTHENTICATION_FAILED, call(verify, [SHARE_ID, TICKET, "realm-1"], AS_ROUTER))

    use_share(monkeypatch, None)
    await raises(uris.ERROR_AUTHENTICATION_FAILED, call(verify, [SHARE_ID, TICKET, "com.deskconn"], AS_ROUTER))


@pytest.mark.asyncio
async def test_authorize_counts_downloads(monkeypatch, call, db, can_share):
    share = make_share(max_downloads=1)
    get_share = use_share(monkeypatch, share)
    authorize = "com.deskconn.share.authorize"

    for details in (
        {"caller_authid": "owner@example.com", "caller_authrole": "user:cryptosign"},
        # A machine role that isn't the caller's own.
        {"caller_authid": MACHINE, "caller_authrole": helpers.ROLE_DESKTOP_PREFIX + "machine-2"},
    ):
        await raises(uris.ERROR_NOT_AUTHORIZED, call(authorize, [SHARE_ID, SHARE_ID], details))
    get_share.assert_not_awaited()

    # Another machine can't authorize this machine's share.
    other = {"caller_authid": "machine-2", "caller_authrole": helpers.ROLE_DESKTOP_PREFIX + "machine-2"}
    await raises(uris.ERROR_SHARE_NOT_FOUND, call(authorize, [SHARE_ID, SHARE_ID], other))

    # Anonymous shares: the downloader is the ticket login, whose authid is the share id.
    await raises(uris.ERROR_NOT_AUTHORIZED, call(authorize, [SHARE_ID, "someone@example.com"], AS_MACHINE))

    result = await call(authorize, [SHARE_ID, SHARE_ID], AS_MACHINE)
    assert result.args == [{"recipient_keys": []}]
    assert share.downloads == 1
    get_share.assert_awaited_with(db, SHARE_ID, for_update=True)

    await raises(uris.ERROR_SHARE_EXHAUSTED, call(authorize, [SHARE_ID, SHARE_ID], AS_MACHINE))
    assert share.downloads == 1

    await call("com.deskconn.share.release", [SHARE_ID], AS_MACHINE)
    assert share.downloads == 0
    await call("com.deskconn.share.release", [SHARE_ID], AS_MACHINE)
    assert share.downloads == 0

    # The owner is no longer the machine's owner or an admin.
    can_share.return_value = False
    await raises(uris.ERROR_SHARE_REVOKED, call(authorize, [SHARE_ID, SHARE_ID], AS_MACHINE))
    can_share.return_value = True

    share.not_before = NOW + timedelta(hours=1)
    await raises(uris.ERROR_SHARE_NOT_YET_AVAILABLE, call(authorize, [SHARE_ID, SHARE_ID], AS_MACHINE))


@pytest.mark.asyncio
async def test_authorize_named_recipients_returns_their_keys(monkeypatch, call, db):
    share = make_share(recipients=["a@example.com"])
    use_share(monkeypatch, share)
    keys = AsyncMock(return_value=["cd" * 32])
    monkeypatch.setattr(api.backend, "get_user_public_keys", keys)
    authorize = "com.deskconn.share.authorize"

    for recipient in (SHARE_ID, "b@example.com"):
        await raises(uris.ERROR_NOT_AUTHORIZED, call(authorize, [SHARE_ID, recipient], AS_MACHINE))

    result = await call(authorize, [SHARE_ID, "A@Example.com"], AS_MACHINE)
    assert result.args == [{"recipient_keys": ["cd" * 32]}]
    assert keys.call_args.args[:2] == (db, "a@example.com")
    assert share.downloads == 1


@pytest.mark.asyncio
async def test_sync_lists_active_shares(monkeypatch, call):
    desktop = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(api.backend, "get_desktop_by_authid", AsyncMock(return_value=desktop))
    rows = [
        (make_share(id="available"), True),
        (make_share(id="later", not_before=NOW + timedelta(hours=1)), True),
        (make_share(id="used", max_downloads=1, downloads=1), True),
        (make_share(id="owner-lost-access"), False),
    ]
    monkeypatch.setattr(api.backend, "list_machine_shares", AsyncMock(return_value=rows))

    result = await call("com.deskconn.share.sync", [], AS_MACHINE)
    assert result.args == [["available", "later"]]
    await raises(uris.ERROR_NOT_AUTHORIZED, call("com.deskconn.share.sync", [], {"caller_authid": MACHINE}))


@pytest.fixture
def user(monkeypatch):
    user = SimpleNamespace(id=uuid.uuid4(), email="owner@example.com", name="Owner", is_verified=True)
    monkeypatch.setattr(api.backend, "get_user_by_email", AsyncMock(return_value=user))
    return user


@pytest.fixture
def creating(monkeypatch, user):
    desktop = SimpleNamespace(id=uuid.uuid4(), authid=MACHINE, name="laptop", realm="realm-1")
    monkeypatch.setattr(api.backend, "get_desktop_by_authid", AsyncMock(return_value=desktop))
    monkeypatch.setattr(api.backend, "share_exists", AsyncMock(return_value=False))
    monkeypatch.setattr(api.backend, "count_active_shares", AsyncMock(return_value=0))
    created = []

    async def create_share(db, share):
        created.append(share)
        return make_share(
            recipients=share.recipients, not_after=share.not_after, kind=share.kind, max_downloads=share.max_downloads
        )

    monkeypatch.setattr(api.backend, "create_share", create_share)
    return SimpleNamespace(created=created)


@pytest.mark.asyncio
async def test_create(monkeypatch, call, user, creating, can_share):
    details = {"caller_authid": user.email, "caller_authrole": helpers.ROLE_USER}
    create = "com.deskconn.share.create"
    args = [SHARE_ID, MACHINE, "file", "report.pdf"]
    ticket = {"auth_token_hash": "a" * 64}

    # Either a link token (public) or named users, not both and not neither.
    for kwargs in ({}, {**ticket, "recipients": ["a@example.com"]}):
        await raises(uris.ERROR_INVALID_ARGUMENT, call(create, args, details, kwargs))

    past = (NOW - timedelta(minutes=1)).isoformat()
    await raises(uris.ERROR_INVALID_ARGUMENT, call(create, args, details, {**ticket, "not_after": past}))
    assert not creating.created

    result = await call(create, args, details, {"recipients": ["B@example.com", "a@example.com", "b@example.com"]})
    share = creating.created[0]
    assert share.recipients == ["a@example.com", "b@example.com"]
    assert share.auth_token_hash is None
    assert share.not_after > NOW + timedelta(days=6)
    assert share.max_downloads is None
    # The link has no token: it works only for those users, once logged in.
    assert result.args[0]["status"] == "available"
    assert result.args[0]["link"] == helpers.share_link(SHARE_ID)

    # Public: the link carries a token only the sharer has, so there's no link to give back.
    result = await call(create, args, details, ticket)
    assert creating.created[-1].auth_token_hash == "a" * 64
    assert result.args[0]["link"] is None

    # Secrets are one-time unless asked otherwise.
    await call(create, [SHARE_ID, MACHINE, "secret", "db password"], details, ticket)
    assert creating.created[-1].max_downloads == 1
    await call(create, [SHARE_ID, MACHINE, "secret", "db password"], details, {**ticket, "max_downloads": 3})
    assert creating.created[-1].max_downloads == 3

    # Members can't share the machine's files: only its owner and admins.
    can_share.return_value = False
    await raises(uris.ERROR_NOT_AUTHORIZED, call(create, args, details, ticket))

    can_share.return_value = True
    # A cap on active shares per user.
    monkeypatch.setattr(api.backend, "count_active_shares", AsyncMock(return_value=helpers.MAX_ACTIVE_SHARES))
    count = len(creating.created)
    await raises(uris.ERROR_SHARE_LIMIT, call(create, args, details, ticket))
    assert len(creating.created) == count


@pytest.mark.asyncio
async def test_info_visibility(monkeypatch, call, user, router_session):
    share = make_share()
    use_share(monkeypatch, share)
    info = "com.deskconn.share.info"
    guest = {"caller_authid": SHARE_ID, "caller_authrole": helpers.ROLE_SHARE_GUEST}

    result = await call(info, [SHARE_ID], guest)
    assert result.args[0]["realm"] == "realm-1"
    assert result.args[0]["machine_public_key"] == "ab" * 32
    assert result.args[0]["online"] is True
    assert router_session.call.call_args.args == ("wamp.session.count",)
    assert router_session.call.return_value.args.call_args.args == ([MACHINE_ROLE],)

    # A guest of another share.
    await raises(uris.ERROR_SHARE_NOT_FOUND, call(info, [SHARE_ID], {**guest, "caller_authid": "B" * 22}))

    use_share(monkeypatch, make_share(recipients=["a@example.com"]))
    user.id, user.email = uuid.uuid4(), "c@example.com"
    stranger = {"caller_authid": user.email, "caller_authrole": helpers.ROLE_USER}
    await raises(uris.ERROR_SHARE_NOT_FOUND, call(info, [SHARE_ID], stranger))

    user.email = "A@example.com"
    router_session.call.return_value.args.return_value.execute = AsyncMock(side_effect=ApplicationError("x"))
    result = await call(info, [SHARE_ID], stranger)
    assert result.args[0]["link"] == helpers.share_link(SHARE_ID)
    assert result.args[0]["online"] is None


@pytest.mark.asyncio
async def test_list_shows_status_and_named_links(monkeypatch, call, user):
    details = {"caller_authid": user.email, "caller_authrole": helpers.ROLE_USER}
    public = make_share(id="public")
    named = make_share(id="named", recipients=["a@example.com"])
    lost = make_share(id="lost")  # on a machine the user may no longer share
    monkeypatch.setattr(api.backend, "list_owned_shares", AsyncMock(return_value=[public, named, lost]))
    monkeypatch.setattr(
        api.backend, "sharing_desktop_ids", AsyncMock(return_value={public.desktop_id, named.desktop_id})
    )

    result = await call("com.deskconn.share.list", [], details)
    got = {s["id"]: s for s in result.args}
    assert list(got) == ["public", "named", "lost"]
    assert got["public"]["status"] == "available" and got["public"]["link"] is None
    assert got["named"]["link"] == helpers.share_link("named")
    assert got["lost"]["status"] == "revoked"


@pytest.mark.asyncio
async def test_received_looks_up_the_callers_email(monkeypatch, call, user):
    user.email = "A@Example.com"
    rows = [(make_share(id="mine", recipients=["a@example.com"]), True), (make_share(id="gone"), False)]
    received = AsyncMock(return_value=rows)
    monkeypatch.setattr(api.backend, "list_received_shares", received)

    result = await call(
        "com.deskconn.share.received", [], {"caller_authid": user.email, "caller_authrole": helpers.ROLE_USER}
    )
    assert received.call_args.args[1] == "a@example.com"
    assert [(s["id"], s["status"], s["online"]) for s in result.args] == [
        ("mine", "available", None),
        ("gone", "revoked", None),
    ]
    assert result.args[0]["sender_email"] == "owner@example.com"


@pytest.mark.asyncio
async def test_revoke(monkeypatch, call, db, user, router_session):
    details = {"caller_authid": user.email, "caller_authrole": helpers.ROLE_USER}
    publish = router_session.publish.return_value.args.return_value.options.return_value
    publish.execute = AsyncMock()

    # Someone else's share, or none: not found, and nothing published.
    use_share(monkeypatch, make_share())
    await raises(uris.ERROR_SHARE_NOT_FOUND, call("com.deskconn.share.revoke", [SHARE_ID], details))
    use_share(monkeypatch, None)
    await raises(uris.ERROR_SHARE_NOT_FOUND, call("com.deskconn.share.revoke", [SHARE_ID], details))
    publish.execute.assert_not_awaited()

    share = make_share(owner_id=user.id)
    get_share = use_share(monkeypatch, share)
    await call("com.deskconn.share.revoke", [SHARE_ID], details)
    get_share.assert_awaited_with(db, SHARE_ID, for_update=True)
    revoked_at = share.revoked_at
    assert revoked_at is not None
    assert router_session.publish.call_args.args == (f"com.deskconn.desktop.{MACHINE}.share.revoke",)
    assert router_session.publish.return_value.args.call_args.args == (SHARE_ID,)

    # Again: the time stays, and the machine is told again in case it missed it.
    await call("com.deskconn.share.revoke", [SHARE_ID], details)
    assert share.revoked_at == revoked_at
    assert publish.execute.await_count == 2


@pytest.mark.asyncio
async def test_purge_runs_once_and_survives_failures(monkeypatch):
    @asynccontextmanager
    async def session():
        yield "db"

    purge = AsyncMock(side_effect=[RuntimeError("database down"), None])
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(api, "AsyncSessionLocal", session)
    monkeypatch.setattr(api.backend, "purge_shares", purge)
    monkeypatch.setattr(api.asyncio, "sleep", sleep)
    monkeypatch.setattr(api, "_purging", False)

    with pytest.raises(asyncio.CancelledError):
        await api.purge_forever()
    # It kept going after the failure, deleting what expired or was revoked over 90 days ago.
    assert purge.await_count == 2
    assert sleeps == [helpers.PURGE_EVERY.total_seconds()] * 2
    before = purge.call_args.args[1]
    assert abs((helpers.utcnow() - helpers.PURGE_AFTER) - before) < timedelta(seconds=5)

    # The startup handler runs again on reconnects: no second loop.
    await api.purge_forever()
    assert purge.await_count == 2
