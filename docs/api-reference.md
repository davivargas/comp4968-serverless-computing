# Timely API reference

Every route the deployed backend serves, taken from the Lambda code in `backend/functions/` and the
shared layer in `backend/layers/common/python/payroll_common/`. The portal docs
([employee](employee-api.md), [manager](manager-api.md), [payroll admin](payroll-admin-api.md),
[IT](it-api.md)) describe the screens built on top of these routes.

## Base URL

The API is an API Gateway REST API, stage `prod`, defined in `backend/template.yaml` (stack `Timely`).

| Where | Base URL |
|---|---|
| Deployed web app | `https://<cloudfront-domain>/prod`. CloudFront forwards `/prod/*` to API Gateway, so the app calls its own origin (`TimelyWeb` output `WebApiUrl`) |
| Direct | The `Timely` stack output `ApiUrl` (`https://<api-id>.execute-api.us-west-2.amazonaws.com/prod`) |

Throttling is 25 requests per second with bursts of 50, on every route.

## Authentication

Every route sits behind a Cognito user pool authorizer.

1. Sign in to the `Timely` user pool. The web app uses SRP through Amplify; for testing you can use
   `ADMIN_USER_PASSWORD_AUTH` from the AWS CLI (needs AWS credentials).
2. Send the **ID token** as-is in the `Authorization` header (no `Bearer` prefix). Tokens last 60 minutes;
   refresh tokens last 12 hours.
3. Send `X-Active-Role` with the role you are acting as: `EMPLOYEE`, `MANAGER`, `PAYROLL_ADMIN`, `IT`
   or `AUDITOR`. If you leave it out, it defaults to `EMPLOYEE` (to `AUDITOR` for auditor accounts).

```bash
TOKEN=$(aws cognito-idp admin-initiate-auth --user-pool-id "$POOL_ID" --client-id "$CLIENT_ID" \
  --auth-flow ADMIN_USER_PASSWORD_AUTH --auth-parameters USERNAME=me@example.com,PASSWORD='...' \
  --query AuthenticationResult.IdToken --output text)
curl -H "Authorization: $TOKEN" -H "X-Active-Role: MANAGER" "$API/manager/timesheets?status=pending"
```

### How roles are checked

The API only reads the token's `sub` claim. It does not use Cognito groups. `payroll_common/auth.py`
looks the `sub` up in the database:

- **Employees** (`employee` table). Everyone holds `EMPLOYEE`, plus at most one extra role from the `role`
  table: `MANAGER`, `PAYROLL_ADMIN` or `IT`. `X-Active-Role` must be one of the roles the person holds.
- **Auditors** (`auditor` table) are outside reviewers, not employees. They can only act as `AUDITOR`, and
  only `GET /me`, `GET /audit/logs` and `GET /audit/employees` accept them. Every other route returns
  `403 Auditors can only use the audit log`.
- A deactivated account gets `403 Account is deactivated`, and a `sub` with no record gets
  `403 No employee record for this account`.
- Routes under `/employee/{id}/...` and `/manager/{id}/...` also check that `{id}` is the caller
  (`403 You can only access your own records`).
- Managers only see people on teams they manage, and only change projects they created.

## Conventions

- **Bodies** are JSON objects. Anything else returns `400 Request body must be a JSON object`.
- **Dates** are `YYYY-MM-DD` and **times** are `HH:MM` (24 h). "Today" and pay periods use BC time (UTC-7).
- **Money** is a number in CAD with 2 decimals. **IDs** are integers.
- **Lists** come wrapped in an object (`{ "entries": [...] }`). Paged lists take `limit` (1-200, default 50)
  and `offset`, and return `total` where the screen needs it. Sortable lists take `sort` and `order`
  (`asc` or `desc`).
- **Deletes** of projects, teams and positions are soft: send `{ "isDeleted": true }` on the `PATCH` route.
  Only `true` is accepted.
- **Success** is `200` with the resource, `201` when something was created, or `204` with no body.

### Errors

Every error has the same shape:

```json
{ "error": "Only 5 sick days are allowed per calendar year; 5 already used in 2026",
  "details": { "year": 2026, "allowed": 5, "used": 5, "remaining": 0 } }
```

`details` is `null` unless the route adds more context. The web app shows `error` to the user as written.

| Status | Meaning |
|---|---|
| 400 | Validation failed. The message names the field, e.g. `entries[2].startTime must be a time (HH:MM)` |
| 401 | No valid token |
| 403 | Wrong role, someone else's record, deactivated account, or an auditor outside the audit routes |
| 404 | Unknown route or record, or a record you are not allowed to see |
| 409 | The request conflicts with current data: overlapping entries, locked pay period, duplicate email or code, release not ready |
| 500 | Unexpected error. The body is just `{ "error": "Internal server error" }` and the details go to CloudWatch Logs |

Shared validation rules (`payroll_common/validate.py`): phone numbers are E.164 Canadian or US
(`+16045550142`); addresses are `{ street, city, province, postalCode, country }` with `country` `CA` or `US`,
a real province code and a postal code like `V6B 1A1` (or a ZIP code for `US`); emails are lower-cased.

## Routes

`Role` is the `X-Active-Role` the route needs. "Any" means any signed-in employee role.

### Session: `employee-profiles`

| Method | Path | Role | Notes |
|---|---|---|---|
| GET | `/me` | Any, including `AUDITOR` | `{ employeeId, firstName, lastName, availableRoles }`. Auditors get `employeeId: null`, `availableRoles: ["AUDITOR"]` and an `auditorId` |

### Employee

`{id}` is your own employee ID.

| Method | Path | Lambda | Request | Response and errors |
|---|---|---|---|---|
| GET | `/employee/{id}/profile` | employee-profiles | | `{ employeeId, firstName, lastName, email, position, payGrade, hourlyRate, phone, address, directDeposit }`. `directDeposit.accountNumber` is masked to the last 4 digits |
| PATCH | `/employee/{id}/profile` | employee-profiles | any of `{ phone, address, directDeposit: { institutionNumber (3 digits), transitNumber (5), accountNumber (7-12) } }` | The updated profile. The first direct-deposit save needs all three numbers. The account number is encrypted with KMS before it is stored |
| GET | `/employee/{id}/projects` | project-management | `?search=` | `{ projects: [{ projectCode, name, specialType }] }`: active projects you are assigned to, plus the Sick, Vacation and Miscellaneous codes (`specialType` set) |
| GET | `/employee/{id}/pay-period` | employee-timesheets | `?date=` (default today) | `{ start, end, payDate, isCurrent, editable }`. `editable` is false once the period is released. 404 before the first period |
| GET | `/employee/{id}/timesheets` | employee-timesheets | `?from=&to=` (required) | `{ entries: [{ timesheetId, employeeId, date, startTime, endTime, projectCode, submitted, approved }] }` |
| POST | `/employee/{id}/timesheets` | employee-timesheets | `{ entries: [{ date, startTime, endTime, projectCode }] }`, 1-200 entries | 201 with the saved entries. All or nothing. 400 bad times, unknown or closed project; 409 overlap (in the batch or with saved entries), released period, or more than 5 sick days in the year (`details` has the balance) |
| DELETE | `/employee/{id}/timesheets/{timesheetId}` | employee-timesheets | | 204. 409 if already submitted or the period is released |
| PATCH | `/employee/{id}/timesheets/submit` | employee-timesheets | `{ from, to }` inside one pay period | `{ entries }`. Submits every draft in the range. For the topmost person (no team, so no manager), entries are approved at once. 409 if there is nothing to submit or the range spans two periods |
| GET | `/employee/{id}/sick-days` | employee-timesheets | `?year=` | `{ employeeId, year, allowed, used, remaining, dates }` |
| GET | `/employee/{id}/aggregate-pay` | employee-pay | `?year=&granularity=ytd\|quarterly\|monthly` | `{ employeeId, year, granularity, periods: [{ label, start, end, hours, gross, deductions, net }] }`. This is the pay report on the employee dashboard |
| GET | `/employee/{id}/pay-stubs` | employee-pay | `?from=&to=` (pay dates) | `{ payStubs: [{ payDate, periodStart, periodEnd, hours, gross, net }] }`, newest first |
| GET | `/employee/{id}/pay-stubs/{payDate}` | employee-pay | | One stub: `hoursBreakdown` (regular, overtime, doubleOvertime, weekend, statHoliday, sick, vacation), `earnings` lines, `deductions` (federal and provincial tax, CPP, EI), `ytd` totals and the masked `depositAccount`. The browser builds the PDF from this. 404 if there is no stub for that date |
| GET | `/stat-holidays` | payroll-processing | `?year=` | `{ year, holidays: [{ date, name }] }`. Any employee role (not auditors), so the timesheet can colour holidays |

