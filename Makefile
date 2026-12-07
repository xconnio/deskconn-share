.PHONY: install_uv setup format lint test e2e e2e-stack clean run db-setup build-docker push-docker run-docker

IMAGE := xconnio/deskconn-share
VERSION := $(shell git describe --tags --always 2>/dev/null || echo dev)
# The account service's Postgres container, from its docker-compose.
POSTGRES_CONTAINER ?= deskconn-account-service-postgres

-include .env
export $(shell sed 's/=.*//' .env 2>/dev/null || true)

install_uv:
	@if ! command -v uv >/dev/null 2>&1; then \
		curl -LsSf https://astral.sh/uv/install.sh | sh; \
	fi

setup: install_uv
	[ -f .env ] || cp example.env .env
	uv venv
	uv pip install -e .[test] -U

format:
	./.venv/bin/ruff format .

lint:
	./.venv/bin/ruff check .
	./.venv/bin/ruff format --check .

test:
	./.venv/bin/pytest -v

# Real router + account service + this service, against Postgres in Docker. See tests/e2e/run.py.
e2e:
	./.venv/bin/python tests/e2e/run.py

# The real daemon, desk share and the share site in Chrome too (see tests/e2e/stack.py).
e2e-stack:
	./.venv/bin/python tests/e2e/stack.py

clean:
	rm -rf *.egg-info build .venv

run:
	@test -n "$(DESKCONN_SHARE_PRIVATE_KEY)" || { echo "DESKCONN_SHARE_PRIVATE_KEY is empty"; exit 1; }
	./.venv/bin/python main.py

# Creates this service's database user in the account service's database, after the account
# service's migrations (which create share.shares).
db-setup:
	docker exec -i $(POSTGRES_CONTAINER) psql -v ON_ERROR_STOP=1 -U postgres -d deskconn_account_service \
		-v share_db_user="$(SHARE_DB_USER)" -v share_db_password="$(SHARE_DB_PASSWORD)" < sql/setup.sql

DOCKER_BUILD := docker buildx build -t $(IMAGE):$(VERSION) -t $(IMAGE):latest

build-docker:
	$(DOCKER_BUILD) --platform linux/amd64,linux/arm64 .

push-docker:
	@[ "$$CI" = true ] || { echo "push-docker only runs in CI"; exit 1; }
	$(DOCKER_BUILD) --platform linux/amd64,linux/arm64 --push .

run-docker:
	docker compose up deskconn-share
