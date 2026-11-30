"""Sign-in and role checks against the deployed API. Read-only."""


def test_request_without_a_token_is_rejected(anonymous):
    assert anonymous.get("/me", auth=False).status == 401


def test_each_role_signs_in_and_sees_its_roles(employee, manager, payroll_admin, it_admin):
    assert employee.me["availableRoles"] == ["EMPLOYEE"]
    assert set(manager.me["availableRoles"]) == {"EMPLOYEE", "MANAGER"}
    assert set(payroll_admin.me["availableRoles"]) == {"EMPLOYEE", "PAYROLL_ADMIN"}
    assert set(it_admin.me["availableRoles"]) == {"EMPLOYEE", "IT"}


def test_auditor_signs_in_without_an_employee_record(auditor):
    assert auditor.me["availableRoles"] == ["AUDITOR"]
    assert auditor.me["employeeId"] is None
    assert auditor.me["auditorId"]


def test_role_the_caller_does_not_hold_is_refused(employee):
    res = employee.get("/pa/pay-periods", role="PAYROLL_ADMIN")
    assert res.status == 403, res
    assert res.body["error"] == "You do not hold the selected role"


def test_route_for_another_role_is_refused(manager):
    res = manager.get("/it/users", role="MANAGER")
    assert res.status == 403, res


def test_employee_cannot_read_someone_elses_records(employee, manager):
    res = employee.get(f"/employee/{manager.me['employeeId']}/profile")
    assert res.status == 403, res
    assert res.body["error"] == "You can only access your own records"


def test_auditor_is_limited_to_the_audit_log(auditor, employee):
    assert auditor.get("/it/users").status == 403
    assert auditor.get(f"/employee/{employee.me['employeeId']}/profile").status == 403
    assert auditor.get("/stat-holidays").status == 403


def test_errors_use_the_shared_shape(employee):
    res = employee.get(f"/employee/{employee.me['employeeId']}/timesheets")
    assert res.status == 400
    assert set(res.body) == {"error", "details"}
    assert "from" in res.body["error"]