### Manager

Routes with `{id}` take your own employee ID.

| Method | Path | Lambda | Request | Response and errors |
|---|---|---|---|---|
| GET | `/manager/timesheets` | manager-timesheets | `?status=pending\|approved\|unsubmitted&employeeId=&from=&to=&sort=date\|employee&order=&limit=&offset=` | `{ timesheets: [entry + employeeName, projectName], limit, offset }` for people on your teams |
| GET | `/manager/timesheets/{id}` | manager-timesheets | | One entry. 404 if the employee is not on a team you manage |
| PATCH | `/manager/employees/{id}/timesheets/approve` | manager-timesheets | `{ from, to }` | `{ entries }`. Approves the whole range. 403 for your own timesheet; 409 if nothing is submitted or some entries are still drafts |
| PATCH | `/manager/employees/{id}/timesheets/reject` | manager-timesheets | `{ from, to }` | `{ entries }`. Sends every submitted entry back as a draft. 409 if the range touches a released period |
| GET | `/manager/projects` | project-management | | `{ projects: [{ projectId, projectCode, name, status, employeeCount }] }`: projects you created |
| POST | `/manager/projects` | project-management | `{ name, projectCode? }` | 201 with the project. The code defaults to the next free number. 409 if the code is taken |
| PATCH | `/manager/projects/{id}` | project-management | any of `{ name, status: ACTIVE\|CLOSED, isDeleted: true }` | The project, or 204 when deleted. 403 not yours; 400 system project; 409 deleting a project that has assignments or entries (close it instead) |
| GET | `/manager/projects/{id}/employees` | project-management | | `{ projectId, projectCode, employees: [{ employeeId, firstName, lastName, status }] }` |
| POST | `/manager/{id}/assign-employee` | project-management | `{ employeeId }`. Here `{id}` is the **project** ID | 201 `{ projectId, employeeId, alreadyAssigned: false }`, or 200 with `alreadyAssigned: true`. 400 if the person is not an active member of your teams (you can assign yourself); 409 if the project is closed |
| DELETE | `/manager/{id}/assign-employee/{employeeId}` | project-management | `{id}` is the project ID | 204. Past hours on the project stay valid and paid. 404 if not assigned |
| GET | `/manager/{id}/employees` | project-management | `?projectId=&sort=name\|id&order=` | `{ employees: [{ employeeId, firstName, lastName, email, status, position, team }] }` on your teams |

### Payroll admin

