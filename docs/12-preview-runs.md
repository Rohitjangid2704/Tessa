# Preview runs

A preview run proves a fix against the pull request's own deployment, so the proof arrives with the pull request. You do not have to deploy the branch to the shared QA target first.

This guide explains what a pass means, how the data is handled, how to wire it into CI, and what the script `deploy/ci/preview_proof.py` posts.

## What a preview run is

A preview run is a normal subset run (see [Using Tessa](06-using-tessa.md)) with three extra settings:

- `base_url_override`: the origin of the preview. It replaces the origin of every URL variable of the target for this run.
- `commit_sha`: the commit that the preview was built from.
- `marker` (optional): a route of the preview and the text it must contain, so the run can prove which build it tests.

`POST /api/v1/runs` takes these next to `target_id`, `scenario_ids` and `reset_seed`. It also takes an `environment_overlay` for previews that have their own data (see below).

## What a pass means

A pass on a preview means: **verified on this commit**. It does not mean resolved.

- The finding records the commit and the preview address it was verified on (`verified_commit`, `verified_url`).
- The finding stays in `verifying`. It is resolved only when a run on the shared target passes, because the fix is not deployed there yet.
- A scenario that fails on the preview does not mark the finding as verified.

## Data: what the override changes

The override changes URLs only. Everything else stays that of the target:

- the seed and its reset,
- the oracle and the database connections,
- the roles and their credentials.

If the preview has its own database, the target's seed and oracle point at the wrong place. Give the run the preview's own values with an environment overlay: a list of `NAME=VALUE` pairs that replace the values of the target's environment variables for this one run. The overlay is not stored on the target, and the report shows its names, never its values.

Pass secrets as `NAME=@ENVVAR`. The script then reads the value from its own environment, so the secret never appears in the command line or in a CI log.

## The production refusal

The API keeps its production check on the override: an override that matches a production URL pattern of the target is refused. Pointing a preview run at production therefore fails at `POST /api/v1/runs`. The script prints the answer of the API and exits with 3.

## The marker

A preview address is only useful if it serves the commit you think it serves. A marker is a route that your preview exposes for QA, for example `/__qa/build`, whose body contains the commit or a build number.

Before the run starts, the API reads the marker route of the preview and checks that its body contains the expected text. If the text is missing, the run does not start. The script shows `Marker: not confirmed` in the comment, leaves the after column empty and exits with 2. Without a marker, the comment says that the build was not checked.

Use the commit as the text (`--marker-text "$COMMIT"`) when your preview can print it.

## How to deploy a preview in CI

Tessa does not deploy anything. Your pipeline does it, in any way you like: a container per pull request, a review app, a namespace in a cluster. The recipe needs three things from that step:

1. an origin that the Tessa worker can reach, such as `https://pr-12.preview.example.test`,
2. optionally a marker route,
3. optionally the preview's own data values, when it has its own database.

Then one job runs the script after the deploy has finished and answers.

```yaml
name: preview-proof
on:
  pull_request:

permissions:
  contents: read
  pull-requests: write

jobs:
  proof:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      # Your deploy step. It must wait until the preview answers and
      # must write the origin to the step output "url".
      - id: deploy
        run: ./ci/deploy-preview.sh "${{ github.event.pull_request.number }}"

      - name: Prove the fix on the preview
        env:
          TESSA_API_URL: ${{ vars.TESSA_API_URL }}
          TESSA_SERVICE_KEY: ${{ secrets.TESSA_SERVICE_KEY }}
          TESSA_REPORT_BASE_URL: ${{ vars.TESSA_REPORT_BASE_URL }}
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          PREVIEW_DATABASE_URL: ${{ steps.deploy.outputs.database_url }}
          COMMIT: ${{ github.event.pull_request.head.sha }}
        run: >-
          python deploy/ci/preview_proof.py
          --target-id "${{ vars.TESSA_TARGET_ID }}"
          --preview-url "${{ steps.deploy.outputs.url }}"
          --commit "$COMMIT"
          --marker-path /__qa/build
          --marker-text "$COMMIT"
          --finding-id "${{ vars.TESSA_FINDING_ID }}"
          --overlay DATABASE_URL=@PREVIEW_DATABASE_URL
          --post-github
          --pr "${{ github.event.pull_request.number }}"
```

Notes:

