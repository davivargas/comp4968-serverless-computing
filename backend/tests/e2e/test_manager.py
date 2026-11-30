"""Manager flow against the deployed API.

Writes: one project, created, renamed, closed and then deleted. Approve and reject are only checked
with requests the API refuses, so no real timesheet changes state.
"""
import datetime
import uuid


def test_team_and_timesheets_are_limited_to_my_teams(manager, employee):
    team = manager.get(f"/manager/{manager.me['employeeId']}/employees")
    assert team.status == 200, team
    ids = {e["employeeId"] for e in team.body["employees"]}
    assert employee.me["employeeId"] in ids

    sheets = manager.get("/manager/timesheets", params={"limit": 50})
    assert sheets.status == 200, sheets
    assert {t["employeeId"] for t in sheets.body["timesheets"]} <= ids


def test_manager_cannot_review_their_own_timesheet(manager):
    today = datetime.date.today().isoformat()
    res = manager.patch(f"/manager/employees/{manager.me['employeeId']}/timesheets/approve", {"from": today, "to": today})
    assert res.status == 403, res


def test_manager_cannot_review_someone_outside_their_teams(manager, payroll_admin):
    today = datetime.date.today().isoformat()
    res = manager.patch(f"/manager/employees/{payroll_admin.me['employeeId']}/timesheets/approve", {"from": today, "to": today})
    assert res.status == 404, res


def test_project_lifecycle(manager, employee):
    name = f"E2E test {uuid.uuid4().hex[:8]}"
    created = manager.post("/manager/projects", {"name": name})
    assert created.status == 201, created
    pid = created.body["projectId"]
    try:
        assert created.body["status"] == "ACTIVE" and created.body["employeeCount"] == 0
        assert pid in [p["projectId"] for p in manager.get("/manager/projects").body["projects"]]

        renamed = manager.patch(f"/manager/projects/{pid}", {"name": name + " renamed"})
        assert renamed.status == 200 and renamed.body["name"] == name + " renamed", renamed

        closed = manager.patch(f"/manager/projects/{pid}", {"status": "CLOSED"})
        assert closed.status == 200 and closed.body["status"] == "CLOSED", closed

        assign = manager.post(f"/manager/{pid}/assign-employee", {"employeeId": employee.me["employeeId"]})
        assert assign.status == 409, assign
    finally:
        deleted = manager.patch(f"/manager/projects/{pid}", {"isDeleted": True})
        assert deleted.status == 204, deleted
    assert pid not in [p["projectId"] for p in manager.get("/manager/projects").body["projects"]]
