# Faveo Helpdesk browser tests

End-to-end tests for Faveo Helpdesk, written in Python with [pytest](https://docs.pytest.org) and
[Playwright](https://playwright.dev/python/). They drive a real browser against a running Faveo
instance.

The Java/Selenium suite that used to live here was removed; it is still in the history of this
repository.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
cp .env.example .env        # then fill it in; .env is not committed
```

## Run

```bash
set -a; . ./.env; set +a
.venv/bin/pytest                     # everything
.venv/bin/pytest tests/tickets       # one module
.venv/bin/pytest -m issue            # only the tests written for reported issues
.venv/bin/pytest --headed --slowmo 300 tests/authentication
```

A test whose role has no account configured is skipped, not failed.

## What a test gets

| Fixture | What it is |
|---|---|
| `page` | A browser page for a visitor who is not signed in |
| `admin_page` | A page already signed in as an administrator |
| `agent_page` | A page already signed in as an agent |
| `client_page` | A page already signed in as a client (end user) |

Each role signs in once per run; every test then gets its own fresh browser context with that
session, so tests do not share cookies or state.

Pages are opened by path: `agent_page.goto("/canned/list")`. The address of the instance comes
from `FAVEO_BASE_URL`, never from a test.

## Rules for tests

- No addresses, user names or passwords in a test file. They come from the environment.
- Find elements the way a user does: `get_by_role`, `get_by_label`, `get_by_text`. Use an id or a
  CSS selector only when there is no accessible name.
- Assert with `expect(...)`, which waits. No fixed sleeps.
- Data a test creates gets a unique name (a `uuid` suffix), and the test removes it where the
  interface allows.
- A test written for a reported issue is named `test_issue_<number>_<words>.py`, is marked
  `@pytest.mark.issue(<number>)`, and lives in the folder of the module the issue is about.

## Modules

Tests are kept by module, one folder per product area under `tests/`. A folder is created with
its first test.

`authentication`, `tickets`, `users`, `organizations`, `departments`, `teams`, `sla`, `email`,
`knowledge_base`, `canned_responses`, `reports`, `dashboard`, `automation`, `admin_settings`,
`client_panel`, `service_desk`, `livechat`, `rmm`, and `general` for what fits nowhere else.

Paths, selectors and steps that several tests of a module share go in `pages/<module>.py`
(`pages/login.py` is the first), so a changed selector is fixed in one place.

## Layout

```
conftest.py                      the fixtures above
pytest.ini                       markers and defaults
pages/login.py                   the sign-in page: path, selectors, sign_in()
tests/authentication/            tests of signing in
tests/<module>/                  one folder per module
```
