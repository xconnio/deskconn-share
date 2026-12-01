.PHONY: install_uv setup format lint test clean run migration migrate db-setup build-docker run-docker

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

clean:
	rm -rf *.egg-info build .venv

run:
	@test -n "$(DESKCONN_SHARE_PRIVATE_KEY)" || { echo "DESKCONN_SHARE_PRIVATE_KEY is empty"; exit 1; }
	./.venv/bin/python main.py

migration:
	./.venv/bin/alembic revision --autogenerate -m "$(name)"

migrate:
	./.venv/bin/alembic upgrade head

# Creates this service's database user and share schema in the account service's database.
db-setup:
	docker exec -i $(POSTGRES_CONTAINER) psql -v ON_ERROR_STOP=1 -U postgres -d deskconn_account_service \
		-v share_db_user="$(SHARE_DB_USER)" -v share_db_password="$(SHARE_DB_PASSWORD)" \
		-v account_service_db_user="$(ACCOUNT_SERVICE_DB_USER)" < sql/setup.sql

build-docker:
	docker buildx build -t $(IMAGE):$(VERSION) -t $(IMAGE):latest --platform linux/amd64,linux/arm64 .

run-docker:
	docker compose up deskconn-share