| Method | Path | Lambda | Request | Response and errors |
|---|---|---|---|---|
| GET | `/pa/pay-periods` | payroll-processing | `?limit=` (default 26, max 100) `&offset=` | `{ payPeriods: [{ payPeriodId, start, end, payDate, status, unapprovedCount, employeeCount, canRelease, releasedAt }] }`, newest first. Missing periods are created on read |
| PATCH | `/pa/payroll/{id}/release` | payroll-processing | | `{ payPeriodId, status: "RELEASED", paystubsCreated, paystubs }`. Computes every stub and locks the period. 409 if already released, not ended, entries unapproved (`details.unapprovedCount`), no entries, or a position has no wage. Employees without bank details are paid by cheque instead of blocking the release |
| GET | `/pa/employees` | payroll-reporting | filters `status, search, positionId, teamId, projectId`; period `payDate` or `fromPayDate`/`toPayDate` or `year` (default this year); `sort=id\|name\|position\|team\|gross\|hours`, paging | `{ total, aggregationPeriod, limit, offset, employees: [{ ..., hours, gross, deductions, net }] }` |
| GET | `/pa/employees/{id}` | payroll-reporting | same period filters | `{ employee, aggregationPeriod, aggregate: { hours, gross, deductions, net }, payStubs }` |
| GET | `/pa/positions` | payroll-processing | | `{ positions: [{ positionId, title, payGrade, hourlyRate, effectiveFrom, nextWage }] }` |
| POST | `/pa/positions` | payroll-processing | `{ title, payGrade, hourlyRate, effectiveFrom }` | 201 with the position. 409 if the title is taken |
| PATCH | `/pa/positions/{id}` | payroll-processing | any of `{ title, payGrade }`, `{ hourlyRate, effectiveFrom }` together, or `{ isDeleted: true }` | The position, or 204. A new wage must start after the latest released period, so past pay never changes. 409 deleting a position people still hold |
| POST | `/pa/stat-holidays` | payroll-processing | `{ date, name }` | 201 `{ date, name }`. 409 if it already exists or the date is in a released period |
| DELETE | `/pa/stat-holidays/{date}` | payroll-processing | | 204. 409 inside a released period |

### IT admin: `account-management`

User, team and position routes are detailed in [it-api.md](it-api.md).

| Method | Path | Request | Response and errors |
|---|---|---|---|
| GET | `/it/users` | `?status=&role=&teamId=&search=&sort=id\|name\|email&order=&limit=&offset=` | `{ total, limit, offset, users }` |
| GET | `/it/users/{id}` | | One user |
| POST | `/it/create-account` | `{ firstName, lastName, email, positionId, hireDate, phone?, address?, teamId?, role? }` | 201 with the user. Creates the Cognito user, which emails an invite, and the database row together; the Cognito user is removed if the database insert fails. 409 email used |
| PATCH | `/it/users/{id}` | any of `{ firstName, lastName, email, phone, address, positionId, teamId }` | The user. An email change is also made in Cognito |
| PATCH | `/it/users/{id}/status` | `{ status: ACTIVE\|DEACTIVATED }` | Deactivating also disables the Cognito user and signs them out. 400 for yourself; 409 for a manager whose team still has members |
| PATCH | `/it/users/{id}/role` | `{ role }`: `MANAGER`, `PAYROLL_ADMIN`, `IT`, or `EMPLOYEE`/`null` for none | 400 for yourself; 409 removing Manager from someone who still manages a team |
| POST | `/it/users/{id}/reset-password` | | `{ message }`. Cognito emails a reset code. 409 if deactivated |
| GET | `/it/teams` | | `{ teams: [{ teamId, name, managerId, managerName, memberCount }] }` |
| POST | `/it/teams` | `{ name, managerId }` | 201 with the team |
| PATCH | `/it/teams/{id}` | any of `{ name, managerId, isDeleted: true }` | The team, or 204 |
| GET | `/it/positions` | | `{ positions: [{ positionId, title, payGrade }] }`, without wages |
| POST | `/it/auditors` | `{ firstName, lastName, email }` | 201 `{ auditorId, firstName, lastName, email, status, role: "AUDITOR" }`. Cognito emails the invite. 409 if the email belongs to any account |
| GET | `/it/auditors` | `?status=&search=&sort=id\|name\|email&order=&limit=&offset=` | `{ total, limit, offset, auditors }` |
| GET | `/it/auditors/{id}` | | One auditor |
| PATCH | `/it/auditors/{id}/status` | `{ status: ACTIVE\|DEACTIVATED }` | The auditor. Deactivating disables the Cognito user and signs them out |
| POST | `/it/auditors/{id}/reset-password` | | `{ message }`. 409 if deactivated |

### Audit log: `audit-reader`

