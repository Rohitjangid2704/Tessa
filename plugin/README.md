# The tessa plugin for Claude Code

Drive the Tessa QA harness from Claude Code. The plugin connects to your Tessa API with a personal token, adds fourteen skills, and shows Tessa's news in your session. Claude Code reads your repository on your machine and calls Tessa. Tessa never calls Claude Code and never holds your repository.

Install and use it with [Using Tessa with Claude Code](../docs/07-claude-code.md). The short version:

```bash
claude plugin marketplace add https://github.com/Rohitjangid2704/Tessa
claude plugin install tessa@tessa
```

Claude Code then asks for four settings:

| Setting | What to enter |
|---|---|
| Tessa API URL | the origin of the API, such as `http://localhost:8000`, without `/api/v1` |
| Tessa personal token | the `ipt_` token from Settings, Tokens in the web app. It is kept in the OS credential store |
| Targets to watch | optional: target ids whose findings and runs should reach your session |
| Push channel | leave it off. It is a research preview |

You need Claude Code 2.1 or newer and Node 24.20.0 or newer on your PATH.

## What is in this folder

| Path | What it is |
|---|---|
| `.claude-plugin/plugin.json` | the manifest and the four settings |
| `.mcp.json` | starts the MCP server, which exposes the Tessa API as tools |
| `skills/` | `connect`, `discover`, `run`, `explain`, `fix`, `propose`, `author`, `mutants`, `hooks`, `explore`, `converse`, `refresh`, `repair` and `affected`. Each has a `SKILL.md` and a `reference.md` |
| `hooks/hooks.json` and `scripts/` | the three hooks: a hint (or a missing-token warning) at session start, Tessa's news at each prompt, and a short summary sent to Tessa when the session ends |
| `server/` | the TypeScript source and tests of the MCP server. `server/dist/server.cjs` is the built file that `.mcp.json` runs. It is committed, and the lifecycle tests run against it |
| `bin/tessa-loop` | runs one skill headless, see below |
| `routines/propose-nightly.md` | the instructions of a scheduled Claude Code routine that refreshes the proposal, see below |
| `routines/refresh-bundle.md` | the instructions of a second routine that updates `tessa/manifest.yaml` when routes or migrations change, see below |

The Stop hook sends the first 500 characters of Claude's last message to Tessa, after masking tokens. Remove its entry from `hooks/hooks.json` if you do not want that.

## Work on the plugin

```bash
cd plugin/server
npm ci
npm test
```

- `npm test` runs the unit tests and then `claude plugin validate`, so it needs the Claude Code CLI on your PATH. `npx vitest run` runs the unit tests alone.
- The server needs Node 24.20.0 or newer (`engines` in `package.json`).
- After a change to `src/`, run `npm run build` and commit `dist/server.cjs` with it.
- After a change to the API, run `npm run api:types` here to regenerate `src/api.d.ts` from `api/openapi.json`.
- `npm run e2e:real` runs the plugin against a real API. It does nothing unless `TESSA_URL` and `TESSA_TEST_TOKEN` are both set.

## Unattended runs

There are two ways to run the plugin with nobody at the keyboard.

### `bin/tessa-loop`

`tessa-loop` runs one skill headless (`claude -p`) in a repository and prints one JSON result. On Windows use `tessa-loop.cmd`.

```bash
tessa-loop <propose|discover|author|explain|run> --target <id> --repo <path> \
  [--finding <id>] [--items <id,id,...>] [--max-turns N] [--timeout-minutes N] [--max-budget-usd N]
```

- **Environment.** `CLAUDE_CODE_OAUTH_TOKEN` (create it with `claude setup-token`) makes the run use the Claude subscription of its owner. `TESSA_LOOP_CLAUDE_BIN` points at the `claude` executable when it is not on PATH. The plugin must already be installed on the machine with its URL and token settings saved.
- **Limits.** The defaults are 60 turns and 60 minutes. `--max-turns` goes up to 500 and `--timeout-minutes` up to 240.
- **What the command line confirms.** Starting the runs and dry runs that the skill names for this target, and nothing else. Filling environment values from a `.env` file, deploying, pushing a branch and any write on a production target are not confirmed, so the run stops with the outcome `blocked` and the reason.
- **Exit codes.** `0` done, `1` blocked, `2` a usage error, a transport failure, a timeout or `claude` not found.

### A scheduled routine

`routines/propose-nightly.md` holds the instructions of a Claude Code routine that refreshes `tessa/proposal.yaml` on a schedule and opens a pull request for it. Paste everything below the line of that file into the Instructions box of a routine (claude.ai/code/routines) that has your application repository selected, after replacing `<TARGET_ID>` and `<MARKETPLACE_SOURCE>`.

The routine changes one file, `tessa/proposal.yaml`. It never ticks a proposal item, starts a run or uploads a bundle.

- **Connection.** The session needs the plugin's two settings, the API URL and a token. Create a token for the routine alone in Settings, Tokens, so that you can revoke it without touching your own. The routine stops when `whoami` returns the role `viewer`, so the token needs a higher role. The plugin reads the values as `TESSA_URL` and `TESSA_TOKEN` in the server, and as `CLAUDE_PLUGIN_OPTION_API_URL` and `CLAUDE_PLUGIN_OPTION_API_TOKEN` in the hooks. How a cloud session receives plugin settings is a Claude Code setting. See the Claude Code documentation on routine environments.
- **Network.** The cloud session must reach the Tessa API, so a URL on `localhost` does not work. It must also reach the source you gave to `claude plugin marketplace add`, and your git host, to push the branch `tessa/proposal` and open the pull request. Allow those hosts in the routine's network settings. A cloud routine may be limited to pushing branches with a fixed prefix; if the push of `tessa/proposal` is refused, allow pushes to that branch in the routine's settings.
- **Schedule.** Once a night is enough. When the proposal is unchanged, the routine opens no pull request. When one is open, it updates it.
- **Production.** The routine stops on a target whose tier is `production`.

### A second routine: the bundle follows the code

`routines/refresh-bundle.md` is set up the same way, with the same two placeholders and the same connection, network and production rules. It runs the `refresh` skill: it asks Tessa which commit the latest bundle was written from (`bundle_watch`), lists with git the route files, migrations and schema files that changed since that commit, reads only those files and edits `tessa/manifest.yaml` as little as it can. When nothing that matters changed, it opens no pull request.

The routine changes one file, `tessa/manifest.yaml`. It never edits scenarios, the proposal, criteria or any other file of `tessa/`, and it never uploads a bundle.

- **Branch and pull request.** It pushes `tessa/bundle-refresh` (never the default branch) and opens or updates the pull request `Tessa: bundle follows the code`. The body lists the changed routes and migrations, the feature ids added, removed and changed, what was kept or left for a person, and the bundle diff that Tessa returned.
- **Network.** As above, but the branch is `tessa/bundle-refresh`. A cloud routine may be limited to pushing branches with a fixed prefix; if the push is refused, allow pushes to this branch in the routine's settings. The clone must have the history back to the commit of the stored bundle; the routine fetches the rest of a shallow clone.
- **Schedule.** Once a night is enough. It needs a bundle that records its commit in the `source` section, which `/tessa:discover` writes. Without one, the routine stops and says that a person must run `/tessa:discover`.
- **After the merge.** Nothing is uploaded to Tessa until a person merges the pull request and uploads the folder (Target, Bundles, Upload in the web app, or the upload tool from Claude Code). The repository has no pipeline step that uploads a bundle.
