.DEFAULT_GOAL := help
.PHONY: help setup lint fmt test test-unit test-integration ci run logs db db-stop start

# Load .env (DATABASE_URL, API keys) for local runs when it exists; CI has none
ENV_FILE := $(if $(wildcard .env),--env-file .env)

help:  ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'


lint:  ## Ruff (lint + format check) + pyright
	uv run ruff check .
	uv run ruff format --check .
	uv run pyright src

fmt:  ## Auto-fix lint issues and format code
	uv run ruff check --fix .
	uv run ruff format .
test:  ## Run all tests (integration ones are skipped without DATABASE_URL)
	uv run $(ENV_FILE) pytest

test-unit:  ## Run only unit tests (no Docker needed)
	uv run pytest -m "not integration"

test-integration: db  ## Start Postgres, then run only the DB integration tests
	uv run $(ENV_FILE) pytest -m integration

ci: ## Run CI pipeline
	$(MAKE) lint
	$(MAKE) test

run:  ## Run the app in Docker
	docker compose up -d --build

logs:  ## Follow logs
	docker compose logs

db:  ## Start only Postgres in Docker and wait until it is ready
	docker compose up -d --wait db

db-stop:  ## Stop Postgres (data is kept)
	docker compose stop db

start: db  ## Run the code on this machine against the Postgres in Docker
	uv run $(ENV_FILE) python src/main.py
