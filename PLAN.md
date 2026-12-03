# Deskconn Share: Plan

Share files, folders, zips, video, audio and secrets as a link to `share.deskconn.com`: public
(anyone who has the link) or for named users (only they can open it, logged in). Nobody is
emailed: the sharer passes the link on. Download rules in any combination: a time window, an
expiry, a download count.

**Nothing is stored on a server.** Content is sent live from the sender's machine (its desk
daemon), so that machine must be online for a download to work. The share service stores
metadata only: who, what, when, how many, revoked. The exact contract is [SPEC.md](SPEC.md).

## Repos

| Repo | What | Status |
|---|---|---|
| `deskconn-share` (this repo) | Share service: rules and RPCs over the shares table | done |
| `xconn` | Router: ticket logins checked by an RPC | done on branch `router-ticket-auth`, not merged or released |
| `deskconn-account-service` | Owns `share.shares` and its migration; `cryptosign.verify` gives named users `share:guest` | done on branch `share-recipients`, not merged |
| `deskconn/deploy/cloud-router/router.yaml` | Roles and logins for shares (snippet in SPEC.md) | waits for the XConn release |
| `deskconn` | Daemon serves shares; `desk share` creates and manages them | done on branch `share`, not merged |
| `deskconn-web` `share/` | `share.deskconn.com`, desktop and mobile | to do |
| `deskconn-web-app` | "Share…" in the file browser, "My shares" | to do |

## Flow

```
recipient (share.deskconn.com) ──XConn router (relay only)──► sender's desk daemon ──► file / secret
                               └──── direct (WebRTC) when possible ────┘
```

## Two kinds of share

- **Public:** `https://share.deskconn.com/#<token>`. Token authentication, no account needed. The
  token packs the share id and a secret into one opaque string, in the fragment, which browsers
  never send to a server; the ticket login and the content key derive from it.
- **Named users:** `https://share.deskconn.com/s/<id>`. Valid only for those users: they log in,
  and both ends sign the key exchange with their Deskconn login keys (the user's and the
  machine's). Anyone else with the link gets nothing.

Either way the router only relays ciphertext it can't read or alter.

## Rules

| Rule | Meaning |
|---|---|
| `not_before` / `not_after` | The time window when downloads may start; `not_after` defaults to 7 days |
| `max_downloads` | 1, N, or unlimited; secrets default to 1 |
| `recipients` | Empty: public. User emails: only those users, logged in |

- Rules are checked when a download starts; a started download may finish after the window.
- One download is one `share.open` session, seeks in a video included. It is counted at the
  start, under a row lock so concurrent downloads can't pass a limit, and given back if the
  transfer fails.
- Only a machine's owner and admins may share its files. If the sharer loses that, their shares
  stop working (status `revoked`).
- Only paths inside the user's home (or configured roots) may be shared, never `~/.ssh`,
  `~/.gnupg` or `~/.deskconn`; symlinks out of a shared folder are skipped.
- A user may have at most 1000 active shares.
- Expired and revoked shares are deleted after 90 days, when their owner next creates a share.
- Deleting an account takes its email off shares, so a new account with that email can't open them.

## Types of content

- **File**: the existing file-transfer stream.
- **Folder**: browsed live, one folder at a time, its listing streamed as it's read, with
  thumbnails and previews; each file saved as it streams. Only the shared folder is reachable.
- **Zip file**: sent as is.
- **Video / audio**: previewed through byte-range reads served by a service worker, so seeking works.
- **Secret**: returned encrypted in the `share.open` response. One download by default.

## Share service (`deskconn-share`)

- Python + xconn, set up like `deskconn-account-service`. Own process, WAMP authid and role.
- Uses the account service's Postgres database. The account service owns `share.shares` and
  its migrations; this service has none. It reads `users`, `desktops`, `desktop_user_access`,
  `principals` and `devices`, and writes only `shares`. `sql/setup.sql` (`make db-setup`) creates
  its database user with exactly that access.
- Tells recipients whether the sender's machine is online (`wamp.session.count` on the machine's role).

## Daemon and CLI (`deskconn`)

- Shares survive daemon restarts: kept in `~/.deskconn/shares.json` (0600) on the sender's own
  machine. On connecting the daemon calls `share.sync` to drop shares revoked or expired while
  it was away.
- `share.open`: check the ticket or the recipient's signature, call `share.authorize`, stream
  the content; `share.release` if the transfer fails.
- Must reproduce the key vectors in SPEC.md (Go).

```sh
desk share <path> [--for a@x.com,b@y.com] [--downloads N] \
                  [--not-before T] [--not-after T | --expires 7d] [--zip]
echo "db-pass" | desk share secret [--for ...] [--downloads N]
desk share ls
desk share revoke <id>
```

`desk share` prints the link to pass on. Recipients always download through
`share.deskconn.com`; there is no CLI download.

## Website (`deskconn-web`'s `share/`): desktop and mobile

- **Start with a mobile spike** on real devices, before the rest: WebTransport in iOS Safari,
  and the largest download a service worker can stream to disk there. It decides how much of
  the site works on phones.
- Target **mobile browsers as well as desktop**: iOS Safari and Android Chrome are first-class.
  Responsive layout, touch-sized controls, no hover-only actions.
- Pages: open link → log in for a `/s/<id>` link → details (name, size, sender, online) →
  download, preview, or reveal a secret. "Shared with me" from `share.received`.
- Clear messages for: sender offline, available from …, expired, download limit reached,
  revoked, not on the recipient list.
- Reuse the WASM engine and the WebTransport/WebRTC connection code from `deskconn-web-app`;
  must reproduce the key vectors in SPEC.md.
- **WebTransport is required** (the router has no WebSocket transport). Browsers without it get
  a "browser not supported" page that names supported browsers.
- Media previews use the device's native player controls on mobile.

## Left to decide or do outside these repos

- **Ticket login flooding:** each attempt costs the share service one primary-key lookup.
  Tickets can't be guessed, but a flood should be limited per client address at the router's
  edge; XConn's router has no such limit today.

## Phases

1. ~~Spec~~: [SPEC.md](SPEC.md).
2. ~~XConn ticket RPC authentication~~: branch `router-ticket-auth`; merge and release next.
3. ~~Share service~~: this repo.
4. ~~Account service: named recipients' login~~: branch `share-recipients`.
5. **`router.yaml`**, after the XConn release.
6. ~~Daemon + `desk share`~~: `deskconn` branch `share`.
7. **The share site** (`deskconn-web`'s `share/`), starting with the mobile spike.
8. **Creating shares in `deskconn-web-app`.**
