# Phase 0 — Repository Skeleton & Infrastructure Bootstrap

## Goal
Set up the complete project directory tree, dependency files, docker-compose infrastructure, and initialization scripts so that `docker compose up -d` brings all services to healthy state.

## Directory Tree Required
```
找工作机器人/
├── docker-compose.yml
├── .env.example                       # 12+ placeholder vars
├── Makefile
├── .gitignore
├── .pre-commit-config.yaml
├── frontend/
│   ├── package.json
│   ├── pnpm-lock.yaml
│   ├── vite.config.ts
│   ├── tsconfig.json
│   ├── tailwind.config.ts
│   └── src/
│       ├── main.tsx
│       ├── app/
│       ├── components/
│       ├── pages/
│       ├── lib/
│       └── styles/
├── backend/
│   ├── pyproject.toml
│   ├── poetry.lock
│   ├── alembic.ini
│   ├── alembic/
│   │   ├── env.py
│   │   └── versions/
│   └── app/
│       ├── main.py                    # FastAPI instance + lifespan
│       ├── core/                      # config, exceptions, logging, security
│       ├── db/                        # session, base
│       ├── models/                    # SQLAlchemy ORM
│       ├── schemas/                   # Pydantic
│       ├── auth/                      # OIDC + local admin
│       ├── api/                       # FastAPI routers
│       ├── adapters/                  # 6 site adapters
│       ├── rag/                       # embedder / ingestor / retriever / expirator / dedup
│       ├── content_trio/              # planner/generator/evaluator + orchestrator
│       ├── services/                  # minio_client / resume_parser
│       ├── jobs/                      # APScheduler tasks
│       ├── startup/                   # startup checks
│       └── utils/
├── infra/
│   ├── postgres/init.sql              # CREATE EXTENSION vector
│   ├── keycloak/realm.json
│   ├── embed-server/Dockerfile
│   └── nginx/
├── tests/
│   ├── unit/
│   ├── integration/
│   └── e2e/
└── docs/
```

## Tasks

### T0.1 — Create directory tree
All empty directories with `.gitkeep` files. Must match the plan Section 4 exactly.

### T0.2 — Backend pyproject.toml + poetry.lock
Python 3.11 project with dependencies:
- fastapi, uvicorn, sqlalchemy[asyncio]>=2.0, alembic, pydantic>=2.0, pgvector, asyncpg
- httpx, playwright, python-dotenv, structlog, python-jose, bcrypt
- redis, boto3 (MinIO), apscheduler, openai
- pdfplumber, python-docx
- dev: ruff, mypy, bandit, pytest, pytest-asyncio, httpx-vcr

`poetry install` must succeed.

### T0.3 — Frontend package.json + pnpm-lock.yaml
React 18 + Vite + TypeScript + TanStack Query + Tailwind + shadcn/ui.
`pnpm install` must succeed.

### T0.4 — docker-compose.yml
Services: PostgreSQL 16 (with pgvector), MinIO, Keycloak 24, Redis 7, Embed server, Backend, Frontend.
All services must reach healthy state.

### T0.5 — PG init SQL
`infra/postgres/init.sql` with `CREATE EXTENSION IF NOT EXISTS vector;`

### T0.6 — Keycloak realm preset
Pre-configured realm with client + admin account.

### T0.7 — Embed server Dockerfile
text-embeddings-inference + bge-m3, 1024-dim embeddings.

### T0.8 — Root .env.example
Placeholder variables for:
- All 3 harness agent API_KEY / BASE_URL / MODEL
- All 4 content agent (content planner/gen/eval + bot built-in)
- PostgreSQL: POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_DB, POSTGRES_HOST, POSTGRES_PORT
- Redis: REDIS_URL
- MinIO: MINIO_ROOT_USER, MINIO_ROOT_PASSWORD, MINIO_ENDPOINT, MINIO_BUCKET
- Keycloak: KEYCLOAK_URL, KEYCLOAK_REALM, KEYCLOAK_CLIENT_ID, KEYCLOAK_CLIENT_SECRET
- Embed server: EMBED_SERVER_URL
- Sentry: SENTRY_DSN (optional placeholder)
- Local admin: LOCAL_ADMIN_EMAIL, LOCAL_ADMIN_PASSWORD

### T0.9 — Makefile
Commands: help, up, down, migrate, test, lint, dev, harness:build, harness:bugfix, harness:smoke-test, openapi

### T0.10 — .gitignore + pre-commit
Comprehensive .gitignore. `.pre-commit-config.yaml` with ruff, mypy, bandit, eslint, prettier.

### T0.11 — README.md
Quick start guide: prerequisites, env setup, `make up`, verify `/health`.

## Acceptance Criteria
- AC1: `tree -L 3` matches plan Section 4
- AC2: `cd backend && poetry install` succeeds
- AC3: `cd frontend && pnpm install` succeeds
- AC4: `docker compose up -d` all healthy
- AC5: `psql -c "\dx"` shows pgvector extension
- AC6: `curl http://localhost:8080/embed` works (1024-dim)
- AC7: `.env.example` has 20+ placeholder vars
- AC8: `make help` lists all targets
- AC9: `pre-commit run --all-files` passes
- AC10: README is followable to reproduce dev env
