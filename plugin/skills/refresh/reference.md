# Refresh reference

## What `bundle_watch` returns

| Field | Meaning |
|---|---|
| `has_bundle` | false when the target has no valid bundle; then there is nothing to refresh |
| `bundle_version`, `bundle_id` | the latest valid bundle |
| `source_commit`, `source_branch`, `source_dirty` | the `source` section of that bundle's manifest, or the commit stored with it. Null when the bundle records none |
| `watch_globs` | the repository path patterns whose change matters: route files, migrations and schema files by default, plus the `code` patterns of the features and the `source` hints of the interfaces in the manifest |
| `git_pathspecs` | the same list, each prefixed with `:(glob)`, ready to pass to git |
| `manifest_globs` | the part of the list that came from the manifest |

The defaults are `**/migrations/**`, `**/alembic/**`, `**/routes/**`, `**/routers/**`, `**/api/**`, `**/urls.py`, `**/controllers/**`, `openapi.json`, `**/openapi*.json`, `**/schema.prisma` and `**/*.sql`. They are broad on purpose: a file that matches but changes nothing the app exposes (a comment, a test, a formatter run) is set aside after reading its diff, and costs no pull request.

Pass each pathspec as one quoted argument, for example:

```
git diff --name-status -M 3f2a9c1d4e5b..HEAD -- ':(glob)**/migrations/**' ':(glob)**/routes/**' ':(glob)openapi.json'
```

The `:(glob)` prefix makes `**/` match zero or more directories, so `**/routes/**` also matches `routes/rooms.py` at the repository root.

## Choosing the base commit

1. Take `source_commit` from `bundle_watch`.
2. Read `source.commit` from `tessa/manifest.yaml` in the folder. When it is the same, that is the base.
3. When it differs, the folder is being edited, so compare: `git log --oneline -n 1 <tessa commit>..<folder commit>` prints a line when the folder is newer (a refresh was merged and not uploaded yet). Then the folder's commit is the base, and the report says that the stored bundle is older than the folder.
4. When the folder's commit is older than Tessa's, or unrelated to it, stop: the folder and the stored bundle describe different code and a person must settle which one is current.
5. The base must exist in the clone: `git rev-parse --verify --quiet <base>^{commit}` prints it. It must be an ancestor of `HEAD`: `git log --oneline -n 1 HEAD..<base>` must print nothing. If either check fails, stop and say that a person must run `/tessa:discover`. A shallow clone that lacks the commit fails the first check.

## What a change means in the manifest

Only `tessa/manifest.yaml` is edited. Ids that exist stay as they are.

| What changed in the code | Edit |
|---|---|
| A route was added | Add a feature: `id` in the style of the existing ones, `area` of the nearest existing feature, `kind` (`read`, `write` and so on, as the existing features use), a one-sentence `description` of what the handler does, `interfaces` and `roles` taken from the route's decorators and permission checks, `confidence` `medium` when the handler settles the behaviour and `low` when it does not. Add a `shapes` entry on the interface with `method` and `path`, and a `code` entry (the route file, forward slashes, relative to the repository root, at most 20 patterns) when the feature has none. Add an `examples` entry only when the file shows a real request or response; otherwise leave `examples` empty rather than invent one |
| A route's path or method changed (including a renamed file) | Update the `path` and `method` of the matching `shapes` entry and any `request.path` of the feature's examples. Keep the feature id. Update the `code` pattern when the file moved |
| A route's behaviour changed | Update the `description` and set `confidence: low` when the new rule is not clear from the code. Do not touch `criteria`: a person wrote or approved them |
| A route was deleted | Remove its feature only when no scenario and no coverage cell with scenarios names it. Otherwise leave the feature as it is and list it in the report as "route removed, feature kept" |
| A migration added or changed a table or column the manifest names | Update the entity in `data_model` and the `truth_sources` entry that reads it (new key field, tenant field, status field, soft delete). Mention a new table that matters for seeding in the notes of the `seeds` section |
| A migration drops a table or column | Remove it from `data_model` and `truth_sources` only when nothing else in the manifest refers to it; otherwise leave it and list it |
| A migration adds a table that nothing in the manifest needs | Do nothing |
| An OpenAPI file changed | Treat it as the routes it describes: compare its paths with the `shapes` of the interface |

Things that need another file are not done here: a new `${NAME}` variable (it needs `env.template`), a new interface base URL, a new flow, a new oracle, a new scenario. List them in the report.

A new feature starts at `confidence: low` when it writes data, changes permissions or depends on a rule that only a person can state. Nothing is asked: the report says which features are low and why, and `/tessa:author` or `/tessa:discover` raises the question later.

## The source section

```yaml
source:
  commit: <git rev-parse HEAD>
  branch: <git branch --show-current>
  dirty: <true when git status --porcelain printed anything before the edit>
```

It is updated last, so that the next refresh starts from the code this one read. When the work tree was clean, `dirty` is false.

## Validation

`validate_bundle` with `path` set to the repository root zips the folder in memory and compares it with the latest stored version: `diff_summary` is the answer to "what does this change do to the bundle". Read `fixup_items` first. The three passes and the stop rule are in `SKILL.md`. The report quotes the status, the completeness score and the diff from the tool, never from memory.

## What is not done here

- No upload. The result is a file change that people review. After it is merged, a person uploads the folder with `/tessa:discover` or the upload step of the team's pipeline.
- No scenario edits. A scenario that no longer fits a changed route is repaired through the normal authoring and review path.
- No answer to a question and no new question.