- Pass the head commit of the pull request, not `GITHUB_SHA`: on a `pull_request` event `GITHUB_SHA` is the commit of the temporary merge.
- The script uses only the Python standard library. Copy `deploy/ci/preview_proof.py` into your repository or check Tessa out beside it.
- Pull requests from forks get a read-only `GITHUB_TOKEN`. Posting the comment fails there, and the script exits with 3 after it has printed the comment to the log.
- Take the finding ids or scenario ids from your own mapping, for example a label on the pull request or a file in the repository.

## The script

`python deploy/ci/preview_proof.py [options]`

It needs Python 3.13 and nothing else. It reads `TESSA_API_URL` (or `--api-url`), `TESSA_SERVICE_KEY` (environment only) and, for the run links, `TESSA_REPORT_BASE_URL`.

| Option | Meaning |
|---|---|
| `--target-id` | The shared target of the scenarios. Required. |
| `--preview-url` | Origin of the preview, with no path. Required. |
| `--commit` | The commit the preview was built from. Falls back to `GITHUB_SHA` or `CI_COMMIT_SHA`. |
| `--scenario-id` | A scenario to run. Repeat it for more. |
| `--finding-id` | Run the scenario of this finding. Repeat it for more. Give at least one scenario or finding. |
| `--marker-path`, `--marker-text` | The marker route and its text. Give both or neither. |
| `--overlay NAME=VALUE` | A value for the preview only. Repeat it for more. `NAME=@ENVVAR` reads the value from the environment variable `ENVVAR`. |
| `--post-github` | Post the comment on the pull request, or update the comment that an earlier run posted. Needs `GITHUB_TOKEN` and `GITHUB_REPOSITORY`. |
| `--pr` | Pull request number. Falls back to the number in `GITHUB_REF` (`refs/pull/12/merge`). |
| `--max-minutes` | Hard limit for both runs together. Default 30. |
| `--poll-seconds` | Seconds between polls. Default 5. |
| `--report-base-url` | Base URL of the web app for the run links. Falls back to `TESSA_REPORT_BASE_URL`. |
| `--api-url` | Base URL of the API. Falls back to `TESSA_API_URL`. |

What it does:

1. Runs the scenarios on the shared target, with no override (the before run).
2. Runs the same scenarios as a subset run with the override, the marker, the commit and the overlay (the after run).
3. Waits for each run to finish. It retries requests that fail for a short time and polls like the commit gate does.
4. Builds the comment, prints it on stdout and, with `--post-github`, posts it. Progress goes to stderr.

Texts from the API (titles, labels, reasons) are cleaned before they are printed or posted: control characters are removed, long text is cut, and Markdown characters, mentions and HTML are escaped. A title cannot start a CI workflow command or add a second hidden marker.

## The comment

The comment starts with the hidden line `<!-- tessa-preview-proof -->`. On a second run, with the same `--post-github` and pull request, the script finds the comment that starts with it and edits it. A pull request never gets two.

The layout:

1. A title with the short commit, then the result and the preview address.
2. A table with one row per scenario: the verdict before (shared target) and the verdict after (preview).
3. For each scenario that fails before and passes after: the failing step before (its number, label and reason) and the passing step after.
4. The marker result: confirmed, not confirmed, or not checked.
5. The names of the overlay values, when there are any.
6. The finding status. When everything passes: "Verified on `abc1234567`, not resolved until the shared target passes." For each finding given with `--finding-id`: its status, and whether the API recorded the verified commit.
7. The links to both runs.

## Exit codes

The numbers are those of `deploy/ci/commit_gate.py`.

| Code | Meaning |
|---|---|
| 0 | every scenario passes on the preview |
| 1 | at least one scenario fails or is flaky on the preview |
| 2 | nothing failed, but a scenario is uncertain or skipped, the marker did not match, or the run ended early (for example `budget_exceeded`) |
| 3 | error: bad arguments, a refused request (for example the production refusal), a run that was canceled, a timeout, a transport error or a comment that could not be posted |

The verdict is the one of the after run only. The before run is there to show what changed.

## A scenario that already fails on the preview

If a scenario fails on both the shared target and the preview, the table shows it and the exit code is 1. Fix it before you claim a proof. If it passes on both, the table shows that too: the fix changed nothing for this scenario, and the comment lists no steps for it.

## Run only what a pull request touched

