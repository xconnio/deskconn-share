# Deskconn Share

The share service behind [share.deskconn.com](https://share.deskconn.com). Users share files,
folders, zips, video, audio and secrets as a link, to anyone who has it or to named people by
email. Content is never stored: the sender's machine sends it live, so it must be online.

This service keeps the share records (who, what, when, how many, revoked), decides whether a
download may start, logs in link holders for the router, and emails named recipients. It never
sees content or link secrets: links with a secret are passed on by the sharer, and the links it
emails have none, since named recipients log in.

- [SPEC.md](SPEC.md): link format, keys, RPCs, roles: the contract with the daemon, router and web.
- [PLAN.md](PLAN.md): the design and what's left, across repos.
- The recipient website is [deskconn-share-web](https://github.com/xconnio/deskconn-share-web).

## How it fits

Python + [XConn](https://github.com/xconnio/xconn), like
[deskconn-account-service](https://github.com/xconnio/deskconn-account-service). It joins
`com.deskconn` with CryptoSign and uses the account service's PostgreSQL database: it owns the
`share` schema there, with its own migrations, and only reads the account tables it needs
(users, desktops, desktop access, and users' public keys).

## Local development

Use Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), Make, and the account service's
local database (its `make db`).

```sh
make setup      # .venv, dependencies, and .env from example.env
make db-setup   # this service's database user and share schema (Postgres in Docker)
make migrate
make run
```

Fill in `.env` first: `DESKCONN_SHARE_PRIVATE_KEY` (`wick keygen` makes a key pair; the router
needs the public key) and, unless `X_DEBUG=true`, `RESEND_API_KEY`. With `X_DEBUG=true`, emails
are printed instead of sent.

Email templates live in `deskconn_share/email_templates.py`. Sync them to Resend with
`.venv/bin/python -m deskconn_share.email_templates`.

| Command | |
|---|---|
| `make lint` | ruff check and format check |
| `make format` | ruff format |
| `make test` | pytest |
| `make migration name="..."` | new Alembic migration from the models |
| `make build-docker` | multi-arch image `xconnio/deskconn-share` |
| `make run-docker` | run the image on the account service's `deskconn` network |

The Docker image runs `alembic upgrade head` before starting.

CI runs `make setup`, `make lint` and `make test` on pushes and pull requests to `main`.
