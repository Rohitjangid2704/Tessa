# Keeping the suite current

The lasting cost of a test suite is keeping it in step with the code. Tessa has several loops that do part of that work, each one of them small and each one ending in a person. Whatever they produce goes through the same gates as everything else: validation, two dry runs and human review. Nothing here changes a scenario, a bundle or a verdict without a person looking at it.

This guide has one section per loop.

## Proposals that use history

`/tessa:propose` ranks by what the repository shows: recent changes, missing tests, money and permission code. Tessa also knows things the repository does not, and since the Propose prompt version 3 it puts them in the prompt, in the section `What Tessa already knows`:

| List | Where it comes from |
|---|---|
| Recent failures | The features whose scenarios failed in the last 10 finished suite runs of the past 30 days, with the number of runs and the latest failing scenario |
| Flaky scenarios | The scenarios the flakiness policy counts as flaky (a streak above zero) or has quarantined, with their feature |
| Surviving mutants | The mutants whose latest scored mutation run was not caught, with their description, the checks that missed them and the catalog features those checks belong to |
| Cells with no scenario | The cells of the coverage baseline of the latest bundle that are empty or need authoring, counted per feature |

The section is built from the database and only names feature ids that are in the catalog of the latest bundle. Each list holds at most 15 lines, text written by people is quoted and cut at 120 characters, and the order is fixed, so the same records give the same text. Without any record the section is one plain sentence. The prompt tells the agent to give each signal its own reason (`recent_failure`, `flaky`, `surviving_mutant`, `no_scenario`), to copy the feature ids exactly and never to invent one. The issued prompt keeps the counts of the four lists in its `params`.

### Surviving mutants become items

A surviving mutant is a gap in the suite, so it goes on the proposal without waiting for the next `/tessa:propose`. When a mutation run is scored, and when `POST /api/v1/targets/{target_id}/proposal/mutants` is called (member role, plugin tool `refresh_mutant_items`), Tessa adds or refreshes one item per surviving mutant in the current proposal, and starts a proposal with origin `history` when the target has none.

- The key is `mutant.<slug of the mutant name>`, the title is the mutant description, the reason is `surviving_mutant` with a note that names the mutant and the run, and the confidence is high.
- The feature ids are the catalog features that declare one of the checks that missed the mutant (`invariants` in the manifest). When none does, they are the features of the scenarios on which those checks were evaluated during the run. A mutant that maps to no feature is left out and a warning is logged.
- The kind follows the interfaces of those features when they agree (`api`, `stream` or `browser`) and is `integration` otherwise. The risk is `high` when one of the checks is about permissions, tenants, personal data or idempotent writes, when a feature is an auth or admin feature, or when the name, description or feature ids mention money or access words (payment, refund, invoice, price, quota, login, role and similar). Otherwise it is `medium`.
- An item that people ticked, declined or authored is never changed, and the call can be repeated without effect. An item that is still proposed is refreshed. When the mutant is caught in a later run, a proposed item becomes `covered`; if it survives again it goes back to proposed.
- A proposal that the agent writes later replaces the items of the current one, so the prompt asks the agent to keep every mutant item under the key it lists. The next scored run or a call to the endpoint puts back any that were left out.

The items go through the same path as any other: the team ticks them on the Proposal page, `/tessa:author` writes the scenarios, and validation, two dry runs and review still apply.

## Run only what a pull request touched

A pull request can start a subset run of only the scenarios of the features it changes. See [Preview runs](12-preview-runs.md) for the run itself and how its proof reaches the pull request.

## A bundle that follows the code

The bundle is a description of the app. When a route is added, renamed or removed, or a migration changes a table, the description goes stale and the scenarios built on it quietly stop covering the app. A routine finds those changes and proposes the edit to `tessa/manifest.yaml` as a pull request.

### How it works

Tessa cannot see your repository, but an unattended Claude Code run can. The work is split on that line.

