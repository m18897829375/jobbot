.PHONY: lint test migrate dev harness-build harness-bugfix harness-smoke-test harness:build harness:bugfix harness:smoke-test help

help:
	@echo "make lint              - Run linters (ruff + mypy + bandit)"
	@echo "make test              - Run backend tests"
	@echo "make migrate           - Run alembic migrations"
	@echo "make dev               - Start FastAPI dev server"
	@echo "make harness:build BRIEF=path/to/brief.md     - Run code harness (build mode)"
	@echo "make harness:bugfix BUG=path/to/bug-report.json - Run code harness (bugfix mode)"
	@echo "make harness:smoke-test                        - Run smoke test"

lint:
	cd backend && ruff check .
	cd backend && mypy .
	cd backend && bandit -r .

test:
	cd backend && pytest

migrate:
	cd backend && alembic upgrade head

dev:
	cd backend && fastapi dev main.py

harness:build harness-build:
	cd code_harness && poetry run python cli.py build --brief "$(BRIEF)"

harness:bugfix harness-bugfix:
	cd code_harness && poetry run python cli.py bugfix --bug "$(BUG)"

harness:smoke-test harness-smoke-test:
	cd code_harness && poetry run python smoke_test.py
