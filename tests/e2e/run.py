"""End to end through a real XConn router, the account service and this service.

Starts Postgres (Docker), the router and both services with fresh keys, runs the checks, and
stops everything. `make e2e`; needs Docker and:
  XCONN_ROUTER          the xconn router binary (default ../xconn/target/debug/xconn), with ticket
                        RPC authentication (branch router-ticket-auth until released)
  ACCOUNT_SERVICE_DIR   a deskconn-account-service checkout with its .venv (default
                        ../deskconn-account-service), with the shares table and recipient logins
"""

import asyncio
import base64
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from xconn import crypto
from xconn.async_client import connect
from xconn.auth import CryptoSignAuthenticator, TicketAuthenticator
from xconn.exception import ApplicationError
from xconn.messages import call as native
from xconn.types import Result

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
MAX_ACTIVE_SHARES = 1000  # deskconn_share.helpers.MAX_ACTIVE_SHARES
ROUTER = os.environ.get("XCONN_ROUTER", os.path.join(REPO, "..", "xconn", "target", "debug", "xconn"))
ACCOUNT = os.environ.get("ACCOUNT_SERVICE_DIR", os.path.join(REPO, "..", "deskconn-account-service"))
PG = "deskconn-share-e2e-pg"
PG_PORT = 55432
PORT = 18080
URL = f"ws://127.0.0.1:{PORT}"
DB = "deskconn_account_service"


def b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def keypair(authid: str) -> dict:
    private = os.urandom(32).hex()
    return {"authid": authid, "private": private, "public": native("crypto_extra", authid, private, {})["pubkey"]}


K = {
    name: keypair(authid)
    for name, authid in [
        ("account", "deskconn-account-service"),
        ("share", "deskconn-share-service"),
        ("owner", "owner@example.com"),
        ("member", "member@example.com"),
        # Typed with a capital, as accounts keep it: shares keep recipients lowercased.
        ("recipient", "A@example.com"),
        # Another account whose email differs only in case: lookups by email must still find one.
        ("twin", "a@example.com"),
        ("stranger", "c@example.com"),
        ("machine", "machine-1"),
    ]
}