1. The bundle records the commit it was written from, in the `source` section of its manifest (`commit`, `branch`, `dirty`). `/tessa:discover` writes it.
2. `GET /api/v1/targets/{target_id}/bundle/watch` (viewer role) tells the run what to look at: the latest valid bundle, its `source_commit`, and `watch_globs`, the repository path patterns whose change should trigger a refresh. The plugin tool `bundle_watch` calls it.
3. The run asks git what changed under those patterns since that commit: `git diff --name-status -M <source_commit>..HEAD` over the patterns. Nothing listed means nothing to do, and no pull request is opened.
4. It reads only the changed route and migration files and the existing `tessa/manifest.yaml`, and edits the manifest as little as it can. The `refresh` skill (`/tessa:refresh`) holds the rules.
5. It validates the folder with the same check that `/tessa:discover` uses, up to three passes, and keeps the bundle diff that Tessa returns.
6. The routine commits `tessa/manifest.yaml` alone to the branch `tessa/bundle-refresh` and opens or updates the pull request `Tessa: bundle follows the code`.

### What is watched

`watch_globs` always starts with these defaults, which are the module constant `DEFAULT_WATCH_GLOBS` in `api/tessa_api/services/bundle_watch.py`:

| Pattern | What it catches |
|---|---|
| `**/migrations/**`, `**/alembic/**`, `**/*.sql`, `**/schema.prisma` | schema changes |
| `**/routes/**`, `**/routers/**`, `**/controllers/**`, `**/api/**`, `**/urls.py` | route and handler files |
| `openapi.json`, `**/openapi*.json` | a published API description |

After the defaults come the patterns the manifest names itself: the `code` patterns of its features and an optional `source` hint on an interface (a string or a list of patterns, relative to the repository root, with forward slashes). A pattern that is absolute, climbs out of the repository with `..`, starts with `:` or `-`, holds a control character or is longer than 200 characters is dropped, and at most 100 manifest patterns are used. The patterns are broad on purpose. A file that matches but changes nothing the app exposes costs a short read, not a pull request.

`source_commit` is null when the bundle records none. The routine then stops and says that a person must run `/tessa:discover`: without a starting commit it cannot know what changed.

### What the pull request changes

Only `tessa/manifest.yaml`. In it, the skill:

- adds a feature for a new route, at `confidence: low` when the code does not settle the behaviour,
- updates the interface paths and shapes of a route that moved or changed,
- removes the feature of a deleted route only when no scenario and no coverage cell uses it; otherwise the feature stays and the pull request lists it,
- updates the data model, the truth sources and the seed notes for a migration that changes a table the manifest names,
- records the new `source.commit`, `branch` and `dirty`.

Every existing id stays as it is. It never edits scenarios, the proposal, criteria, oracles, flows or seeds, and it never adds an environment variable. A change that needs one of those is listed in the pull request for a person. The pull request body names the routes and migrations that were read, the feature ids added, removed and changed, the bundle diff summary and the line `Nothing is uploaded to Tessa until this pull request is merged and the folder is uploaded.`

### What stays with a person

- Review and merge the pull request.
- Upload the merged folder (Target, Bundles, Upload in the web app, or the `upload_bundle` tool from Claude Code). The repository has no pipeline step that uploads a bundle, and the routine never does. After the upload, the authored scenarios go through the usual dry runs.
- Answer the questions that low-confidence features raise.

### Set up the routine

Follow the section "Unattended runs" of [`plugin/README.md`](../plugin/README.md) and paste `plugin/routines/refresh-bundle.md` into a routine, with the same token, network settings and schedule advice as for the nightly proposal. The routine stops on a target whose tier is `production`, on a token with the role `viewer`, on a repository that is not clean and on a bundle that records no commit.

### Try it on the demo

The demo takes two switches for this loop: `TESSA_DEMO_NEW_ROUTE=1` makes it serve one extra route, `GET /qa/rooms/availability`, and `TESSA_DEMO_RENAME_BUTTON=1` renames a button (the second one belongs to scenario repair). With the first switch set and a bundle written from the demo repository, check the loop's inputs from a script:

```
TESSA_SMOKE_TOKEN=<token> TESSA_SMOKE_TARGET_ID=<target id> python deploy/smoke/maintain_bundle.py
```

It reads the bundle watch of the target and checks that a source commit and the watch patterns come back, then checks that the running demo serves `/qa/rooms/availability` and that the latest bundle does not list it. It prints one `PASS` or `FAIL` line. `TESSA_SMOKE_API_URL` (default `http://127.0.0.1:8000`) and `TESSA_SMOKE_DEMO_URL` (default `http://127.0.0.1:8600`) point it elsewhere. The script is not part of the CI jobs, which have no compose profile for it. Running the routine itself is the rest of the exit test: it should open a pull request that adds a feature for the new route.

