# MailPilot developer commands. Requires: docker, uv, node 20+.
.DEFAULT_GOAL := help
BACKEND := backend
FRONTEND := frontend
PROVIDER ?= anthropic
UV := cd $(BACKEND) && uv run

.PHONY: help setup dev down infra migrate seed test test-backend test-frontend lint format typecheck eval eval-real hash-password google-auth clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-16s %s\n", $$1, $$2}'

setup: ## Install backend + frontend deps and create .env from .env.example
	@test -f .env || cp .env.example .env
	cd $(BACKEND) && uv sync
	cd $(FRONTEND) && npm ci

dev: ## Start the full stack (postgres, redis, api, worker, beat, frontend) in mock mode
	@test -f .env || cp .env.example .env
	docker compose up --build

down: ## Stop the stack
	docker compose down

infra: ## Start only postgres + redis (for running the backend or tests on the host)
	docker compose up -d postgres redis

migrate: ## Apply database migrations
	$(UV) alembic upgrade head

seed: ## Insert sample emails as if they were ingested, and run them through the pipeline
	$(UV) python -m scripts.seed

test: test-backend test-frontend ## Run all tests

test-backend: ## Backend tests with coverage (needs `make infra`)
	$(UV) pytest --cov --cov-report=term-missing

test-frontend: ## Frontend unit tests
	cd $(FRONTEND) && npm test

lint: ## Lint + format check (ruff, eslint, prettier)
	$(UV) ruff check . ../eval && uv run ruff format --check . ../eval
	cd $(FRONTEND) && npm run lint && npm run format:check

format: ## Auto-format backend and frontend
	$(UV) ruff check --fix . ../eval && uv run ruff format . ../eval
	cd $(FRONTEND) && npm run format

typecheck: ## mypy + tsc
	$(UV) mypy app scripts
	cd $(FRONTEND) && npm run typecheck

eval: ## Run the evaluation suite with the mock provider (no credentials)
	$(UV) python ../eval/runner.py --provider mock

eval-real: ## Run the evaluation suite against a real model (PROVIDER=anthropic or groq)
	$(UV) python ../eval/runner.py --provider $(PROVIDER)

hash-password: ## Print a bcrypt hash for ADMIN_PASSWORD_HASH
	$(UV) python -m scripts.hash_password

google-auth: ## Run the Google OAuth installed-app flow and store the token locally
	$(UV) python -m scripts.google_auth

clean: ## Remove caches
	rm -rf $(BACKEND)/.pytest_cache $(BACKEND)/.mypy_cache $(BACKEND)/.ruff_cache $(BACKEND)/htmlcov
