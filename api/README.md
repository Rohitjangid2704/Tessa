# tessa-api

The Tessa API is a FastAPI service. It stores targets, bundles, runs and findings, serves the web app and the Claude Code plugin, and starts workflows in Temporal. The worker in [`../worker`](../worker) runs those workflows.

This is the package behind `api/Dockerfile`, and the worker installs it as a path dependency, so both images need this folder to build.

## Run it

Postgres with pgvector and Temporal must be running first. See [guide 2](../docs/02-database-and-services.md).

```bash
cd api
uv sync
cp .env.example .env
uv run alembic upgrade head
uv run uvicorn tessa_api.main:app --reload --port 8000
```

`uv sync` installs Python 3.13 and the dependencies into `api/.venv`. Run `alembic upgrade head` again after every `git pull`.

| URL | What you get |
|---|---|
| <http://localhost:8000/health> | `200` when the API is alive |
| <http://localhost:8000/api/v1/docs> | Swagger UI with every endpoint |
| <http://localhost:8000/api/v1/openapi.json> | the OpenAPI document |

The full guide, with the worker and the Docker route, is [Backend: the API and the worker](../docs/03-backend.md).

## What is here

| Path | What it holds |
|---|---|
| `tessa_api/routers/` | the HTTP routes |
| `tessa_api/services/` | the logic behind the routes |
| `tessa_api/schemas/` | the request, response and bundle models |
| `tessa_api/db/` | the SQLAlchemy models |
| `tessa_api/auth/` | users, JWTs, personal tokens and the service key |
| `tessa_api/streams/` | the live event streams |
| `tessa_api/settings.py` | every `TESSA_*` setting |
| `alembic/` | the database migrations |
| `prompts/` | the versioned prompt templates that Claude Code receives |
| `scripts/` | helpers: `gen_secrets.py`, `dev_token.py`, `create_user.py`, `export_openapi.py`, `export_schemas.py` and more |
| `openapi.json` | the generated OpenAPI document |
| `tests/` | the unit and integration tests |

## Check it

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest -m "not integration"
```

The integration tests need the compose Postgres and Temporal, and read their settings from `.env.test`. Run them with `uv run pytest`.

## Keep these in step

- **A new or changed route** changes `openapi.json`: `uv run python scripts/export_openapi.py`, then `cd ../client && npm run api:types`.
- **A new or changed schema** changes the files in `../schemas/`: `uv run python scripts/export_schemas.py`.
- **A new or changed table** needs a migration in `alembic/versions/`.
- **A new, renamed or removed setting** needs the changes listed in [CONTRIBUTING.md](../CONTRIBUTING.md).

Settings are strict: an unknown `TESSA_*` key, in the file or in your shell, stops the process at startup.
