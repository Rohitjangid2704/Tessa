# Affected reference

## How a changed file becomes a scenario

1. The skill reads the changed paths from git and passes them to `map_changes`. The tool never runs git.
2. Tessa reads the latest valid bundle of the target. Each feature of its manifest may list `code`: glob patterns of the source files that implement it.
3. A feature is touched when any changed path matches any of its patterns. A path can touch several features. A path that matches no feature is reported as unmapped.
4. Tessa picks the accepted scenarios of the touched features. Synthetic scenarios (invariants and API fuzz) are left out, and so is a scenario without a role and an interface, because a subset run cannot start them. Smoke scenarios (the ones Tessa made from the bundle examples) come first, then the others by feature order and title. The limit (default 40, at most 200) cuts the list after that ordering.
5. The ids come back in `scenario_batches`, at most 50 per batch, which is what one subset `start_run` takes.

## The `code` field of a feature

```yaml
features:
  - id: billing.invoices.list
    area: Billing
    kind: read
    description: List the invoices of a guest
    code:
      - app/billing/**
      - app/routes/invoices.py
      - "**/invoice_*.sql"
```

| Pattern part | Meaning |
|---|---|
| a plain name | that exact name, nothing else; case matters |
| `*` | any characters inside one path segment, never a slash |
| `?` | one character inside one path segment |
| `**` as a whole segment | any number of directories, including none |
| `dir/**` | every file under `dir` at any depth |

Rules, checked when the bundle is uploaded: at most 20 patterns per feature, at most 200 characters each, forward slashes only, relative to the repository root, no leading or trailing slash, no `.` or `..` segment, no drive letter, no leading `~`, no control characters. There are no character classes and no negation. To exclude a file, narrow the pattern.

Write the narrowest patterns that are true: the folder of the feature, its route file, its migrations. A broad pattern such as `**` makes every change touch the feature.

## What the tool returns

| Field | Meaning |
|---|---|
| `feature_ids`, `features` | the touched features, in manifest order, each with `matched_paths` and `matched_paths_total` |
| `unmapped_paths` | changed files that no feature claims |
| `scenario_batches` | the selected scenario ids in groups of at most 50, smoke scenarios first |
| `scenario_ids_total`, `total_scenarios` | ids returned, and accepted scenarios found before the limit |
| `truncated` | the limit cut scenarios off |
| `scenario_count_by_feature` | accepted runnable scenarios per touched feature, before the limit |
| `fallback` | `none`, or `smoke_tier` when the bundle lists no `code` anywhere |
| `unscoped_reason` | why the files could not be mapped; null when they could |
| `note` | one sentence that sums the result up |
| `lists_truncated` | a list was cut to keep the result small; the `_total` fields give the real sizes |

`fallback` `smoke_tier` is not a subset of the change. The batches are then the smoke scenarios of every feature. Say this in the report.

An empty `feature_ids` with `fallback` `none` means the bundle has patterns, and none of them matches. Nothing is selected on purpose: a documentation change should not start a run.

## Renames and deletions

`git diff --name-status -M` marks a renamed file `R<score>` with two paths, and a copy `C<score>` with two paths. Pass both. The old path still names the code that left a feature, and the new path may now belong to another. A deleted file (`D`) is passed like any other: removing code changes behaviour.

## The base

`git diff <base>...HEAD` compares `HEAD` with the common ancestor of the base and `HEAD`, which is what a pull request shows. `git rev-parse --abbrev-ref origin/HEAD` names the default branch of the remote. If the clone has no `origin/HEAD`, ask the user for the base branch.

## Limits

| Limit | Value |
|---|---|
| paths per call | 2000, each at most 500 characters |
| scenarios per `map_changes` | 40 by default, at most 200 |
| scenarios per subset run | 50 |
| subset runs of one target at a time | 1 |

## The preview

A preview run aims every URL of the target at the preview origin for this one run. The seed, the oracle connections and the credentials stay those of the target, so a preview with its own database needs an `environment_overlay` with the values the user gives. `commit_sha` is the commit the preview was built from. A pass means "verified on this commit", never "resolved". See `docs/12-preview-runs.md`.

## The same in CI

`deploy/ci/affected_run.py` does the same steps in a pipeline with a service key: it reads the diff, calls the same mapping, starts the subset run on the preview, waits, prints the gate decision and exits with the codes of `deploy/ci/commit_gate.py` (0 pass, 1 fail, 2 uncertain, 3 error). The skill and the script select the same scenarios for the same change.
