FROM python:3.15-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies first (cached unless pyproject/uv.lock change)
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project

# Then the project itself (editable, so config.py's PROJECT_ROOT resolves to /app)
COPY src ./src
COPY prompts ./prompts
COPY config.toml ./
RUN uv sync --locked --no-dev

# Run as non-root
RUN useradd --create-home app && mkdir -p /app/ideas && chown -R app:app /app
USER app

CMD ["python", "src/main.py"]
