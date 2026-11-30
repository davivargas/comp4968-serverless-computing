# Backend tests

## Setup

Run these from `backend/` in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

If PowerShell refuses to run `Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.

To check the setup worked, run `python -c "import pg8000, pytest; print('ok')"`. It should print `ok`.

### Docker, for the database tests

The tests in `tests/db/` need [Docker Desktop](https://www.docker.com/products/docker-desktop/) installed and **running** before you start pytest. pytest starts and removes the database container itself, but it can't start Docker for you.

To check that Docker is running, run `docker version`. It should list both a `Client` and a `Server` section; if the `Server` part shows an error, open Docker Desktop and wait until it says it's running.

If Docker isn't running, pytest **skips** the database tests instead of failing: they show as `s` in the output and the summary ends with something like `470 passed, 49 skipped`. Everything else still runs, but the SQL hasn't been tested. Run `pytest -rs` to see why tests were skipped.

## Running the tests

Run these from `backend/` with the virtual environment active:

```powershell
pytest              # all tests
pytest tests/unit   # only one folder
pytest tests/db     # only the database tests (needs Docker running)
pytest -v           # show each test by name
pytest -rs          # explain any skipped tests
```

The settings are in `backend/pytest.ini`:
- pytest only looks for tests inside `tests/`.
- `tests/` and `layers/common/python/` are on the import path, so tests can import `helpers` and `payroll_common` directly.
- Test files in different folders can have the same name without clashing.

## Shared helpers

`tests/helpers/` has building blocks for new tests:

- `events.py`: `api_event()` and `sqs_event()` build the events AWS sends to a Lambda.
- `lambdas.py`: `load_lambda("employee-pay")` imports that Lambda's `lambda_function.py`.
- `fakes.py`: `FakeDB` answers SQL by text fragment and records every statement. `FakeCognito` records Cognito admin calls.

Swap these in with pytest's `monkeypatch`. Don't replace modules in `sys.modules`: that leaks into every other test file in the run.

## Database tests

`tests/db/` runs the real SQL against a real PostgreSQL 16 (the same major version as RDS). With Docker running (see Setup), pytest starts a temporary Postgres container, gives each test its own fresh copy of `db/schema.sql`, and removes the container when it finishes. The first run downloads the `postgres:16-alpine` image (about 100 MB); after that, the container starts in a few seconds.

`tests/helpers/pg.py` has small helpers for these tests: `insert()` adds a row and returns it, and `sqlstate()` reads the Postgres error code, e.g. `helpers.pg.UNIQUE` for a duplicate.

## End-to-end tests

`tests/e2e/` signs in to Cognito as each role and calls the **deployed** API through API Gateway, Lambda, RDS,
SQS and DynamoDB. They are skipped unless you configure a deployment and credentials, so `pytest` and the
`Backend` workflow run without them.

| File | Checks |
|---|---|
| `test_access.py` | No token gets 401; each role's `/me`; wrong role, someone else's records and auditor limits get 403; the error shape |
| `test_employee.py` | Profile masks the bank account; projects include Sick, Vacation and Misc; pay stubs and the quarterly pay report; sick-day balance; logs a draft entry, rejects an overlap, then deletes it |
| `test_manager.py` | Team and timesheets limited to your teams; can't review yourself or other teams; project create, rename, close and delete |
| `test_payroll_admin.py` | Pay-period readiness; a released period can't be released again; employee directory and record; position wages; adds and removes a 2099 stat holiday |
| `test_it_admin.py` | User search, teams, positions and auditors; can't change your own role or status; bad input is rejected before any account is created |
| `test_audit_trail.py` | A manager's project change reaches the auditor through SQS and DynamoDB (waits up to 60 s); auditor search and paging; which roles can read the log |

The tests only make changes they undo: one draft timesheet entry, a test project and a 2099 stat holiday,
each removed in the same test (a removed project is soft-deleted, and the audit log keeps a record of it).
They never submit, approve, reject or release anything, and never create accounts, because Cognito would
email a real invite.

### Running them

They sign in as the demo accounts (`sam.silva`, `oliver.fraser`, `grace.wong`, `ben.ng` and `auditor@test.com`),
so the demo data must be loaded. The API URL and Cognito IDs are read from `frontend/.env.local` if you have
it; otherwise set `E2E_API_URL` (ending in `/prod`), `E2E_USER_POOL_ID` and `E2E_CLIENT_ID`.

Signing in uses `ADMIN_USER_PASSWORD_AUTH`, so you need AWS credentials allowed to call
`cognito-idp:AdminInitiateAuth` on the user pool, and the demo password:

```powershell
$env:E2E_PASSWORD = "<demo password>"
pytest -m e2e
```

Without those AWS permissions, sign in to the web app, copy each role's ID token, and pass the tokens instead:

```powershell
$env:E2E_TOKEN_EMPLOYEE = "<id token>"   # also E2E_TOKEN_MANAGER, _PAYROLL_ADMIN, _IT, _AUDITOR
pytest -m e2e
```

A role with no token or password is skipped. To sign in as other accounts, set `E2E_<ROLE>_EMAIL`,
e.g. `E2E_MANAGER_EMAIL`. To leave them out of a run, use `pytest -m "not e2e"`.
