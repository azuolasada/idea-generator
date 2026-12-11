.DEFAULT_GOAL := help
.PHONY: help setup lint fmt test ci run logs

help:  ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'


lint:  ## Ruff (lint + format check) + pyright
	uv run ruff check .
	uv run ruff format --check .
	uv run pyright src

fmt:  ## Auto-fix lint issues and format code
	uv run ruff check --fix .
	uv run ruff format .
test:  ## Run unit tests
	uv run pytest

ci: ## Run CI pipeline
	$(MAKE) lint
	$(MAKE) test

run:  ## Run the app in Docker
	docker compose up -d --build

logs:  ## Follow logs
	docker compose logs
