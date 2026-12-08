# Tessa demo app

A small hotel assistant that Tessa tests in the demo. It has a REST API, a chat stream, a login page and a chat page for a real browser, all served from the `truth_fixture` Postgres database. One known defect is switched on at start: the rooms list ignores the `status` filter (`dirty_filter_ignored`), so the first run of the demo ends in a real finding.

- `tessa_demo/` is the app. `python -m tessa_demo --help` lists its options.
- `bundle/tessa/` is the bundle that describes it: manifest, scenarios, oracles and seeds. The API ships it and the demo button uploads it.
- `tessa_demo/tessa/` is a second, smaller bundle with an in-memory dataset. The worker tests use it.

The bundle carries one check of each exact kind. `demo-room-rate` reads `GET /api/rooms/{number}/rate`, which the app rounds to one decimal, and compares it with the oracle `room_rate` within 0.05. The invariant `no_stuck_bookings` runs the oracle `stuck_bookings`, which returns the bookings pending for more than 7 days; the seed plants one, booking 7005 in room 20008, pending since 2026-08-01, so the rule always finds one violation. `demo-dirty-cases` runs the rooms list for the 20 cases in `seeds/cases.csv` (status and expected count) and passes when at least 95 percent are right. It passes without the defect and fails with `dirty_filter_ignored` on, because the list then returns all 8 rooms for every case.

Two switches, both off by default, change the app so that the suite can follow it. They are read when the app starts.

- `TESSA_DEMO_RENAME_BUTTON=1` renames the send button of the chat page: its id `send-message` becomes `submit-message` and its label `Send` becomes `Submit`. The scenario `demo-browser-send` keeps the old selector `#send-message`, so it fails on that step with the failure code `element_missing`. The scenario `demo-browser-login` does not click that button and still passes.
- `TESSA_DEMO_NEW_ROUTE=1` adds `GET /qa/rooms/availability`, which returns the number of clean rooms and their numbers. The route is part of the OpenAPI document of the app (`create_app().openapi()`), so a route diff sees it.

`create_app(rename_button=True, new_route=True)` sets them in code, which the tests use.

The accounts and tokens are fixed development values (see `tessa_demo/dataset.py`). The demo is a test double. Do not point it at anything real.
