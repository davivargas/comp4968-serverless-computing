# Project overview

## Structure

Timely has a React 19 / TypeScript frontend built with Vite (`frontend/`) and a serverless AWS backend
(`backend/`). React Router defines the landing page, Cognito sign-in and the five role portals in
`frontend/src/App.tsx`. Every route, role check, error and the audit event format are in the
[API reference](api-reference.md).

| Area | Responsibility |
|---|---|
| `backend/template.yaml` | SAM template for the `Timely` stack: VPC, RDS PostgreSQL, Cognito, API Gateway, 13 Lambdas, SQS, SNS, DynamoDB, KMS, EventBridge Scheduler, CloudWatch alarms |
| `backend/functions/*` | One Lambda per area: 9 behind the API, plus `audit-writer`, `timesheet-reminder`, `notification-worker` and `db-init` |
| `backend/layers/common` | `payroll_common` layer shared by every Lambda: routing, auth and role checks, database, validation, audit queue, pay rules |
| `backend/db` | Schema, migration, seed and demo data |
| `backend/tests` | Unit tests (layer), DB tests (SQL against PostgreSQL) and integration tests (each Lambda) |
| `frontend/infra/template.yaml` | `TimelyWeb` stack: private S3 bucket and CloudFront |
| `frontend/src/pages/employee` | Time entry/submission, earnings dashboard, pay stubs, profile |
| `frontend/src/pages/it` | Account creation, roles, titles, status, credentials, teams, auditor accounts |
| `frontend/src/pages/manager` | Team timesheet review, projects and assignments, team directory |
| `frontend/src/pages/payroll_admin` | Payroll dashboard, employee directory and records, payroll releases, positions, and stat holidays |
| `frontend/src/pages/auditor` | Read-only audit log for external auditors, with filters and CSV export (unlisted; linked from the landing page footer) |
| `frontend/src/lib/{employee,it,manager}` | Typed API contracts, mock implementations, placeholder sessions, domain helpers |
| `frontend/src/lib/payroll_admin` | Payroll Admin API types/client, mock data, and domain helpers |
| `frontend/src/components/ui` | Shared Radix/shadcn-style controls, cards, tables, sidebar, dialogs, charts |
| `frontend/src/components/it` | Reusable IT-specific tables and dialogs |
| `frontend/src/components/PageHeader.tsx` | Shared page heading and action layout |
| `frontend/src/index.css` | Tailwind setup, shared theme tokens and light/dark styles |
| `docs/api-reference.md` | The deployed API: authentication, conventions, every route, audit trail, background functions |
| `docs/*-api.md` | What each portal expects from the API |

The Payroll Admin portal is available under `/payroll` and uses a dedicated layout and API layer.
Its API contract is documented in [`payroll-admin-api.md`](payroll-admin-api.md). Employee pay-stub
PDFs are generated in the browser with jsPDF.

## Portal patterns

Each portal owns a layout and domain-specific pages, types, API interface, and mock implementation.
`VITE_API_BASE_URL` selects HTTP instead of a browser mock. Shared UI components supply typography,
spacing, colors, tables, cards, dialogs, notifications, and responsive sidebars. Manager follows the
IT layout structure and uses shared employee date/hour formatting helpers.

Manager has Dashboard, Timesheets, Projects, and Team routes under `/manager`. Approvals/rejections
operate on whole employee pay periods. Project management includes creation, rename, close/reopen,
restricted soft deletion, viewing assignments, and assigning active team members or the manager.
Its seeded data persists in `mock.manager.v1` in localStorage.

Payroll Admin has Dashboard, Employee Directory, Employee Records, Payroll Releases, Positions, and
Stat Holidays views under `/payroll`. The Dashboard summarizes employee and current pay-period
readiness metrics; there is no Payroll Admin Audit Log page or route. The employee views support period-aware pay
aggregation and filters. Payroll Releases displays periods and release eligibility and calls the
period release endpoint; positions and stat holidays use their documented management endpoints.
The mock implementation supports local portal workflows when `VITE_API_BASE_URL` is not configured.

## Known limitations

1. **Mock mode keeps each portal's data separate.** Without `VITE_API_BASE_URL`, each portal uses its own
   browser mock, so an employee's submission does not show up in the Manager mock. The deployed app always
   uses the real API.
2. **Reports are pay reports.** Employees see their pay by year, quarter and month, and payroll admins see
   pay by employee for a pay date, a range of pay dates or a year. There are no reports by project or by week.
3. **Email is used for reminders only.** Pay stubs are viewed and downloaded in the app; nothing emails
   them, and approvals and rejections are not emailed.
4. **Build/lint have warnings.** Vite reports the existing `__dirname` configuration and large output chunks.
   Oxlint reports Fast Refresh/export and React-effect/purity warnings across existing files and portals.
   These are warnings, not build errors.

## Validation

From `backend` (the `Backend` workflow runs the same suite before every deploy):

```text
pip install -r requirements-dev.txt
pytest -ra
```

Unit tests cover the `payroll_common` layer (auth, validation, pay rules, release). DB tests run the SQL
against PostgreSQL in Docker and are skipped when Docker is not running. Integration tests call each
Lambda handler with API Gateway events. End-to-end tests (`pytest -m e2e`) sign in to Cognito as each role
and call the deployed API; they are skipped unless a deployment and credentials are configured. See
[`backend/tests/README.md`](../backend/tests/README.md).

From `frontend`:

```text
npm.cmd run build
npm.cmd run lint
npm.cmd run test:manager
```

Manager checks exercise filters, pagination, whole-period review guards and transitions, unique codes,
project deletion/closing rules, assignment eligibility/idempotence, and persistence writes. They use
an in-memory localStorage stand-in and do not modify browser demo data. They do not replace browser
interaction testing or authenticated backend integration tests.

## Deployment

Two GitHub Actions workflows, each deploying its own CloudFormation stack in us-west-2:

| Workflow | Runs on | Does |
|---|---|---|
| `Backend` (`deploy-backend.yml`) | changes under `backend/` | pytest, then `sam deploy` of `backend/template.yaml` (stack `Timely`: API, Lambdas, database, Cognito) |
| `Frontend` (`deploy-frontend.yml`) | changes under `frontend/`, and after each successful backend deploy | lint, UI tests, manager checks and build; on `main`, deploys `frontend/infra/template.yaml` (stack `TimelyWeb`: S3 bucket + CloudFront), then builds against both stacks and publishes the app |

Keeping the hosting in its own stack means a backend template change can't delete the site.
The built app sits in a private S3 bucket behind CloudFront (`TimelyWeb` stack output `WebsiteUrl`). CloudFront also
forwards `/prod/*` to API Gateway, so the deployed app calls the API on its own origin (`WebApiUrl`).
The build settings (`VITE_API_BASE_URL`, `VITE_COGNITO_USER_POOL_ID`, `VITE_COGNITO_CLIENT_ID`) are read
from the stack outputs during the deploy; they are public values, so there are no secrets to store.
For local development, `.env.local` still points at the API Gateway URL directly.

