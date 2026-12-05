# Tessa

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.13](https://img.shields.io/badge/python-3.13-3776AB.svg)
![Node 24+](https://img.shields.io/badge/node-24%2B-339933.svg)
![Next.js 16](https://img.shields.io/badge/Next.js-16-black.svg)
![Temporal](https://img.shields.io/badge/workflows-Temporal-141414.svg)
![Status: experimental](https://img.shields.io/badge/status-experimental-orange.svg)

**Tessa is an open-source QA harness that tests AI assistants and web apps from the outside, with Claude Code as the engineer who knows your code.**

Point Tessa at a QA deployment of any web app or API. Claude Code reads your repo and tells Tessa what the app does. Tessa then plans the tests, runs them through real HTTP calls and a real browser you can watch live, grades every step and hands the failures back to Claude Code to explain and fix.

**Contents:** [What it does](#what-it-does) · [Feature status](#feature-status) · [How it works](#how-it-works) · [Quick start](#quick-start) · [Documentation](#documentation) · [Contributing](#contributing) · [License](#license)

Tessa calls your app the way a user or client would: HTTP requests, streams, WebSockets, GraphQL and a real browser you can watch live. It plans the tests, runs them, grades every step and reports what broke. It never needs access to your source code. The repo-aware work (reading the code, writing test bundles, explaining failures, fixing bugs) is done by Claude Code on your own machine.

> **Status: early and experimental.** The core loop (targets, bundles, the catalog, runs over HTTP and the browser, grading, findings) has been run end to end. Many later features were written but have not yet been tested end to end. Expect rough edges, and please open an issue when something breaks.

## What it does

- **Learns your app from a bundle.** Claude Code reads your repo and writes a `tessa/` folder: a manifest of features, roles and interfaces, an env template, seed data, reference SQL queries and UI flows.
- **Shows you what it can test.** You upload the bundle and Tessa turns it into a catalog. You pick the features, roles and depth.
- **Runs the tests.** Runs are durable Temporal workflows. API steps and real Chromium browser sessions run in parallel, and the browser tiles stream live to the web app.
- **Grades every step.** Grading goes in tiers: code checks first, then a small local model (Laya) for short texts, then an LLM judge, then a human. "Uncertain" is its own verdict and never counts as a pass.
- **Reports findings.** Failures become de-duplicated findings with a repro, a transcript and screenshots. Claude Code can explain a finding, fix it on a branch and re-run only that scenario.
- **Measures the suite itself.** Mutation testing, flakiness tracking, judge-versus-human agreement, schedules, reports and Slack notifications.

## Feature status

| Status | Meaning |
|---|---|
| **Stable** | The smoke test, [`deploy/smoke/core_loop.py`](deploy/smoke/core_loop.py), walks it against a running stack and the demo app with a known defect. CI runs the smoke test on every push |
| **Experimental** | Wired from the web app and the API to the worker, but not yet run end to end |
| **Removed** | Taken out on purpose |

| Feature | Status |
|---|---|
| One-command start with `docker compose up`, and the demo button | Experimental |
| The trust block on the run report, on the home page and in `report.v1.json` | Experimental |
| Targets, environment values and health checks | Stable |
| Bundles: upload, validation and the completeness score | Stable |
| Catalog, plans, and scenario review with dry runs | Stable |
| Seeds, the seed gate and oracles (reference SQL) | Stable |
| Runs over HTTP and in a real browser, with steps and artifacts | Stable |
| Grading by code checks, oracle comparisons, database checks and the LLM judge | Stable |
| Findings with a repro, an explanation, status changes and a re-run of one scenario | Stable |
| Live run events and personal tokens | Stable |
| Runs over SSE, WebSocket and GraphQL | Experimental |
| Laya, the local model for short texts (the smoke test checks it only when Laya is running) | Experimental |
| Invariant packs and attack packs for AI assistants | Experimental |
| The live browser view in the web app | Experimental |
| API fuzzing and accessibility checks | Experimental |
| The Claude Code plugin and its skills | Experimental |
| Mutation testing, flakiness tracking, labels and judge-versus-human agreement | Experimental |
| Schedules, reports, retention and Slack notifications | Experimental |
| The commit gate in [`deploy/ci/`](deploy/ci/) | Experimental |
| The `tessa` command line (validate and run without the platform) | Experimental |
| The Kubernetes manifests, which have not been applied to a real cluster | Experimental |
| Explorer, simulators and red team | Removed |
| Traffic replay and contract checks | Removed |
| Importing a bundle from a source, judge fitting and label export | Removed |
| Teams and team budgets | Removed |
| Email notifications, and the `webhook`, `cli` and `pipeline` steps | Removed |

The removed features needed Tessa to call a model to generate something: scenarios, explorer moves, simulated users or attacks. Tessa's own models only judge, and generating is left to Claude Code on your machine. See the [design rules](docs/08-how-it-works.md#design-rules).

## How it works

```mermaid
flowchart LR
    T[Tessa web app] -- "1. prompt" --> C[Claude Code in your repo]
    C -- "2. tessa/ bundle" --> B[Tessa API: bundle intake]
    B -- "3. catalog: pick features" --> P[Plan]
    P --> W[Temporal worker: HTTP, SSE, WS, GraphQL, browser]
    W -- "requests and clicks" --> S[Your app]
    W --> G[Grading: code, Laya, LLM judge, human]
    G --> F[Findings and reports]
    F -- "4. explain and fix" --> C
```

1. Tessa writes a **prompt** for you.
2. Claude Code, open in your repo, does the repo work and returns a **bundle**. With the Tessa plugin, Claude Code calls Tessa directly and nothing is copied by hand.
3. Tessa validates the bundle, plans, runs, grades and reports.
4. Findings go back to Claude Code to explain and fix.

Tessa never holds your repo or your secrets in the clear. Bundles carry placeholders, and the real values live in an encrypted store.

| Part | Folder | Stack |
|---|---|---|
| Web app | [`client/`](client/) | Next.js 16, React, Tailwind, shadcn/ui |
| API | [`api/`](api/) | FastAPI, Python 3.13, SQLAlchemy, Alembic |
| Worker | [`worker/`](worker/) | Temporal Python SDK, Playwright, Schemathesis |
| Database and stack | [`compose.yaml`](compose.yaml) | Docker Compose: Postgres 17 with pgvector, Temporal and the services above |
| Demo app | [`demo/`](demo/) | FastAPI, the app that the demo tests |
| Claude Code plugin | [`plugin/`](plugin/) | TypeScript MCP server, skills and hooks |
| Published formats | [`schemas/`](schemas/) | JSON Schemas for bundles, scenarios, findings and more |

## Quick start

You need only [Docker](https://docs.docker.com/get-docker/) with Compose. From a fresh clone:

```bash
git clone https://github.com/Rohitjangid2704/Tessa.git && cd Tessa
docker compose up
```

The first start gets the images, generates the secrets that must match across services, applies the migrations and starts Postgres, Temporal, the API, the worker, the web app and a small demo app. It needs no file edits. Open <http://localhost:3000> and sign in with the local admin account:

| Email | Password |
|---|---|
| `admin@tessa.local` | `dev-only-admin-password-1` |

On an empty home page press **Try the demo**. Tessa creates a target for the demo app, uploads its bundle, runs the suite and ends on a real finding: the demo's rooms list ignores its status filter. The run report ends with a [trust block](#how-far-to-trust-a-verdict).

These credentials are for a local machine only. Change them in `.env` (copy `.env.example`) before anyone else can reach your Tessa (see [Accounts and secrets](docs/05-accounts-and-secrets.md)). `docker compose pull` fetches the published images first. `docker compose up --build` builds them from your checkout instead, which is also the way until the first images are published.

### Test your own app

The shortest way is the Claude Code plugin. It lets Claude Code read your repository, write the bundle, upload it, run the suite and explain the failures, all through Tessa's API:

1. In the web app open Settings, Tokens and create a personal token.
2. In Claude Code run `claude plugin marketplace add https://github.com/Rohitjangid2704/Tessa`, then `claude plugin install tessa@tessa`, and enter `http://localhost:8000` and the token when asked.
3. In your app's repository run `/tessa:connect`, then `/tessa:discover`.

Without the plugin you can copy the prompt from the target page into Claude Code and upload the bundle it writes. [Using Tessa with Claude Code](docs/07-claude-code.md) has both routes. To run the services from source, for example to work on Tessa itself, read the [development guide](docs/10-development.md).

### Run without the server

The `tessa` command runs a bundle against a URL with no Tessa database and no Temporal. It is part of the worker package:

```bash
cd worker && uv sync
uv run tessa validate ../demo/bundle/tessa --env-file ../demo/bundle/local.env
uv run tessa run ../demo/bundle/tessa --base-url http://127.0.0.1:8600 --env-file ../demo/bundle/local.env
```

It grades with code checks only and writes `report.json` and `junit.xml` to `tessa-results/`. The exit code is 0 when all scenarios pass, 1 when one fails, 2 when one is uncertain or skipped and 3 on an error. See [Run without the server](docs/11-run-without-the-server.md).

### How far to trust a verdict

Every run report, and the home page, ends with one block that says how far the verdicts can be believed:

| Measure | What it tells you |
|---|---|
| Suite power | the share of known bugs the suite kills, with the date of the last mutation run |
| Judge agreement | Cohen's kappa of the LLM judge against human labels, with the number of labels behind it |
| Verdicts by tier | how many verdicts code, Laya, the judge and people decided, and how many are still uncertain |
| Pass^k and flaky rate | how many scenarios passed all k attempts, and how many flipped |

`report.v1.json` carries the same block under `trust`.

## Documentation

Read the step-by-step guides in [`docs/`](docs/README.md):

1. [Requirements](docs/01-requirements.md)
2. [Database and services](docs/02-database-and-services.md): Postgres, Temporal and Laya
3. [Backend](docs/03-backend.md): the API and the worker
4. [Frontend](docs/04-frontend.md): the web app
5. [Accounts and secrets](docs/05-accounts-and-secrets.md): the login, users, keys and production settings
6. [Using Tessa](docs/06-using-tessa.md): from your first target to your first findings
7. [Using Tessa with Claude Code](docs/07-claude-code.md): the plugin and its skills
8. [How it works](docs/08-how-it-works.md): architecture and design rules
9. [Troubleshooting](docs/09-troubleshooting.md)
10. [Development guide](docs/10-development.md): the services from source, one terminal each
11. [Run without the server](docs/11-run-without-the-server.md): the `tessa` command line
12. [Preview runs](docs/12-preview-runs.md): prove a fix on the pull request's own deployment
13. [Keeping the suite current](docs/13-keeping-the-suite-current.md): proposals from history, a bundle that follows the code, repaired scenarios

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem, follow [SECURITY.md](SECURITY.md) and don't open a public issue.

## License

[MIT](LICENSE)