ROUTER_YAML = """\
version: '1'
config: {loglevel: info}
realms:
  - name: com.deskconn
    meta_api: true
    disclose_caller: true
    roles:
      - name: 'xconnio:deskconn:router'
        permissions:
          - {uri: 'com.deskconn.realm.list', match: exact, allow_call: true}
          - {uri: 'com.deskconn.account.cra.verify', match: exact, allow_call: true}
          - {uri: 'com.deskconn.account.cryptosign.verify', match: exact, allow_call: true}
          - {uri: 'com.deskconn.realm.add', match: exact, allow_register: true}
          - {uri: 'com.deskconn.realm.remove', match: exact, allow_register: true}
          - {uri: 'com.deskconn.share.verify', match: exact, allow_call: true}
      - name: 'xconnio:deskconn:cloud:service:account'
        permissions:
          - {uri: 'com.deskconn.', match: prefix, allow_register: true}
          - {uri: 'com.deskconn.realm.add', match: exact, allow_call: true}
          - {uri: 'com.deskconn.realm.remove', match: exact, allow_call: true}
          - {uri: 'com.deskconn.desktop.*.share.revoke', match: wildcard, allow_publish: true}
      - name: 'xconnio:deskconn:cloud:service:share'
        permissions:
          - {uri: 'com.deskconn.share.', match: prefix, allow_register: true}
          - {uri: 'com.deskconn.desktop.*.share.revoke', match: wildcard, allow_publish: true}
          - {uri: 'wamp.session.count', match: exact, allow_call: true}
      - name: 'share:guest'
        permissions:
          - {uri: 'com.deskconn.share.info', match: exact, allow_call: true}
      - name: 'user:cra'
        permissions: []
      - name: 'user:cryptosign'
        permissions:
          - {uri: 'com.deskconn.desktop.list', match: exact, allow_call: true}
          - {uri: 'com.deskconn.share.create', match: exact, allow_call: true}
          - {uri: 'com.deskconn.share.list', match: exact, allow_call: true}
          - {uri: 'com.deskconn.share.received', match: exact, allow_call: true}
          - {uri: 'com.deskconn.share.revoke', match: exact, allow_call: true}
          - {uri: 'com.deskconn.share.info', match: exact, allow_call: true}
realm_source:
  control_realm: com.deskconn
  role: 'xconnio:deskconn:router'
  list: com.deskconn.realm.list
  add: com.deskconn.realm.add
  remove: com.deskconn.realm.remove
  authentication:
    ticket: com.deskconn.share.verify
    wampcra: com.deskconn.account.cra.verify
    cryptosign: com.deskconn.account.cryptosign.verify
    control_roles: ['user:cra', 'user:cryptosign', 'share:guest']
    realm_roles:
      - name: 'user:member'
        permissions: [{uri: 'com.deskconn.', match: prefix, allow_call: true}]
      - name: 'user:owner'
        permissions: [{uri: 'com.deskconn.', match: prefix, allow_call: true}]
      - name: 'user:admin'
        permissions: [{uri: 'com.deskconn.', match: prefix, allow_call: true}]
      - name: 'share:guest'
        permissions: [{uri: 'com.deskconn.share.open', match: exact, allow_call: true}]
    realm_machine_role:
      name: 'xconnio:deskconn:desktop:{authid}'
      permissions: [{uri: 'com.deskconn.', match: prefix, allow_register: true}]
    control_machine_role:
      name: 'xconnio:deskconn:desktop:{authid}'
      permissions:
        - {uri: 'com.deskconn.share.authorize', match: exact, allow_call: true}
        - {uri: 'com.deskconn.share.release', match: exact, allow_call: true}
        - {uri: 'com.deskconn.share.sync', match: exact, allow_call: true}
        - {uri: 'com.deskconn.desktop.{authid}.share.revoke', match: exact, allow_subscribe: true}
transports:
  - {type: websocket, listener: tcp, address: '127.0.0.1:%(port)d', serializers: [json, cbor, msgpack]}
authenticators:
  cryptosign:
    - authid: deskconn-account-service
      realm: com.deskconn
      role: 'xconnio:deskconn:cloud:service:account'
      authorized_keys: ['%(account)s']
    - authid: deskconn-share-service
      realm: com.deskconn
      role: 'xconnio:deskconn:cloud:service:share'
      authorized_keys: ['%(share)s']
"""


def seed_sql() -> str:
    users = [
        ("11111111-1111-4111-8111-111111111111", "owner", "Owner"),
        ("44444444-4444-4444-8444-444444444444", "member", "Member"),
        ("55555555-5555-4555-8555-555555555555", "recipient", "Recipient"),
        ("77777777-7777-4777-8777-777777777777", "twin", "Twin"),
        ("66666666-6666-4666-8666-666666666666", "stranger", "Stranger"),
    ]
    sql = []
    for uid, name, display in users:
        k = K[name]
        sql.append(
            f"INSERT INTO deskconn.users (id,email,password,name,is_verified) "
            f"VALUES ('{uid}','{k['authid']}','x','{display}',true);"
            f"INSERT INTO deskconn.principals (id,public_key,created_at,expires_at,user_id) "
            f"VALUES (gen_random_uuid(),'{k['public']}',now(),now()+interval '1 day','{uid}');"
        )
    desktop, owner, member = "22222222-2222-4222-8222-222222222222", users[0][0], users[1][0]
    sql.append(
        f"INSERT INTO deskconn.desktops (id,authid,name,public_key,realm,user_id) "
        f"VALUES ('{desktop}','{K['machine']['authid']}','laptop','{K['machine']['public']}','realm-1','{owner}');"
        f"INSERT INTO deskconn.desktop_user_access (id,role,desktop_id,user_id) VALUES "
        f"(gen_random_uuid(),'owner','{desktop}','{owner}'),(gen_random_uuid(),'member','{desktop}','{member}');"
    )
    return "\n".join(sql)


def psql(sql: str, *args: str, user: str = "postgres") -> str:
    cmd = ["docker", "exec", "-i", PG, "psql", "-q", "-tA", "-v", "ON_ERROR_STOP=1", "-U", user, "-d", DB, *args]
    result = subprocess.run(cmd, input=sql, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"psql failed: {result.stderr.strip()}")
    return result.stdout.strip()


