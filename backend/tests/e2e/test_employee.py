"""Employee flow against the deployed API.

The only write is one draft timesheet entry, which the test deletes again. Nothing is submitted.
"""
import datetime

import pytest

# Early-morning slots, so the test entry is unlikely to overlap the demo data.
SLOTS = [("05:00", "05:15"), ("05:15", "05:30"), ("04:30", "04:45"), ("04:00", "04:15")]


def path(api, rest=""):
    return f"/employee/{api.me['employeeId']}{rest}"


def test_profile_hides_the_bank_account_number(employee):
    res = employee.get(path(employee, "/profile"))
    assert res.status == 200, res
    assert res.body["employeeId"] == employee.me["employeeId"]
    deposit = res.body["directDeposit"]
    if deposit:
        assert deposit["accountNumber"].startswith("****")
        assert len(deposit["accountNumber"]) == 8


def test_projects_include_the_shared_time_codes(employee):
    res = employee.get(path(employee, "/projects"))
    assert res.status == 200, res
    special = {p["specialType"] for p in res.body["projects"]}
    assert {"SICK", "VAC", "MISC"} <= special


def test_pay_stubs_and_pay_report(employee):
    stubs = employee.get(path(employee, "/pay-stubs"))
    assert stubs.status == 200, stubs
    if stubs.body["payStubs"]:
        latest = stubs.body["payStubs"][0]
        detail = employee.get(path(employee, f"/pay-stubs/{latest['payDate']}"))
        assert detail.status == 200, detail
        assert detail.body["net"] == latest["net"]
        assert detail.body["gross"] >= detail.body["net"]
    year = int(stubs.body["payStubs"][0]["payDate"][:4]) if stubs.body["payStubs"] else datetime.date.today().year
    report = employee.get(path(employee, "/aggregate-pay"), params={"year": year, "granularity": "quarterly"})
    assert report.status == 200, report
    assert report.body["granularity"] == "quarterly"
    assert all(p["label"].startswith(f"{year}-Q") for p in report.body["periods"])


def test_sick_day_balance(employee):
    res = employee.get(path(employee, "/sick-days"))
    assert res.status == 200, res
    assert res.body["used"] == len(res.body["dates"])
    assert res.body["remaining"] == max(res.body["allowed"] - res.body["used"], 0)


def test_invalid_entry_is_rejected(employee):
    period = employee.get(path(employee, "/pay-period")).body
    res = employee.post(path(employee, "/timesheets"),
                        {"entries": [{"date": period["start"], "startTime": "10:00", "endTime": "09:00", "projectCode": 1}]})
    assert res.status == 400, res
    assert "endTime must be after startTime" in res.body["error"]


def test_log_time_then_delete_it(employee):
    period = employee.get(path(employee, "/pay-period"))
    assert period.status == 200, period
    if not period.body["editable"]:
        pytest.skip("The current pay period is locked")
    projects = employee.get(path(employee, "/projects")).body["projects"]
    code = next((p["projectCode"] for p in projects if p["specialType"] == "MISC"), projects[0]["projectCode"])
    day = period.body["start"]

    saved = None
    for start, end in SLOTS:
        entry = {"date": day, "startTime": start, "endTime": end, "projectCode": code}
        res = employee.post(path(employee, "/timesheets"), {"entries": [entry]})
        if res.status == 201:
            saved = res.body["entries"][0]
            break
        assert res.status == 409 and "overlaps" in res.body["error"], res
    assert saved, "Every test slot overlaps an existing entry"
    try:
        assert saved["submitted"] is False and saved["approved"] is False
        again = employee.post(path(employee, "/timesheets"), {"entries": [entry]})
        assert again.status == 409, again

        listed = employee.get(path(employee, "/timesheets"), params={"from": day, "to": day})
        assert saved["timesheetId"] in [e["timesheetId"] for e in listed.body["entries"]]
    finally:
        deleted = employee.delete(path(employee, f"/timesheets/{saved['timesheetId']}"))
        assert deleted.status == 204, deleted

    listed = employee.get(path(employee, "/timesheets"), params={"from": day, "to": day})
    assert saved["timesheetId"] not in [e["timesheetId"] for e in listed.body["entries"]]
