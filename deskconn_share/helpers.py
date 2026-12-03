import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

from deskconn_share import uris

load_dotenv()

CLOUD_REALM = "com.deskconn"

ROLE_USER = "user:cryptosign"
ROLE_ROUTER = "xconnio:deskconn:router"
# Holders of a public link, on com.deskconn and on the sender's machine realm (ticket login).
ROLE_SHARE_GUEST = "share:guest"
# A machine's daemon on com.deskconn is xconnio:deskconn:desktop:<its authid>.
ROLE_DESKTOP_PREFIX = "xconnio:deskconn:desktop:"

TOPIC_SHARE_REVOKE = "com.deskconn.desktop.{machine_id}.share.revoke"

SHARE_URL = os.getenv("DESKCONN_SHARE_URL", "https://share.deskconn.com").rstrip("/")
DEFAULT_TTL = timedelta(days=7)
# Expired and revoked shares are kept this long (owners see them in share.list), then deleted.
PURGE_AFTER = timedelta(days=90)
PURGE_EVERY = timedelta(hours=1)
# Shares a user may have not yet expired or revoked.
MAX_ACTIVE_SHARES = 1000

# Machine access roles that may share the machine's files.
SHARING_ROLES = ("owner", "admin")

STATUS_AVAILABLE = "available"
STATUS_ERRORS = {
    "revoked": uris.ERROR_SHARE_REVOKED,
    "not_yet": uris.ERROR_SHARE_NOT_YET_AVAILABLE,
    "expired": uris.ERROR_SHARE_EXPIRED,
    "exhausted": uris.ERROR_SHARE_EXHAUSTED,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_ticket(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()


def ticket_matches(ticket: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_ticket(ticket), stored_hash)


def share_status(share, now: datetime, owner_can_share: bool = True) -> str:
    """'available', or why a download can't start now: revoked, not_yet, expired or exhausted.

    A share whose owner may no longer share the machine (access removed, or no longer owner or
    admin) counts as revoked.
    """
    if share.revoked_at is not None or not owner_can_share:
        return "revoked"
    if share.not_before is not None and now < share.not_before:
        return "not_yet"
    if now >= share.not_after:
        return "expired"
    if share.max_downloads is not None and share.downloads >= share.max_downloads:
        return "exhausted"
    return STATUS_AVAILABLE


def share_link(share_id: str) -> str:
    """The link to a share for named users. Public links are a token only the sharer has."""
    return f"{SHARE_URL}/s/{share_id}"
