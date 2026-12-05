# Repair reference

## What counts as a repair

A step of a browser scenario fails when its element cannot be found. The browser adapter of Tessa classifies why and saves it on the step as `failure_code`:

| `failure_code` | Meaning | Repaired? |
|---|---|---|
| `element_missing` | the locator matches nothing on the page, or a wait step expected an element that is not there | yes, and only this |
| `element_not_visible` | the element exists but is hidden or covered | no: the page changed behaviour, a person must look |
| `other` | anything else: a wrong value, a blocked navigation, a page that never reached its state, a locator that matches several elements | no |

The step also saves `failed_target` (the locator it looked for, as `selector=...` or `role=... name=...`) and the page address. `list_repair_candidates` reads them from the latest finished suite runs of the target and returns a scenario only when:

- the scenario is accepted and its latest verdict is a failure,
- the run executed the current version of the scenario (a scenario that changed since is not a candidate),
- the failing step of its last attempt has `failure_code` `element_missing`,
- no repaired version of it waits for review.

`last_passing_run_id` is the most recent earlier run in which the scenario passed. Use it to see what the page looked like when the flow worked. `age_seconds` says how old the failure is; a failure of several days can already be fixed in the app.

## Why a wrong value is not repaired

A selector that no longer matches says the page was reorganised. A page that shows 4 rooms instead of 3, or an error where a confirmation used to be, says the app behaves differently. Repairing that would change what the scenario proves and hide the defect. When the reason of the failure or the page shows anything of that kind, stop and tell the user it looks like an app bug, and offer `/tessa:explain` on a finding if there is one.

## Finding the element

Read the page with `live_act` `read` and compare with what the scenario knew about the element:

| Evidence | Example |
|---|---|
| role | the old locator was a button; the new element is a button |
| visible text | "Send" became "Submit"; "Book" became "Reserve" |
| neighbours | the same text field stands before it, the same heading above it |
| what the next step expects | after the click, the page must show the reply |
| the old locator | an id such as `#send-message` often hints at the purpose, with the words changed |

One element must fit on role and neighbourhood, and the click must lead where the next steps go. If two buttons fit, or the text changed to something that means another action ("Send" to "Delete"), stop.

## The edit

Only locators change. A locator is a `target` (`role` and `name`, or `selector`) and the entries of `expect.dom_state.visible` and `hidden`. Replace the old locator of the same element, and nothing else.

```yaml
# before
  - adapter: browser
    action: click
    target:
      selector: "#send-message"

# after
  - adapter: browser
    action: click
    target:
      role: button
      name: Submit
```

Never change a `value`, a `url`, a `text_contains`, a `text_not_contains`, a `url` expectation, the step count or the order. A repair that needs one of them is not a repair: tell the user what the page does now and let them decide.

## How the new version is marked

`upload_bundle` takes `repaired_from` with `scenario_id`, `run_id` and `step_index` from the candidate. After the upload, Tessa checks that the run belongs to the same target, that the step failed with `element_missing` in its last attempt and that the scenario now has a newer version. It then saves, with the scenario, `repaired_from`: the old version, the run, the step, the old locator and the reason the run gave. The Review page shows a "Repaired" mark with the old locator and the reason, and a filter for repaired scenarios.

The new version is validated, dry-run twice and reviewed like every other. Tessa refuses the mark with an error when the failure was not a missing element (`not_element_missing`), when the step did not fail (`not_a_failed_step`), when the run is of another target (`run_not_of_target`) or when the scenario has no newer version (`not_a_new_version`, `no_pending_version`). The upload itself stays; say that the mark was refused and why.

## Errors

| Code | Meaning | Do |
|---|---|---|
| `production_refused` | the target is production | stop; repair runs on QA only |
| `target_not_ready` | no valid bundle or an incomplete environment | `/tessa:connect` shows what is missing |
| `too_many_sessions` | another session is open | ask whether to wait |
| `no_open_session` | this plugin session did not open that session | call `open_live_session` |
| `session_not_open` | the session ended | read it with `get_live_session`, then report |
| `actions_exhausted` | no actions left | finish the session and report what you found |
| `not_element_missing` | the failure was something else | do not repair; say what the failure was |
| `not_a_new_version` | the uploaded scenario is identical to the failed version | check that the file was edited |

## Limits

One candidate per session. The caps are small on purpose: a flow that needs more than 20 actions to reach the failing step is better re-recorded with `/tessa:author`. A scenario that signs in as part of what it tests cannot be replayed in a signed-in session; tell the user and stop.
