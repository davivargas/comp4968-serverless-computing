"""Payroll admin flow against the deployed API.

Never releases a pay period: release is only called on a period the API refuses to release. The only
write is a stat holiday in 2099, which the test removes again.
"""
import pytest


def test_pay_periods_show_release_readiness(payroll_admin):
    res = payroll_admin.get("/pa/pay-periods", params={"limit": 6})
    assert res.status == 200, res
    periods = res.body["payPeriods"]
    assert periods, "No pay periods"
    for p in periods:
        if p["canRelease"]:
            assert p["status"] == "OPEN" and p["unapprovedCount"] == 0 and p["employeeCount"] > 0


def test_a_released_period_cannot_be_released_again(payroll_admin):
    periods = payroll_admin.get("/pa/pay-periods", params={"limit": 100}).body["payPeriods"]
    released = next((p for p in periods if p["status"] == "RELEASED"), None)
    if released is None:
        pytest.skip("No released pay period to try")
    res = payroll_admin.patch(f"/pa/payroll/{released['payPeriodId']}/release")
    assert res.status == 409, res
    assert res.body["error"] == "This pay period has already been released"


def test_employee_directory_and_record(payroll_admin, employee):
    listing = payroll_admin.get("/pa/employees", params={"search": employee.me["lastName"], "limit": 10})
    assert listing.status == 200, listing
    assert employee.me["employeeId"] in [e["employeeId"] for e in listing.body["employees"]]

    record = payroll_admin.get(f"/pa/employees/{employee.me['employeeId']}")
    assert record.status == 200, record
    agg = record.body["aggregate"]
    assert abs(agg["gross"] - agg["deductions"] - agg["net"]) < 0.05


def test_positions_have_wages(payroll_admin):
    res = payroll_admin.get("/pa/positions")
    assert res.status == 200, res
    assert res.body["positions"]
    assert all(p["hourlyRate"] is not None for p in res.body["positions"])


def test_stat_holiday_add_and_remove(payroll_admin, employee):
    day = "2099-12-30"
    payroll_admin.delete(f"/pa/stat-holidays/{day}")
    added = payroll_admin.post("/pa/stat-holidays", {"date": day, "name": "E2E test holiday"})
    assert added.status == 201, added
    try:
        seen = employee.get("/stat-holidays", params={"year": 2099})
        assert day in [h["date"] for h in seen.body["holidays"]]
        assert payroll_admin.post("/pa/stat-holidays", {"date": day, "name": "Again"}).status == 409
    finally:
        removed = payroll_admin.delete(f"/pa/stat-holidays/{day}")
        assert removed.status == 204, removed