A preview run does not have to start from a finding. Tessa can pick the scenarios from the files a pull request changed, so the proof covers what the change can break and costs less than a full run.

### How the files become scenarios

Each feature of the manifest may list `code`: glob patterns, relative to the repository root, of the source files that implement it.

```yaml
features:
  - id: billing.invoices.list
    area: Billing
    kind: read
    description: List the invoices of a guest
    code:
      - app/billing/**
      - app/routes/invoices.py
```

`*` and `?` stay inside one path segment, `**` as a whole segment matches any number of directories, and case matters. A feature takes at most 20 patterns of 200 characters. A pattern with an absolute path, a `..` segment, a backslash or a leading or trailing slash is refused when the bundle is uploaded.

`POST /api/v1/targets/{target_id}/impact` takes `{"paths": [...], "limit": 40}` and answers with:

- `features`: each feature that a changed path matches, with the paths that matched, and `feature_ids` in manifest order,
- `unmapped_paths`: changed files that no feature claims,
- `scenario_ids`: the accepted scenarios of those features, smoke scenarios first, at most `limit` (default 40, at most 200); synthetic scenarios (invariants and API fuzz) are left out,
- `scenario_count_by_feature`, `total_scenarios` and `truncated`,
- `fallback` and `unscoped_reason`: when no feature of the bundle lists `code`, nothing can be mapped. `fallback` is then `smoke_tier` and `scenario_ids` holds the smoke scenarios of every feature. This is not a subset of the change, and the answer says so. When the bundle has patterns and none matches, `fallback` is `none` and nothing is selected: a change to documentation starts no run.

A viewer token or the service key may call it. It changes nothing.

### In Claude Code

`/tessa:affected [target] [base branch]` reads the changed files with `git diff --name-status -M <base>...HEAD` (both paths of a rename), calls the plugin tool `map_changes`, shows you the features and the unmapped files, asks for the preview address (it never guesses one) and, after you confirm, starts one subset run with `base_url_override` and the commit of `HEAD`.

### In CI

`python deploy/ci/affected_run.py` does the same in a pipeline. It reads `TESSA_API_URL` and `TESSA_SERVICE_KEY` like the other scripts, needs a checkout with the history of the base branch (`fetch-depth: 0` on GitHub), and uses only the Python standard library.

```yaml
      - name: Run the scenarios the change can affect
        env:
          TESSA_API_URL: ${{ vars.TESSA_API_URL }}
          TESSA_SERVICE_KEY: ${{ secrets.TESSA_SERVICE_KEY }}
          TESSA_REPORT_BASE_URL: ${{ vars.TESSA_REPORT_BASE_URL }}
          COMMIT: ${{ github.event.pull_request.head.sha }}
        run: >-
          python deploy/ci/affected_run.py
          --target-id "${{ vars.TESSA_TARGET_ID }}"
          --preview-url "${{ steps.deploy.outputs.url }}"
          --commit "$COMMIT"
          --base "origin/${{ github.base_ref }}"
          --marker-path /__qa/build
          --marker-text "$COMMIT"
```

| Option | Meaning |
|---|---|
| `--target-id`, `--preview-url` | The shared target and the origin of the preview. Required. |
| `--commit` | The commit the preview was built from. Falls back to `GITHUB_SHA` or `CI_COMMIT_SHA`. |
| `--base` | The base branch or commit. Falls back to `TESSA_BASE_REF`, then to `origin/` plus `GITHUB_BASE_REF`, then to the default branch of `origin`. |
| `--limit` | Most scenarios to run, 1 to 200. Default 40. |
| `--marker-path`, `--marker-text`, `--overlay` | As for `preview_proof.py`. |
| `--fail-on-empty` | Exit 2 instead of 0 when no scenario belongs to the change. |
| `--max-minutes`, `--poll-seconds`, `--report-base-url`, `--api-url` | As for the other scripts. |

It prints the mapping, starts a subset run on the preview for each group of at most 50 scenarios (one after the other, because a target runs one suite at a time), waits, prints the gate decision of each run and exits with the codes of `commit_gate.py`: 0 pass, 1 fail, 2 uncertain, 3 error. With several groups, the worst code wins. A change that touches no file or no feature exits 0 and says why.

A green result here is a subset result: the invariants and the API fuzz family are skipped, and only the features whose `code` patterns match the change are covered. Keep the commit tier for the full gate.
