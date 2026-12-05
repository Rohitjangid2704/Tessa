# 11. Run without the server

The `tessa` command runs a `tessa/` bundle against a URL from your terminal or from CI. It needs no Tessa database, no Temporal, no API, no web app and no worker process. It reads the bundle from disk, runs the scenarios, grades the steps with code checks and writes the result to a folder.

The command is experimental. It uses the same step loop and the same code checks as a platform run.

## When to use it

Use the command when you want a fast answer and no history:

- a check in CI on every pull request,
- a try-out of a bundle that Claude Code just wrote, before you upload it,
- a run on a machine that cannot run Postgres and Temporal.

Move to the platform (see [Using Tessa](06-using-tessa.md)) when you need the things the command does not have. [The last section](#what-the-command-does-not-have) lists them.

## Install

The command is part of the worker package. You need [uv](https://docs.astral.sh/uv/) and Python 3.13. From the repository root:

```bash
cd worker && uv sync
uv run tessa --help
```

From the repository root you can also run `uv run --project worker tessa ...`. `python -m tessa_worker.cli` does the same. Scenarios that use a real browser need Chromium: `uv run playwright install chromium`. If Chromium cannot be started, the browser scenarios end as skipped and the report says so.

## Validate a bundle

```bash
uv run tessa validate ../demo/bundle/tessa --env-file ../demo/bundle/local.env
```

```
tessa validate PATH [--env-file FILE] [--json]
```

`PATH` is the `tessa/` folder or its parent folder. The command checks the bundle with the same models that the API uses when you upload one.

With `--env-file` it also checks that every required environment value has a value, in the file or in the environment of the process, and lists the names of the ones that do not. It never prints a value. A URL value that you give with `--base-url` when you run is not known here, so put it in the file too if you want this check to pass.

It prints the scenarios it found, then one `error:` line for each error and one `warning:` line for each warning, each with the file it belongs to, and ends with `valid: N scenario(s)` or `not valid: N problem(s)`:

```
scenario demo-dirty-filter: The dirty filter matches the oracle [staff/api] (scenarios/rooms.read.list/dirty-filter-matches-oracle.yaml)
warning: manifest.yaml: ...
valid: 4 scenario(s)
```

With `--json` it prints one JSON document instead:

```json
{
  "valid": true,
  "errors": [],
  "warnings": [],
  "scenarios": [{"key": "...", "title": "...", "feature_id": "...", "family": "...",
                 "role": "...", "interface_id": "...", "file": "..."}],
  "missing_env": []
}
```

`valid` is false when there are errors or missing environment values. The command exits with 0 when the bundle is valid and with 3 when it is not.

## Run a bundle

```
tessa run PATH --base-url URL [--env-file FILE] [--out DIR] [--k N] [--role ROLE]
          [--scenario KEY ...] [--timeout SECONDS] [--no-seed]
```

| Option | Meaning |
|---|---|
| `PATH` | the `tessa/` folder or its parent folder |
| `--base-url URL` | where the app runs. It replaces the base URL variable of the app (for the demo, `FAKE_TARGET_URL`) |
| `--env-file FILE` | a file with the environment values, see [below](#environment-values) |
| `--out DIR` | where the results go. The default is `tessa-results/` |
| `--k N` | attempts per scenario. The default is 1 |
| `--role ROLE` | run only the scenarios of this role |
| `--scenario KEY` | run only the scenario with this key, which is the `id` in its scenario file (the path of the file when it has no `id`). Repeat the option for more than one. An unknown key is an error |
| `--timeout SECONDS` | the time limit of each scenario. Without it a scenario uses its own `timeout_seconds`, and without that 300 seconds |
| `--no-seed` | skip the seed reset of the bundle |

The scenarios run one after another. With `--k` above 1 each scenario runs its attempts one after another, and stops early only when an attempt is skipped.

Unless you pass `--no-seed`, the command runs the seed reset of the bundle before the scenarios. If the reset fails, or the data does not match the hash of the seed, the command stops with exit code 3 and runs nothing, because the scenarios would run against data it does not know. Point it at a QA or local copy of your app, never at production, because the seed and the write scenarios change data.

While it runs, the command prints one line for each scenario when the scenario is done: the status, the title, the role and the interface, and the reason when the status is not `pass`. At the end it prints the notes of the run, the totals for each status and the results folder:

```
pass      Staff asks the chat which maintenance issues are open [staff/chat_sse]
fail      The dirty filter matches the oracle [staff/api]: step 1 (GET /rooms): ...
2 scenario(s): 1 pass, 1 fail, 0 flaky, 0 uncertain, 0 skipped
results: tessa-results
```

## Try it on the demo app

The repository has two demo bundles. They are described in the [demo README](../demo/README.md).

### The demo app in memory, no database

```bash
cd demo && uv sync
uv run python -m tessa_demo --port 8600
```

This serves the demo app from an in-memory dataset on <http://127.0.0.1:8600>. It starts without its defect. Its bundle is `demo/tessa_demo/tessa`. It holds a manifest, an env template, two browser flows (`login_and_chat` and `confirm_create_issue`) and the reset and hash scripts that call the QA hooks. It has no scenario files, so there is nothing for `tessa run` to run in it. Use it to try `tessa validate`:

```bash
cd worker
uv run tessa validate ../demo/tessa_demo/tessa --env-file ../demo/tessa_demo/local.env
```

`demo/tessa_demo/local.env` holds the development values from `demo/tessa_demo/dataset.py`.

### The demo app with its database

This is the bundle that the demo button uploads, `demo/bundle/tessa`. It has four scenarios:

| Key | Interface | What it checks |
|---|---|---|
| `demo-open-issues-chat` | chat stream | the answer names the room that the oracle `busiest_room` gives |
| `demo-dirty-filter` | REST | the dirty filter returns as many rooms as the oracle `dirty_rooms` counts |
| `demo-create-issue` | REST | filing an issue gives a 201, and the database holds one open row (the `expect_db` check) |
| `demo-browser-login` | browser | sign in on the login page and ask the chat. It needs Chromium |

Start the database and the demo app in one of two ways.

**With Docker.** From the repository root:

```bash
docker compose up demo postgres
```

Postgres listens on `127.0.0.1:5440` and the demo app on `127.0.0.1:8600`. The container starts the demo with its defect on: the rooms list ignores the `status` filter.

**From source.** Follow [the demo app from source](10-development.md#the-demo-app-from-source). Start Postgres with `docker compose up -d --wait postgres`, then run the demo app with the command in that guide. Leave out `--defect dirty_filter_ignored` to start the demo without the defect.

Then run the bundle from `worker/`:

```bash
uv run playwright install chromium    # once, for demo-browser-login
uv run tessa validate ../demo/bundle/tessa --env-file ../demo/bundle/local.env
uv run tessa run ../demo/bundle/tessa \
  --base-url http://127.0.0.1:8600 \
  --env-file ../demo/bundle/local.env
echo $?
```

With the defect on, `demo-dirty-filter` fails and the exit code is 1. Without the defect all scenarios pass and the exit code is 0. To skip the browser scenario, add `--scenario demo-open-issues-chat --scenario demo-dirty-filter --scenario demo-create-issue`.

## Environment values

The values that a bundle needs are listed in its `env.template`. The command reads them from these places. A later place wins:

1. the file given with `--env-file`, with `KEY=value` lines in the format of `env.template`,
2. the real environment variables of the process with the same names,
3. `--base-url`, which replaces the base URL variable of the app.

So a CI job can keep the file in the repository and pass the secrets as environment variables. If a required value is missing the command stops with exit code 3.

`demo/bundle/local.env` holds the values of the database-backed demo as seen from your machine:

| Variable | Value |
|---|---|
| `FAKE_TARGET_URL` | `http://127.0.0.1:8600` |
| `STAFF_EMAIL` | `staff@fake.test` |
| `STAFF_PASSWORD` | `dev-only-fake-staff-password` |
| `MANAGER_TOKEN` | `dev-only-fake-manager-token-0123456789` |
| `TRUTH_DB_DSN` | `postgresql://truth_ro:dev-only-truth-ro-password@127.0.0.1:5440/truth_fixture` (read-only role) |
| `SEED_DB_DSN` | `postgresql://seed_rw:dev-only-seed-rw-password@127.0.0.1:5440/truth_fixture` (write role) |

They are the constants of `demo/tessa_demo/dataset.py` and `deploy/postgres/init/02-truth-fixture.sql`. They are public test values for a local machine. Never commit real secrets to an env file.

## How scenarios are graded

The command has no judge and no Laya. It grades with:

- the code checks (tier 0) on every step,
- oracle gold values, and database checks (`expect_db`) when the database variables of the bundle are set.

A scenario that the platform would hand to Laya or the judge ends as `uncertain` when it would otherwise pass, with the reason code `grading_unavailable` and a reason that names the cause. The command knows two causes:

- a step has a `free_text` expectation,
- the feature of the scenario lists an invariant that the manifest declares with `check: probe`.

A scenario that failed stays failed. Uncertain is never a pass. The command does not run the invariant packs of the platform, and it does not know the probes that the platform applies on its own to the answer of a chat step. A platform run can therefore grade a chat scenario above code where the command passes it.

With `--k` above 1, the verdict of a scenario is composed over its attempts with the function of the platform (`aggregate_attempt_verdicts`): all attempts pass, pass; some pass and some fail, flaky; otherwise a failed attempt makes it fail, and an uncertain attempt makes it uncertain.

## Results

The command writes to `--out` (default `tessa-results/`):

```
tessa-results/
  report.json
  junit.xml
  steps/<key>__<role>__<interface>/attempt-<n>/
    step-000.json, step-001.json, ...
    session.json            browser scenarios only
    artifacts/              screenshots, trace, recording
```

`<key>` is the `id` of the scenario file, or its title when it has no `id`. `n` counts from 1. Paths inside the JSON files are relative to the attempt folder.

`report.json` has the verdict of every scenario with its attempts and the folder of its step files, and the notes about anything that is not a scenario result, for example a skipped seed. It holds no environment values, and the credentials of the base URL are left out. `junit.xml` has one test case per scenario, for CI systems that show JUnit results. Both files are always written once the scenarios have run. When a scenario fails, open its files in `steps/`.

## Exit codes

The numbers are those of `deploy/ci/commit_gate.py`, with one difference: the gate counts a flaky scenario as a failure, and the command exits with 2 for it, because nothing failed in every attempt.

| Code | Meaning |
|---|---|
| 0 | every scenario passed |
| 1 | at least one scenario failed |
| 2 | nothing failed, but at least one scenario is uncertain, flaky or skipped |
| 3 | error: bad arguments, an invalid bundle, missing environment values, a failed seed reset or a crash |

An error prints one line on stderr and no traceback. Set `TESSA_DEBUG=1` to get the traceback. An app that cannot be reached is not an error of the command: its scenarios end as uncertain with the reason `attempt_errored`, and the exit code is 2.

## Use it in CI

The `cli` job in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs the command against the demo app with its database, started without the defect, so it must exit 0. It leaves out the browser scenario because the job does not install Chromium. A job for your own app looks like this:

```yaml
jobs:
  tessa:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
        with:
          version: "0.8.17"
      # Tessa itself. Pin a commit or a tag.
      - uses: actions/checkout@v4
        with:
          repository: Rohitjangid2704/Tessa
          path: tessa-src
      - run: uv sync --locked
        working-directory: tessa-src/worker
      # Start your app here and wait until it answers, for example:
      #   docker compose up -d --wait
      - run: >-
          uv run --project tessa-src/worker tessa run tessa
          --base-url http://127.0.0.1:8080
          --env-file tessa/ci.env
          --out tessa-results
        env:
          STAFF_PASSWORD: ${{ secrets.QA_STAFF_PASSWORD }}
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: tessa-results
          path: tessa-results/
```

The job fails on exit codes 1, 2 and 3. If you want uncertain results to pass the job, run the command with `|| [ $? -eq 2 ]`, but read the uncertain scenarios first: they are not passes. The `junit.xml` file can be given to a test report action.

## What the command does not have

| Platform | The command |
|---|---|
| Keeps every run, with trends and flaky rates | Writes one folder per run. You keep the folders |
| Turns failures into findings with a repro and an explanation | Reports the failed scenarios only |
| Shows the browser live | Writes screenshots and traces |
| Grades with Laya, the LLM judge and people | Code checks only. These steps end as uncertain |
| Schedules, budgets, reports and Slack notifications | None. The CI job is the schedule |
| Shows the trust block (suite power, judge agreement) | None |

Move to the platform when you want the history, the findings with their fixes, or the grading of free text by the judge. The same bundle works in both places.

Next: [Troubleshooting](09-troubleshooting.md)