def wait_for(what: str, ok, timeout: float = 40):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if ok():
                return
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"timed out waiting for {what}")


# --- checks -------------------------------------------------------------------------------

failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(name)


async def as_user(name, realm="com.deskconn"):
    return await connect(URL, realm, CryptoSignAuthenticator(K[name]["authid"], K[name]["private"]))


async def as_ticket(share_id, ticket, realm="com.deskconn"):
    return await connect(URL, realm, TicketAuthenticator(share_id, ticket))


async def call(session, uri, *args, **kwargs):
    req = session.call(uri).args(*args)
    if kwargs:
        req = req.kwargs(**kwargs)
    return await req


async def error_of(coro):
    try:
        await coro
        return None
    except ApplicationError as e:
        return getattr(e, "message", str(e))
    except Exception as e:
        return f"{type(e).__name__}: {e}"


async def wait_for_services():
    end = time.monotonic() + 40
    while True:
        try:
            owner = await as_user("owner")  # the account service checks the login
            await call(owner, "com.deskconn.share.list")  # the share service answers
            return
        except Exception:
            if time.monotonic() > end:
                raise
            await asyncio.sleep(0.5)


async def scenario(on_user):
    # Public share: the link's token packs the share id and the secret.
    secret = os.urandom(32)
    public_id_bytes = os.urandom(16)
    token = b64url(public_id_bytes + secret)
    raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    public_id = b64url(raw[:16])
    ticket = b64url(bytes(crypto.derive_key(raw[16:], b"deskconn-share-auth")))
    named_id = b64url(os.urandom(16))

    owner = await as_user("owner")
    created = await call(
        owner,
        "com.deskconn.share.create",
        public_id,
        "machine-1",
        "file",
        "report.pdf",
        auth_token_hash=hashlib.sha256(ticket.encode()).hexdigest(),
        max_downloads=2,
    )
    check("owner creates a public share", created.args[0]["id"] == public_id and created.args[0]["link"] is None)
    created = await call(
        owner, "com.deskconn.share.create", named_id, "machine-1", "folder", "photos", recipients=["A@example.com"]
    )
    check("owner creates a share for a named user", created.args[0]["recipients"] == ["A@example.com"], created.args)
    listed = await call(owner, "com.deskconn.share.list")
    check("owner lists both shares", {public_id, named_id} <= {s["id"] for s in listed.args}, listed.args)

    member = await as_user("member")
    err = await error_of(
        call(
            member,
            "com.deskconn.share.create",
            b64url(os.urandom(16)),
            "machine-1",
            "file",
            "x",
            auth_token_hash="a" * 64,
        )
    )
    check("member may not share", err == "io.xconn.error.user_not_authorized", err)

    # The machine's daemon: on com.deskconn (authorize, revoke events) and its own realm (share.open).
    machine_cloud = await as_user("machine")
    revoked = []
    await machine_cloud.subscribe("com.deskconn.desktop.machine-1.share.revoke", lambda e: revoked.append(e.args[0]))
    machine_realm = await as_user("machine", "realm-1")
    seen = []

    async def share_open(invocation):
        caller = invocation.details.get("caller_authid")
        seen.append((caller, invocation.details.get("caller_authrole")))
        reply = await call(machine_cloud, "com.deskconn.share.authorize", invocation.args[0], caller)
        return Result(args=[reply.args[0]])

    await machine_realm.register("com.deskconn.share.open", share_open)

    # Public link holder, no account.
    guest = await as_ticket(public_id, ticket)
    info = await call(guest, "com.deskconn.share.info", public_id)
    check("link holder reads share.info", info.args[0]["realm"] == "realm-1", info.args)
    check("share.info says the machine is online", info.args[0]["online"] is True, info.args[0]["online"])
    check("link holder can't call other share RPCs", await error_of(call(guest, "com.deskconn.share.list")) is not None)
    check("link holder can't read another share", await error_of(call(guest, "com.deskconn.share.info", named_id)))
    check("wrong token is refused", await error_of(as_ticket(public_id, "wrong")) is not None)
    check("a ticket for a named share is refused", await error_of(as_ticket(named_id, ticket)) is not None)

    guest_machine = await as_ticket(public_id, ticket, "realm-1")
    opened = await call(guest_machine, "com.deskconn.share.open", public_id)
    check("link holder downloads on the machine", opened.args[0]["recipient_keys"] == [], opened.args)
    check("daemon sees the guest's authid and role", seen[-1] == (public_id, "share:guest"), seen)
    err = await error_of(call(guest_machine, "com.deskconn.file.browse", "/"))
    check("guest can't call other machine procedures", err is not None, err)

    # Named user: their own login, on the cloud and on the machine.
    recipient = await as_user("recipient")
    got = [s["id"] for s in (await call(recipient, "com.deskconn.share.received")).args]
    check("named user sees it in received", named_id in got and public_id not in got, got)
    recipient_machine = await as_user("recipient", "realm-1")
    opened = await call(recipient_machine, "com.deskconn.share.open", named_id)
    check("named user downloads, keys returned", opened.args[0]["recipient_keys"] == [K["recipient"]["public"]])
    check("daemon sees the named user as share:guest", seen[-1] == (K["recipient"]["authid"], "share:guest"), seen)
    err = await error_of(call(recipient_machine, "com.deskconn.share.open", public_id))
    check("named user can't open a public share without its link", err is not None, err)

    check("stranger can't join the machine", await error_of(as_user("stranger", "realm-1")) is not None)
    err = await error_of(as_user("twin", "realm-1"))
    check("an account whose email differs only in case can't join for the share", err is not None, err)

    # A recipient joins the machine only while a share of theirs can be downloaded.
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    soon, used = b64url(os.urandom(16)), b64url(os.urandom(16))
    stranger_email = K["stranger"]["authid"]
    await call(
        owner,
        "com.deskconn.share.create",
        soon,
        "machine-1",
        "file",
        "s",
        recipients=[stranger_email],
        not_before=later,
    )
    err = await error_of(as_user("stranger", "realm-1"))
    check("a recipient can't join before their share starts", err is not None, err)
    await call(
        owner,
        "com.deskconn.share.create",
        used,
        "machine-1",
        "file",
        "u",
        recipients=[stranger_email.upper()],
        max_downloads=1,
    )
    spelled = psql(f"SELECT array_to_string(recipients, ',') FROM share.shares WHERE id = '{used}'")
    check("a recipient typed in another case is spelled as their account", spelled == stranger_email, spelled)
    psql(f"UPDATE share.shares SET downloads = 1 WHERE id = '{used}'")
    err = await error_of(as_user("stranger", "realm-1"))
    check("a recipient can't join once their share is used up", err is not None, err)
    psql(f"UPDATE share.shares SET downloads = 0 WHERE id = '{used}'")
    check(
        "a recipient joins while their share can be downloaded", await error_of(as_user("stranger", "realm-1")) is None
    )
    await call(owner, "com.deskconn.share.revoke", soon)
    await call(owner, "com.deskconn.share.revoke", used)
    stranger = await as_user("stranger")
    err = await error_of(call(stranger, "com.deskconn.share.info", named_id))
    check("stranger can't read a named share", err is not None, err)

    synced = await call(machine_cloud, "com.deskconn.share.sync")
    check("machine syncs both shares", {public_id, named_id} <= set(synced.args[0]), synced.args)

    # Limits: the public share allows 2 downloads; one used.
    await call(guest_machine, "com.deskconn.share.open", public_id)
    err = await error_of(call(guest_machine, "com.deskconn.share.open", public_id))
    check("third download hits the limit", err is not None and "exhausted" in err, err)
    synced = await call(machine_cloud, "com.deskconn.share.sync")
    check("sync keeps a used-up share: a download may be given back", public_id in synced.args[0], synced.args)
    await call(machine_cloud, "com.deskconn.share.release", public_id)
    err = await error_of(call(guest_machine, "com.deskconn.share.open", public_id))
    check("a released download can be used again", err is None, err)

    # Revoke.
    await call(owner, "com.deskconn.share.revoke", public_id)
    await asyncio.sleep(0.5)
    check("daemon gets the revoke event", revoked[-1:] == [public_id], revoked)
    info = await call(await as_ticket(public_id, ticket), "com.deskconn.share.info", public_id)
    check("revoked link still shows its status", info.args[0]["status"] == "revoked", info.args)
    check("revoked link can't join the machine", await error_of(as_ticket(public_id, ticket, "realm-1")) is not None)
    synced = await call(machine_cloud, "com.deskconn.share.sync")
    check("sync drops the revoked share", named_id in synced.args[0] and public_id not in synced.args[0], synced.args)

    # A deleted account's email comes off shares, so a new account with it can't open them.
    both, only = b64url(os.urandom(16)), b64url(os.urandom(16))
    await call(
        owner,
        "com.deskconn.share.create",
        both,
        "machine-1",
        "file",
        "a",
        recipients=["a@x.com", K["stranger"]["authid"]],
    )
    await call(owner, "com.deskconn.share.create", only, "machine-1", "file", "b", recipients=[K["stranger"]["authid"]])
    on_user(K["stranger"]["authid"], "delete_user")
    rows = psql(
        f"SELECT id, array_to_string(recipients, ','), revoked_at IS NOT NULL FROM share.shares "
        f"WHERE id IN ('{both}','{only}') ORDER BY id = '{only}'"
    )
    check(
        "deleting an account takes its email off shares, and revokes those only for it",
        rows == f"{both}|a@x.com|f\n{only}|{K['stranger']['authid']}|t",
        rows,
    )

    # Sent to Late@Example.com before late@example.com signed up: the share is theirs once verified.
    late = b64url(os.urandom(16))
    await call(owner, "com.deskconn.share.create", late, "machine-1", "file", "l", recipients=["Late@Example.com"])
    psql(
        "INSERT INTO deskconn.users (id,email,password,name,is_verified) "
        "VALUES (gen_random_uuid(),'late@example.com','x','Late',false)"
    )
    # An unverified account in another case claims nothing: anyone can sign up as any email.
    claimed = b64url(os.urandom(16))
    psql(
        "INSERT INTO deskconn.users (id,email,password,name,is_verified) "
        "VALUES (gen_random_uuid(),'Claim@example.com','x','Claim',false)"
    )
    await call(owner, "com.deskconn.share.create", claimed, "machine-1", "file", "c", recipients=["claim@example.com"])
    spelled = psql(f"SELECT array_to_string(recipients, ',') FROM share.shares WHERE id = '{claimed}'")
    check("an unverified account can't claim a recipient's email", spelled == "claim@example.com", spelled)
    on_user("late@example.com", "verify_user")
    spelled = psql(f"SELECT array_to_string(recipients, ',') FROM share.shares WHERE id = '{late}'")
    check("a recipient who signs up later in another case gets the share", spelled == "late@example.com", spelled)

    # Creating a share deletes the owner's shares that ended over 90 days ago, and only those.
    old = {"expired": "not_after = now() - interval '100 days'", "revoked": "revoked_at = now() - interval '100 days'"}
    recent = "not_after = now() - interval '10 days'"
    for name, ended in [*old.items(), ("recent", recent)]:
        psql(
            "INSERT INTO share.shares "
            "(id, content_type, name, auth_token_hash, not_after, created_at, owner_id, desktop_id) VALUES "
            f"('old-{name}'||repeat('x', {18 - len(name)}), 'file', '{name}', 'h', now() + interval '1 day', "
            "now() - interval '200 days', '11111111-1111-4111-8111-111111111111', "
            "'22222222-2222-4222-8222-222222222222');"
            f"UPDATE share.shares SET {ended} WHERE name = '{name}' AND id LIKE 'old-%'"
        )
    await call(
        owner,
        "com.deskconn.share.create",
        b64url(os.urandom(16)),
        "machine-1",
        "file",
        "new.txt",
        auth_token_hash="b" * 64,
    )
    left = psql("SELECT string_agg(name, ',' ORDER BY name) FROM share.shares WHERE id LIKE 'old-%'")
    check("creating a share deletes the owner's shares that ended over 90 days ago", left == "recent", left)

    # The active-share cap holds under concurrent creates: fill the owner to two below it, then
    # ten creates at once. Without the per-owner lock they'd all count the same and pass.
    owner_id = "11111111-1111-4111-8111-111111111111"
    active = int(
        psql(
            f"SELECT count(*) FROM share.shares WHERE owner_id = '{owner_id}' "
            "AND revoked_at IS NULL AND not_after > now() AND (max_downloads IS NULL OR downloads < max_downloads)"
        )
    )
    # Used-up shares don't count toward the cap.
    psql(
        "INSERT INTO share.shares "
        "(id, content_type, name, auth_token_hash, not_after, created_at, owner_id, desktop_id, "
        "max_downloads, downloads) "
        f"SELECT 'used' || lpad(i::text, 18, '0'), 'file', 'u', 'h', now() + interval '1 day', now(), '{owner_id}', "
        "'22222222-2222-4222-8222-222222222222', 1, 1 FROM generate_series(1, 5) AS i"
    )
    psql(
        "INSERT INTO share.shares "
        "(id, content_type, name, auth_token_hash, not_after, created_at, owner_id, desktop_id) "
        f"SELECT 'fill' || lpad(i::text, 18, '0'), 'file', 'f', 'h', now() + interval '1 day', now(), '{owner_id}', "
        "'22222222-2222-4222-8222-222222222222' "
        f"FROM generate_series(1, {MAX_ACTIVE_SHARES - 2 - active}) AS i"
    )
    racers = [await as_user("owner") for _ in range(10)]
    results = await asyncio.gather(
        *(
            error_of(
                call(
                    racer,
                    "com.deskconn.share.create",
                    b64url(os.urandom(16)),
                    "machine-1",
                    "file",
                    "race.txt",
                    auth_token_hash="a" * 64,
                )
            )
            for racer in racers
        )
    )
    passed = results.count(None)
    limited = sum("share_limit" in (r or "") or "active shares" in (r or "") for r in results)
    check("the active-share cap holds under concurrent creates", (passed, limited) == (2, 8), results)
    psql(f"DELETE FROM share.shares WHERE owner_id = '{owner_id}' AND (id LIKE 'fill%' OR name = 'race.txt')")
    for racer in racers:
        await racer.leave()

    # Online goes false when the daemon leaves.
    await machine_cloud.leave()
    await asyncio.sleep(0.5)
    info = await call(recipient, "com.deskconn.share.info", named_id)
    check("share.info says offline once the daemon leaves", info.args[0]["online"] is False, info.args[0]["online"])