| Method | Path | Role | Request | Response and errors |
|---|---|---|---|---|
| GET | `/audit/logs` | `AUDITOR`, `PAYROLL_ADMIN`, `IT` | `?from=&to=` (default the last 90 days, at most 366), `table`, `recordId`, `changedBy` (employee ID), `action=INSERT\|UPDATE\|DELETE`, `limit` (1-200, default 50), `nextToken` | `{ logs: [audit event], nextToken }`, newest first. Pass `nextToken` back unchanged to get the next page; it is `null` on the last page |
| GET | `/audit/employees` | `AUDITOR` | `?search=` (required) `&limit=` (1-50, default 20) | `{ employees: [{ employeeId, firstName, lastName, email }] }`. Lets the auditor portal filter the log by person |

The auditor portal (`/auditor` in the web app, reached from "External auditor sign-in" in the landing page
footer) uses only these two routes and `GET /me`. It is read-only and exports the filtered log as CSV in the browser.

## Audit trail

Every write records what changed. Inside the database transaction, the Lambda calls
`payroll_common.audit.audit(...)` once per changed row. The events are queued in memory and sent to the
`AuditQueue` SQS queue after the transaction commits, in batches of 10, so a rolled-back change is never logged.

```json
{
  "auditId": "2f7c…",
  "table": "timesheet_entry",
  "recordId": "1042",
  "action": "UPDATE",
  "changedBy": 7,
  "changedByName": "Ana Lopez",
  "changedAt": "2026-11-27T18:04:11.123456+00:00",
  "oldValues": { "approved": false },
  "newValues": { "approved": true, "reviewed_by": 7 }
}
```

- `oldValues` is `null` for an `INSERT` and `newValues` is `null` for a hard `DELETE`. Soft deletes are logged
  as `DELETE` with `is_deleted` going from `false` to `true`.
- `password`, `account_no`, `institution_no`, `transit_no`, `sin` and `cognito_sub` are always replaced with
  `"[REDACTED]"`.
- `recordId` is a string. Composite keys are joined with `:` (`project_assignment` uses `projectId:employeeId`).
  Stat holidays use the date.
- `changedBy` is `null` for changes made by the system rather than a signed-in employee.

The `audit-writer` Lambda reads the queue and writes each event to the `AuditTable` DynamoDB table:
partition key `month` (`YYYY-MM` of `changedAt`), sort key `sk` (`changedAt#auditId`). The write is
conditional, so a message delivered twice is stored once. A message that fails is reported back as a batch
item failure, so only that message is retried. After 5 failed attempts it moves to
`AuditDeadLetterQueue`, which keeps messages for 14 days. `GET /audit/logs` queries one month partition at a time, newest first.

## Background functions

These have no HTTP route.

| Function | Trigger | What it does |
|---|---|---|
| `timesheet-reminder` | EventBridge Scheduler, 9:00 BC time: Friday (`EMPLOYEE`), Monday (`MANAGER`), Tuesday (`PAYROLL_ADMIN`) | Only sends on the right day of the pay period: the day before it ends for employees, 2 days after for managers, 3 days after for payroll admins. Publishes one message per active person to the `ReminderTopic` SNS topic: `{ role, name, firstName, email, periodStart, periodEnd, payDate }`. Invoke it with `{ "role": "MANAGER" }` (no `scheduled`) to send right away |
| `notification-worker` | The SQS queue subscribed to `ReminderTopic` | Sends the reminder email through SES from `ReminderSenderEmail`. If `ReminderRedirectEmail` is set, every email goes to that address instead, with the real recipient in the subject (for the demo) |
| `audit-writer` | `AuditQueue` (SQS) | Stores audit events in DynamoDB (see above) |
| `db-init` | Run by hand or by the deploy workflow | `{ "action": "schema" \| "migrate" \| "seed" \| "demo" \| "reset" }`: create the tables, apply migrations, add the first admin, load or remove demo data |

CloudWatch alarms email the team through the `AlertsTopic` SNS topic: errors on each Lambda, Lambda throttles, API Gateway 5xx
errors and latency, messages waiting in either dead-letter queue, failed reminder schedules, and RDS CPU, memory, storage and connections.
