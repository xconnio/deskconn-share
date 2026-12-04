# Deskconn Share

The share service behind [share.deskconn.com](https://share.deskconn.com). Users share files,
folders, zips, video, audio and secrets as a link: public, with a token in the link, or for named
users, who log in to open it. Content is never stored: the sender's machine sends it live, so it
must be online. A shared folder is browsed live, as the Files app browses a machine, with thumbnails and
image, video and audio previews, and nothing outside it is reachable. Nobody is emailed; the sharer passes the link on.

This service keeps the share records (who, what, when, how many, revoked), decides whether a
download may start, and logs in public link holders for the router. It never sees content or a
public link's token.

- [SPEC.md](SPEC.md): link format, keys, RPCs, roles: the contract with the daemon, router and web.
- [PLAN.md](PLAN.md): the design and what's left, across repos.
- The recipient website is `share/` in [deskconn-web](https://github.com/xconnio/deskconn-web), deployed on its own.

## How it fits

Python + [XConn](https://github.com/xconnio/xconn), like
[deskconn-account-service](https://github.com/xconnio/deskconn-account-service). It joins
`com.deskconn` with CryptoSign and uses the account service's PostgreSQL database. The account
service owns the `share.shares` table and its migrations; this service has none. It writes
only `shares` and reads the account tables it needs (users, desktops, desktop access, and users'
public keys).

## Local development

Use Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), Make, and the account service's
local database with its migrations applied (its `make db`).

```sh
make setup      # .venv, dependencies, and .env from example.env
make db-setup   # this service's database user and its access (Postgres in Docker)
make run
```

Fill in `DESKCONN_SHARE_PRIVATE_KEY` in `.env` first: `wick keygen` makes a key pair, and the
router needs the public key.

| Command | |
|---|---|
| `make lint` | ruff check and format check |
| `make format` | ruff format |
| `make test` | pytest |
| `make e2e` | a real XConn router, the account service and this service, against Postgres in Docker ([tests/e2e/run.py](tests/e2e/run.py)) |
| `make build-docker` | multi-arch image `xconnio/deskconn-share` |
| `make run-docker` | run the image on the account service's `deskconn` network |

CI runs `make setup`, `make lint` and `make test` on pushes and pull requests to `main`.
