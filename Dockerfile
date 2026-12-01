FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml README.md main.py alembic.ini /app/
COPY deskconn_share/ /app/deskconn_share/
COPY alembic/ /app/alembic/

RUN uv venv && uv pip install . -U

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

COPY --from=builder /app /app

CMD ["sh", "-c", "alembic upgrade head && python main.py"]
