---
name: cli-first-tools
description: Use when working in this project on tasks involving Vite, TypeScript, Tailwind, FastAPI, Alembic, Pydantic, PostgreSQL, MinIO, Redis, Keycloak, httpx, Playwright, pytest, vitest, Testing Library, ruff, mypy, bandit, semgrep, eslint, or prettier. Forces CLI usage over library/SDK calls whenever an official CLI exists for the technology.
---

# CLI-First Tools

When this project requires any of the technologies listed below, **invoke the official CLI tool first**. Only fall back to library/SDK code when no CLI exists or the CLI cannot achieve the task.

## Why

This project (找工作机器人) is built on a stack where every layer ships an official CLI. CLIs give:
- Reproducible commands that can be pasted into Makefiles, CI, and runbooks.
- Output the user can read directly without me re-narrating.
- Less dependency surface in code — no need to import an SDK to do a one-shot operation.

If you write Python/TypeScript that wraps a CLI feature instead of calling the CLI, you are duplicating maintained behavior.

## Decision Procedure

Before generating code, importing a library, or scripting an HTTP call:

1. **Identify the technology** from the table below.
2. **Run the listed CLI** via the Bash tool. Prefer one-shot subcommands over interactive shells.
3. **Only if** the CLI is missing the capability OR you must embed the action inside long-running application code (e.g., a FastAPI request handler that needs runtime DB access), use the library/SDK.

If a task spans multiple technologies (e.g., "set up the dev DB schema"), chain the CLIs (`alembic upgrade head && psql -c '\dt'`) rather than writing a Python orchestrator.

## CLI Map

| Domain | Technology | CLI command(s) | Use for |
|---|---|---|---|
| Frontend build | Vite | `vite`, `vite build`, `vite preview` | dev server, prod build, preview |
| TypeScript | TS Compiler | `tsc`, `tsc --noEmit` | type-check, emit, watch |
| CSS | Tailwind CSS | `tailwindcss -i in.css -o out.css --watch`, `tailwindcss init` | build, init config |
| Backend | FastAPI | `fastapi dev`, `fastapi run` | dev server with reload, prod run |
| DB migrations | Alembic | `alembic revision --autogenerate -m`, `alembic upgrade head`, `alembic check`, `alembic current`, `alembic history` | generate / apply / verify migrations |
| Pydantic | pydantic | `python -m pydantic` (limited) — prefer `datamodel-code-generator` CLI for schema → model | OpenAPI / JSON-Schema → models |
| PostgreSQL | psql | `psql -c "..."`, `psql -f file.sql`, `\dt`, `\dx`, `\d+ table` | one-shot SQL, schema inspection, extension check |
| Object storage | MinIO Client | `mc alias set`, `mc ls`, `mc cp`, `mc mb`, `mc admin info` | bucket ops, server health |
| Cache | Redis | `redis-cli PING`, `redis-cli KEYS`, `redis-cli MONITOR`, `redis-cli FLUSHDB` | smoke tests, debugging, queue inspection |
| Identity | Keycloak | `kcadm.sh config credentials`, `kcadm.sh create realms`, `kcadm.sh get clients`, `kc.sh start`, `kc.sh export`, `kc.sh import` | realm config, user/client CRUD, server lifecycle |
| HTTP | httpx | `httpx <URL>` (CLI shipped with `pip install httpx[cli]`) | quick API probes during dev / smoke checks |
| Browser automation | Playwright | `playwright install`, `playwright codegen`, `playwright test`, `playwright show-report` | install browsers, record selectors, run E2E |
| Python tests | pytest | `pytest`, `pytest -k`, `pytest --lf`, `pytest --cov` | run / filter / re-run-failed / coverage |
| JS unit tests | vitest | `vitest run`, `vitest --watch`, `vitest --coverage` | run / watch / coverage |
| JS component tests | Testing Library | (no separate CLI) — invoked through `vitest run` | run via vitest |
| Python lint | ruff | `ruff check`, `ruff check --fix`, `ruff format` | lint / autofix / format |
| Python types | mypy | `mypy backend/`, `mypy --strict <path>` | type-check |
| Python security | bandit | `bandit -r backend/`, `bandit -ll` | security scan |
| Code patterns | semgrep | `semgrep --config auto`, `semgrep --config p/python` | rule-based static analysis |
| JS lint | eslint | `eslint .`, `eslint --fix` | lint / autofix |
| JS format | prettier | `prettier --check .`, `prettier --write .` | format check / write |

## When CLI Use Is Wrong

The CLI-first rule does **not** apply inside the application's runtime code:

- A FastAPI route handler needs the SQLAlchemy session, not `psql`.
- A background job that uploads a file uses the MinIO Python SDK, not `mc cp` shelled out.
- A Playwright Adapter that scrapes pages uses `playwright` Python bindings, not `playwright codegen`.

The rule **does** apply for:
- Dev workflow (start servers, run migrations, run tests, lint).
- One-shot scripts in `Makefile`.
- CI/CD steps.
- Smoke tests / health probes.
- Debugging during a session — prefer `redis-cli MONITOR` over writing a Python script.

## Anti-Patterns to Avoid

| Don't | Do |
|---|---|
| Write a Python script that opens a psycopg connection just to count rows | `psql -c "SELECT COUNT(*) FROM job_postings;"` |
| Import `subprocess` and shell out to `npm run build` from Python | Add a `Makefile` target that calls `vite build` directly |
| Spin up a FastAPI test client to hit `/health` | `httpx http://localhost:8000/health` |
| Write Python to apply Alembic migrations programmatically in a setup script | `alembic upgrade head` from `Makefile` |
| Generate TS types by hand from OpenAPI spec | `npx openapi-typescript openapi.json -o types.ts` |

## Makefile as Single Source

Every CLI invocation that runs more than once in this project must land in `Makefile`. If you find yourself typing the same multi-flag CLI command twice in a session, add it as a `make` target and reference that target.
