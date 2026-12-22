FROM docker.io/library/python:3.13-slim-bookworm AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,id=aiogram-bot-uv,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --no-install-workspace --package email-bot

COPY README.md LICENSE ./
COPY src/ src/
RUN --mount=type=cache,id=aiogram-bot-uv,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package email-bot

FROM docker.io/library/python:3.13-slim-bookworm
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=builder /app/.venv /app/.venv

COPY alembic.ini ./
COPY alembic/ alembic/
COPY entrypoint.sh ./
RUN chmod +x entrypoint.sh
ENTRYPOINT ["sh", "./entrypoint.sh"]

USER 10001:10001
CMD ["email-bot"]
