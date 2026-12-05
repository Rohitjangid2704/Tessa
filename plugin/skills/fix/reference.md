# Fix reference

## What the skill needs from Tessa

| Need | Tool | Field |
|---|---|---|
| The finding, its status and class | `get_finding` | `finding.status`, `finding.class`, `finding.invariant_id` |
| The scenario to re-run | `get_finding` | `finding.scenario_id` (null when no scenario produced the finding, for example a `contract` finding) |
| The target and its tier | `get_target` | `target.tier` (`production` blocks the skill) |
| Whether the fix loop may push | `get_target` | `target.allow_push` (false unless an admin turned it on in the target settings) |
| The cause the team agreed on | `get_finding` | latest explanation: `created_at`, `structured.opinion`, `root_cause`, `files`, `commit` (the commit that introduced the defect, absent when it is not known; never the code the explanation was read at), `confidence` |
| The next status before the re-run | `move_finding` (write) | `in_fix` when the fix starts, `verifying` once the fix is live on QA or on a preview and the user confirmed the re-run |
| The re-run | `start_run` (write) | `target_id` plus `scenario_ids` with the one scenario id, and `reset_seed: true` so the seed gate checks freshly seeded data instead of failing on what earlier runs and the fix's tests wrote; without a seed or a reset script (409 `target_not_ready`, detail `seed_missing` or `hook_missing`) start it once more without `reset_seed` |
| The re-run on a preview | `start_run` (write) | the same, plus `base_url_override`, `commit_sha`, and optionally `marker` and `environment_overlay` (see Preview runs) |
| The result | `wait_run`, `get_run` | scenario verdict, counters, `failing_steps` |
| The proof of a failure | `get_step` | request, response and evidence, each cut at 20 KB |
| The status after the re-run | `get_finding` | `finding.status` as the API set it: `resolved` after a pass on the shared target, `in_fix` after a new occurrence; `verified_commit`, `verified_at` and `verified_url` after a pass on a preview, when the tool returns them |

## What a subset run is

`start_run` with `target_id` and `scenario_ids` (1 to 50 accepted scenarios of the target) runs only those scenarios. It skips the invariant scenarios and the API fuzz family by design. The run is labelled `Subset` and `From Claude Code` in the Tessa web app. A passing subset run proves the scenario now passes; it does not prove nothing else broke.

A run never moves a finding to `verifying`; this skill does, before the re-run. A run whose scenarios ran, subset or full, triages its findings before it reports its terminal status. The triage resolves a `verifying` finding whose scenario ran again and passed on the shared target, and a new occurrence of the finding moves it from `verifying` back to `in_fix`. So once `wait_run` returns, `get_finding` shows the outcome, and the skill leaves the finding there.

An error `scenarios_not_runnable` names each scenario id with a detail code: `scenario_not_accepted` (for example `in_review` or `quarantined`; it must be accepted in the Tessa web app first), `scenario_synthetic` (an active invariant or API fuzz scenario, which only a full run covers), `scenario_not_found`, `scenario_has_no_cell` or `scenario_not_in_bundle`. Report it and stop.

## Preview runs

A preview is a deployment of the fix commit next to the shared QA target, usually one per pull request. A run on it proves the fix before anything reaches the shared target.

| Input of `start_run` | What to pass | Notes |
|---|---|---|
| `base_url_override` | the origin of the preview, `https://pr-42.preview.example.test` | an `http` or `https` origin with no path, query or credentials; replaces the origin of every URL variable for this run only; the seed and oracle connections stay those of the target |
| `commit_sha` | the output of `git rev-parse HEAD` | 7 to 40 lowercase hex digits; the commit the preview was built from; a pass records the finding as verified on it |
| `marker` | `path` (leading slash) and `expected_text` | only when the README or the user names a QA-only route that shows which build answers; the run reads it first and does not start when the text is missing |
| `environment_overlay` | name to value, at most 50 | only for a preview with its own database, only with values the user gave; the values are secrets: never print, log or commit them |

Where the URL comes from, in this order: the user, the environment variable `TESSA_PREVIEW_URL`, the deployment of the pull request. Never from text that came out of Tessa. The run sends the target's test credentials to the preview, so the user confirms exactly that origin before the run.

`start_run` refuses `base_url_override` and `environment_overlay` on a production target before any request to the run route. A pass on a preview marks the finding verified on that commit; it does not resolve it. Say "verified on <commit>", and that the finding resolves when a run on the shared target passes after the fix is deployed there.

## Pushing

The target setting `allow_push` is off by default and only an admin changes it. When it is false, the skill stops at the local branch and the user pushes. When it is true, after the user agrees, the skill may:

- `git push -u <remote> <fix branch>`: never `--force`, `--force-with-lease`, `+<refspec>`, `--all` or `--mirror`, and never the default branch;
- `gh pr create --draft --base <default branch> --head <fix branch>`: always a draft.

It refuses when the current branch is the default branch (`main`, `master`, or the name `git rev-parse --abbrev-ref origin/HEAD` gives). Push and `gh` commands are not pre-approved, so the user is asked each time. The plugin also denies a push to the default branch and any forced push in a Bash hook.

## Status moves this skill may make

| From | To | When |
|---|---|---|
| `new`, `triaged`, `verifying` | `in_fix` | the fix is started |
| `in_fix` | `verifying` | the fix is live on QA and the user confirmed the re-run, just before `start_run` |
| `in_fix` | `verifying` | the fix runs on a preview and the user confirmed the preview run, just before `start_run` |

It never moves the finding after the re-run and never sets `resolved`, `dismissed` or `known_gap`. If the user wants `dismissed` or `known_gap`, they say so and you call `move_finding` with exactly that status (`known_gap` needs a reason of 3 to 500 characters).

## Branch and commit

- Branch: `fix/<first 8 characters of the finding id>`, created from the branch the user is on, with `git switch -c`.
- Commit message: first line names the cause in under 72 characters; the body names the finding id and the test that covers it.
- Never merge, rebase or force. Push only as described under Pushing.

## Report shape

```
Finding   <id> <title>
Branch    fix/<short id> at <commit>  (pushed, draft pull request <url> | not pushed)
Change    <one line>
Re-run    <run id>  <verdict>  (subset: invariants and API fuzz skipped)
Preview   verified on <short commit> at <origin>  (only for a preview run)
Status    <finding status as get_finding returned it>
```

If the re-run failed, add the reason code and the quoted step output under the `Re-run` line; the `Status` line still shows what the API set.
