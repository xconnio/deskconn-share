import hashlib
import hmac
import os
import threading
from datetime import datetime, timedelta, timezone

import resend
from dotenv import load_dotenv

from deskconn_share import uris

load_dotenv()

CLOUD_REALM = "com.deskconn"

ROLE_USER = "user:cryptosign"
ROLE_ROUTER = "xconnio:deskconn:router"
# Anonymous recipients, on com.deskconn and on the sender's machine realm (ticket login).
ROLE_SHARE_GUEST = "share:guest"
# A machine's daemon on com.deskconn is xconnio:deskconn:desktop:<its authid>.
ROLE_DESKTOP_PREFIX = "xconnio:deskconn:desktop:"

TOPIC_SHARE_REVOKE = "com.deskconn.desktop.{machine_id}.share.revoke"

SHARE_URL = os.getenv("DESKCONN_SHARE_URL", "https://share.deskconn.com").rstrip("/")
DEFAULT_TTL = timedelta(days=7)
# Expired and revoked shares are kept this long (owners see them in share.list), then deleted.
PURGE_AFTER = timedelta(days=90)

# Machine access roles that may share the machine's files.
SHARING_ROLES = ("owner", "admin")

# share.create emails each recipient: cap how many emails one user can make us send.
EMAIL_LIMITS = ((timedelta(hours=1), 100), (timedelta(days=1), 500))

STATUS_AVAILABLE = "available"
STATUS_ERRORS = {
    "revoked": uris.ERROR_SHARE_REVOKED,
    "not_yet": uris.ERROR_SHARE_NOT_YET_AVAILABLE,
    "expired": uris.ERROR_SHARE_EXPIRED,
    "exhausted": uris.ERROR_SHARE_EXHAUSTED,
}

EMAIL_FROM = "Deskconn <noreply@deskconn.com>"
EMAIL_TEMPLATE_SHARE = "deskconn-share"

X_DEBUG = os.getenv("X_DEBUG", "false").lower() in ("true", "1", "yes", "on")

if not X_DEBUG:
    resend.api_key = os.getenv("RESEND_API_KEY") or None
    if resend.api_key is None:
        raise ValueError("'RESEND_API_KEY' missing in environment variables.")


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
    """The link to a share for named recipients. Shares to anyone with the link add #<secret>."""
    return f"{SHARE_URL}/s/{share_id}"


def send_share_email(to: str, sender: str, name: str, link: str) -> None:
    params: resend.Emails.SendParams = {
        "from": EMAIL_FROM,
        "to": [to],
        "template": {"id": EMAIL_TEMPLATE_SHARE, "variables": {"SENDER": sender, "NAME": name, "LINK": link}},
    }
    threading.Thread(target=send_email, args=(params,)).start()


def send_email(params: resend.Emails.SendParams) -> None:
    if X_DEBUG:
        print(f"[X_DEBUG] {params['template']['id']} email to {params['to']}: {params['template']['variables']}")
        return
    try:
        resend.Emails.send(params)
    except Exception as e:
        print("Failed to send email, reason:", e)
