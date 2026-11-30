"""IT admin flow against the deployed API. Read-only: no accounts are created, because Cognito would
email a real invite. Changes to your own account are checked with requests the API refuses."""


def test_find_a_user(it_admin, employee):
    res = it_admin.get("/it/users", params={"search": employee.me["lastName"]})
    assert res.status == 200, res
    match = [u for u in res.body["users"] if u["employeeId"] == employee.me["employeeId"]]
    assert match and match[0]["status"] == "ACTIVE"
    assert "password" not in match[0]


def test_teams_positions_and_auditors(it_admin):
    teams = it_admin.get("/it/teams")
    assert teams.status == 200 and teams.body["teams"], teams
    positions = it_admin.get("/it/positions")
    assert positions.status == 200 and positions.body["positions"], positions
    assert all("hourlyRate" not in p for p in positions.body["positions"])
    auditors = it_admin.get("/it/auditors")
    assert auditors.status == 200, auditors
    assert all(a["role"] == "AUDITOR" for a in auditors.body["auditors"])


def test_it_admin_cannot_change_their_own_role_or_status(it_admin):
    me = it_admin.me["employeeId"]
    assert it_admin.patch(f"/it/users/{me}/role", {"role": "EMPLOYEE"}).status == 400
    assert it_admin.patch(f"/it/users/{me}/status", {"status": "DEACTIVATED"}).status == 400


def test_create_account_validates_before_creating_anything(it_admin):
    res = it_admin.post("/it/create-account", {"firstName": "E2E", "lastName": "Test", "email": "not-an-email",
                                               "positionId": 1, "hireDate": "2026-01-01"})
    assert res.status == 400, res
    assert "email" in res.body["error"]
