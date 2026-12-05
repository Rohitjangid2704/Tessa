# 10. Development guide

This guide runs the services from source, one terminal each. Use it to work on Tessa itself. To only use Tessa, run `docker compose up` (see the [README](../README.md)).

You need Docker, [uv](https://docs.astral.sh/uv/), Node 24.20 or newer and the [Temporal CLI](https://docs.temporal.io/cli). Run each block from the repository root, each in its own terminal:

```bash
# 1. Database
cp .env.example .env
docker compose up -d --wait postgres

# 2. Temporal (leave it running)
mkdir -p deploy/data
temporal server start-dev --db-filename deploy/data/temporal.db

# 3. API (leave it running)
cd api && uv sync && cp .env.example .env
uv run alembic upgrade head
uv run uvicorn tessa_api.main:app --reload --port 8000

# 4. Worker (leave it running)
cd worker && uv sync && cp .env.example .env
uv run playwright install chromium
uv run python -m tessa_worker.main

# 5. Web app (leave it running)
cd client && npm install && cp .env.example .env.local
npm run dev
```

Open <http://localhost:3000> and sign in with the local admin account from the README.

## The demo app from source

```bash
cd demo && uv sync
FAKE_TARGET_DSN=postgresql://seed_rw:dev-only-seed-rw-password@127.0.0.1:5440/truth_fixture \
  uv run python -m tessa_demo --port 8600 --database --defect dirty_filter_ignored
```

Set `TESSA_DEMO_URL=http://127.0.0.1:8600` in `api/.env` to get the demo button, and give the demo app `DEMO_PUBLIC_URL`, `DEMO_TRUTH_DSN` and `FAKE_TARGET_DSN` so that it can describe its environment to Tessa at `/qa/environment`.

## The web app without the backend

```bash
cd client && npm install && cp .env.example .env.local && npm run dev:mock
```

It starts a mock API.

## Checks

[CONTRIBUTING.md](../CONTRIBUTING.md) lists the checks that CI runs. The smoke test walks the whole core loop against a running stack: `uv run --project api python deploy/smoke/core_loop.py`.

Next: [Troubleshooting](09-troubleshooting.md)