### Known limits

- Only routes and tables that a changed file shows are read. A route registered by a framework convention that the patterns do not cover is missed until `/tessa:discover` runs again.
- A squash merge or a rewritten history can leave the stored commit outside the history of `HEAD`. The routine then stops and asks for `/tessa:discover`.
- At most 60 changed files are read in one run; the pull request says when more were left.
- The commit of a bundle whose `source.dirty` is true only approximates the code that was read. The pull request says so.

## Repairing scenarios

When a browser step fails because its element is gone, for example after a button was renamed, the scenario is not wrong about the app. Its locator is stale. `/tessa:repair` drives the flow again in a live session, finds the element by what it is for and sends the scenario to review with the new locator. The new version goes through the same gates as every scenario: validation, two dry runs and a person's review. Nothing is accepted by the loop.

### How it works

1. The browser adapter classifies every step that did not complete and saves it on the step as `failure_code`: `element_missing` (the locator matches nothing, or a wait step expected an element that is not there), `element_not_visible` (the element exists but is hidden or covered) or `other` (a wrong value, a blocked navigation, a locator that matches several elements, a page that never reached its state). The step also keeps the locator it looked for (`failed_target`) and the page address.
2. `GET /api/v1/targets/{target_id}/repair-candidates` lists the accepted scenarios whose latest run, among the ten latest finished suite runs of the target, failed on a step with `failure_code` `element_missing`. A failure of any other kind is never a candidate: a wrong value is an app bug, not a stale selector. A scenario that changed since the failed run is left out, and so is one that already has a repaired version waiting for review. Each entry names the scenario, the run, the failing step, the locator, the page and the last run in which the scenario passed. The tool `list_repair_candidates` returns the same list.
3. The skill `repair` opens one capped live session on a QA target (one approval for the session), replays the steps up to the failing one without signing in again, looks for the element and stops without an edit if it cannot find exactly one clearly matching element, if the page means something else than before or if the target is production. Otherwise it changes the locator in the scenario file and nothing else: the steps, the typed values and every expectation stay as they were.
4. The skill asks before it calls `upload_bundle` with `repaired_from` (`scenario_id`, `run_id`, `step_index`). Tessa imports the new version, checks that the run belongs to the same target and that the step failed with `element_missing`, and saves `repaired_from` with the scenario: the failed version, the run, the step, the old locator and the reason the run gave. Then it starts the two dry runs. The call that records the mark is `POST /api/v1/scenarios/{scenario_id}/repair`; it refuses a failure that was not a missing element and a scenario that has no newer version.
5. The Review page shows a "Repaired" mark on the scenario, with the old locator, the step, the run and the reason, and a filter "Repaired only". A person accepts or rejects it like any other scenario.

### Try it on the demo

Start the demo with `TESSA_DEMO_RENAME_BUTTON=1`. The send button of its chat page then has the id `submit-message` and the label `Submit`, while the scenario `demo-browser-send` still clicks `#send-message`. Run the suite: that scenario fails on its last step with `element_missing`, and `/tessa:repair` finds the button and proposes a locator for it. The script `deploy/smoke/repair_walk.py` checks the parts that need no model:

```
TESSA_SMOKE_TOKEN=<token> TESSA_SMOKE_TARGET_ID=<target id> python deploy/smoke/repair_walk.py
```

The scenario `demo-browser-send` must be accepted on the target. The script starts a run of that one scenario, checks that it is listed with `element_missing` and the old locator, and prints one `PASS` or `FAIL` line. With `TESSA_SMOKE_REPAIRED_BUNDLE` set to a `tessa/` folder in which the locator was repaired (its manifest carries the token of the target), it also uploads that folder, records the repair and checks that the new version waits for review with the mark and that the scenario is no longer a candidate. The repair itself is the skill's work, so the script does not do it. It is not part of the CI jobs.

### Known limits

- Only a missing element is repaired. A hidden element, a wrong value or a page that behaves differently stops the loop and is left to a person.
- A scenario that signs in as part of what it tests cannot be replayed in a session that is already signed in.
- Candidates come from the ten latest finished suite runs of the target. An older failure is not found.
- The repair relies on the page's roles, texts and neighbours. Two buttons with the same role and a similar text stop the skill; so does an icon button without an accessible name (`/tessa:hooks` suggests names).