# Runs an account service function on a user: argv is the email, then delete_user or verify_user.
ON_USER = """
import asyncio, sys
from deskconn.database.database import AsyncSessionLocal
from deskconn.database.backend import user as user_backend

async def main():
    async with AsyncSessionLocal() as db:
        user = await user_backend.get_user_by_email(db, sys.argv[1])
        await getattr(user_backend, sys.argv[2])(db, user)

asyncio.run(main())
"""


# share.shares as a model describes it: the table and its indexes, as Postgres DDL.
SHARE_DDL = """
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
from %s import Share
print(CreateTable(Share.__table__).compile(dialect=postgresql.dialect()))
for index in sorted(Share.__table__.indexes, key=lambda i: i.name):
    print(CreateIndex(index).compile(dialect=postgresql.dialect()))
"""


def share_table_ddl(cwd: str, module: str) -> str:
    env = {**os.environ, "DESKCONN_DATABASE_URL": "postgresql+asyncpg://unused/unused"}
    return subprocess.run(
        [".venv/bin/python", "-c", SHARE_DDL % module], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout


@contextmanager
def stack(router_config: str, ports=(PORT,)):
    """Postgres (Docker), the router with router_config and both services, seeded with the users
    and machine of K. Yields (tmp, start, on_user): the logs' folder, start(name, args, cwd,
    env) for more processes, stopped with the rest, and a function deleting an account."""
    for path, what in [(ROUTER, "XCONN_ROUTER"), (os.path.join(ACCOUNT, ".venv"), "ACCOUNT_SERVICE_DIR")]:
        if not os.path.exists(path):
            sys.exit(f"{path} not found: set {what}")
    # The account service migrates share.shares; this service maps it the same, index and all.
    ours, theirs = share_table_ddl(REPO, "deskconn_share.models"), share_table_ddl(ACCOUNT, "deskconn.models")
    check("share.shares is the same in both services' models", ours == theirs, "\n" + ours + "\n" + theirs)
    for port in (*ports, PG_PORT):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                sys.exit(f"port {port} is in use")

    tmp = tempfile.mkdtemp(prefix="deskconn-share-e2e-")
    procs = []
    account_db = f"postgresql+asyncpg://account-service:acc@127.0.0.1:{PG_PORT}/{DB}"
    account_env = {**os.environ, "DESKCONN_DATABASE_URL": account_db, "X_DEBUG": "true"}

    def start(name, args, cwd, env, stdin=None):
        log = open(os.path.join(tmp, f"{name}.log"), "w")
        proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, stdin=stdin)
        procs.append((name, proc))
        return proc

    ok = False
    try:
        subprocess.run(
            ["docker", "run", "-d", "--rm", "--name", PG, "-p", f"127.0.0.1:{PG_PORT}:5432"]
            + ["-e", "POSTGRES_PASSWORD=postgres", "-e", "ACCOUNT_SERVICE_DB_PASSWORD=acc"]
            + ["-v", f"{os.path.abspath(ACCOUNT)}/docker/postgres/init:/docker-entrypoint-initdb.d:ro", "postgres:16"],
            check=True,
            capture_output=True,
        )
        # Over TCP, as the services connect: while the image runs its init scripts, Postgres
        # listens on its socket only, then restarts.
        wait_for("postgres", lambda: psql("SELECT 1", "-h", "127.0.0.1") == "1")
        migrated = subprocess.run(
            [".venv/bin/alembic", "upgrade", "head"], cwd=ACCOUNT, env=account_env, capture_output=True, text=True
        )
        if migrated.returncode:
            sys.exit(f"alembic upgrade head failed:\n{migrated.stderr[-3000:]}")
        with open(os.path.join(REPO, "sql", "setup.sql")) as f:
            psql(f.read(), "-v", "share_db_user=share-service", "-v", "share_db_password=sh")
        psql(seed_sql())

        router_yaml = os.path.join(tmp, "router.yaml")
        with open(router_yaml, "w") as f:
            f.write(router_config)
        start("router", [ROUTER, "router", "start", "--config", router_yaml], tmp, os.environ)
        wait_for("router", lambda: socket.create_connection(("127.0.0.1", PORT), 1).close() is None)

        common = {"ROUTER_URL": URL, "PYTHONUNBUFFERED": "1"}
        account_env.update(common)
        account_env.update(
            DESKCONN_ACCOUNT_AUTHID=K["account"]["authid"], DESKCONN_ACCOUNT_PRIVATE_KEY=K["account"]["private"]
        )
        start("account", [".venv/bin/python", "main.py"], ACCOUNT, account_env)
        share_env = {
            **os.environ,
            **common,
            "DESKCONN_SHARE_AUTHID": K["share"]["authid"],
            "DESKCONN_SHARE_PRIVATE_KEY": K["share"]["private"],
            "DESKCONN_SHARE_DATABASE_URL": f"postgresql+asyncpg://share-service:sh@127.0.0.1:{PG_PORT}/{DB}",
        }
        start("share", [sys.executable, "main.py"], REPO, share_env)

        def on_user(email, what):
            subprocess.run(
                [".venv/bin/python", "-c", textwrap.dedent(ON_USER), email, what],
                cwd=ACCOUNT,
                env=account_env,
                check=True,
                capture_output=True,
            )

        # Machine roles exist once the router has the realm list from the account service.
        router_log = os.path.join(tmp, "router.log")
        wait_for("router ready", lambda: "Router ready" in open(router_log).read())
        asyncio.run(wait_for_services())
        yield tmp, start, on_user
        ok = True
    finally:
        for _, p in reversed(procs):
            p.terminate()
        for _, p in reversed(procs):
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()  # xconn services reconnect after SIGTERM before exiting
        subprocess.run(["docker", "rm", "-f", PG], capture_output=True)
        if ok and not failures:
            shutil.rmtree(tmp)
        else:
            print(f"logs: {tmp}")


def finish():
    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    sys.exit(1 if failures else 0)


def main():
    config = ROUTER_YAML % {"port": PORT, "account": K["account"]["public"], "share": K["share"]["public"]}
    with stack(config) as (_, _, on_user):
        asyncio.run(scenario(on_user))
    finish()


if __name__ == "__main__":
    main()
