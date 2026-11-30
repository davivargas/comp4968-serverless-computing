"""The audit trail end to end: a manager's change goes Lambda -> SQS -> audit-writer -> DynamoDB, and the
auditor reads it back through GET /audit/logs.

Writes: one project, created, renamed and deleted by the manager.
"""
import datetime
import time
import uuid

WAIT_SECONDS = 60


def wait_for_logs(api, params, expected_actions):
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        res = api.get("/audit/logs", params=params)
        assert res.status == 200, res
        actions = {log["action"] for log in res.body["logs"]}
        if expected_actions <= actions or time.monotonic() > deadline:
            return res.body["logs"]
        time.sleep(3)


def test_a_managers_change_reaches_the_auditor(manager, auditor):
    created = manager.post("/manager/projects", {"name": f"E2E audit {uuid.uuid4().hex[:8]}"})
    assert created.status == 201, created
    pid = created.body["projectId"]
    try:
        assert manager.patch(f"/manager/projects/{pid}", {"name": "E2E audit renamed"}).status == 200
    finally:
        assert manager.patch(f"/manager/projects/{pid}", {"isDeleted": True}).status == 204

    today = datetime.date.today()
    params = {"table": "project", "recordId": str(pid), "from": (today - datetime.timedelta(days=1)).isoformat(),
              "to": (today + datetime.timedelta(days=1)).isoformat()}
    logs = wait_for_logs(auditor, params, {"INSERT", "UPDATE", "DELETE"})

    by_action = {log["action"]: log for log in logs}
    assert set(by_action) >= {"INSERT", "UPDATE", "DELETE"}, f"Audit events missing after {WAIT_SECONDS}s: {logs}"
    assert all(log["changedBy"] == manager.me["employeeId"] for log in logs)
    assert by_action["UPDATE"]["newValues"] == {"name": "E2E audit renamed"}
    assert by_action["DELETE"]["newValues"] == {"is_deleted": True}
    stamps = [log["changedAt"] for log in logs]
    assert stamps == sorted(stamps, reverse=True), "Logs should be newest first"


def test_auditor_filters_and_pages(auditor, employee):
    found = auditor.get("/audit/employees", params={"search": employee.me["lastName"]})
    assert found.status == 200, found
    assert employee.me["employeeId"] in [e["employeeId"] for e in found.body["employees"]]

    page = auditor.get("/audit/logs", params={"limit": 2})
    assert page.status == 200, page
    assert len(page.body["logs"]) <= 2
    if page.body["nextToken"]:
        nxt = auditor.get("/audit/logs", params={"limit": 2, "nextToken": page.body["nextToken"]})
        assert nxt.status == 200, nxt
        assert not {l["auditId"] for l in nxt.body["logs"]} & {l["auditId"] for l in page.body["logs"]}


def test_staff_audit_access(payroll_admin, it_admin, employee):
    assert payroll_admin.get("/audit/logs", params={"limit": 1}).status == 200
    assert it_admin.get("/audit/logs", params={"limit": 1}).status == 200
    assert employee.get("/audit/logs", params={"limit": 1}).status == 403
    assert payroll_admin.get("/audit/employees", params={"search": "a"}).status == 403
