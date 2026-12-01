import os

import boto3

from payroll_common.audit import audit, changed
from payroll_common.auth import with_auth
from payroll_common.db import get_conn, one, query, transaction
from payroll_common.http_utils import HttpError, created, no_content, parse_body, qs, router
from payroll_common.validate import (address, address_json, bad, one_of, opt_int, opt_str, order_by, paging, path_id, phone_e164,
                                     require_bool_true, require_date, require_email, require_int, require_str)

IT = ["IT"]
ELEVATED = ["MANAGER", "PAYROLL_ADMIN", "IT"]
_cognito = None


def cognito():
    global _cognito
    if _cognito is None:
        _cognito = boto3.client("cognito-idp")
    return _cognito


def pool():
    p = os.environ.get("USER_POOL_ID")
    if not p:
        raise RuntimeError("USER_POOL_ID is not set")
    return p


USER_SELECT = """SELECT e.employee_id, e.first_name, e.last_name, e.email, e.phone, e.street, e.city, e.province, e.postal_code, e.country,
                        e.status, e.hire_date, COALESCE(r.name, 'EMPLOYEE') AS role, p.position_id, p.title AS position,
                        e.team_id, t.name AS team, t.manager_id, m.first_name || ' ' || m.last_name AS manager_name
                   FROM employee e
                   JOIN position p ON p.position_id = e.position_id
                   LEFT JOIN role r ON r.role_id = e.role_id
                   LEFT JOIN team t ON t.team_id = e.team_id
                   LEFT JOIN employee m ON m.employee_id = t.manager_id"""


def user_json(r):
    return {"employeeId": r["employee_id"], "firstName": r["first_name"], "lastName": r["last_name"], "email": r["email"],
            "phone": r["phone"], "address": address_json(r), "status": r["status"], "hireDate": r["hire_date"], "role": r["role"],
            "positionId": r["position_id"], "position": r["position"], "teamId": r["team_id"], "team": r["team"],
            "managerId": r["manager_id"], "managerName": r["manager_name"]}


def role_id_for(conn, name):
    if name is None or name == "EMPLOYEE":
        return None
    one_of(name, "role", ELEVATED)
    return one(conn, "SELECT role_id FROM role WHERE name = %s", (name,))["role_id"]


def check_position(conn, position_id):
    if not one(conn, "SELECT 1 AS x FROM position WHERE position_id = %s AND NOT is_deleted", (position_id,)):
        raise HttpError(400, f"positionId {position_id} does not exist")


def check_team(conn, team_id):
    if not one(conn, "SELECT 1 AS x FROM team WHERE team_id = %s AND NOT is_deleted", (team_id,)):
        raise HttpError(400, f"teamId {team_id} does not exist")


def get_user(conn, emp_id):
    r = one(conn, f"{USER_SELECT} WHERE e.employee_id = %s", (emp_id,))
    if not r:
        raise HttpError(404, "User not found")
    return user_json(r)


def create_account(event, ctx):
    b = parse_body(event)
    email = require_email(b.get("email"))
    rec = {"first_name": require_str(b.get("firstName"), "firstName", 100), "last_name": require_str(b.get("lastName"), "lastName", 100),
           "email": email, "phone": phone_e164(b["phone"]) if b.get("phone") else None,
           "position_id": require_int(b.get("positionId"), "positionId"), "team_id": opt_int(b.get("teamId"), "teamId"),
           "hire_date": require_date(b.get("hireDate"), "hireDate")}
    addr = address(b["address"]) if b.get("address") else {"street": None, "city": None, "province": None, "postal_code": None, "country": None}
    role = b.get("role")
    if role is not None:
        one_of(role, "role", ["EMPLOYEE"] + ELEVATED)
    if one(get_conn(), "SELECT 1 AS x FROM employee WHERE email = %s", (email,)):
        raise HttpError(409, "An account with that email already exists")
    try:
        out = cognito().admin_create_user(
            UserPoolId=pool(), Username=email, DesiredDeliveryMediums=["EMAIL"],
            UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"},
                            {"Name": "given_name", "Value": rec["first_name"]}, {"Name": "family_name", "Value": rec["last_name"]}])
        sub = next(a["Value"] for a in out["User"]["Attributes"] if a["Name"] == "sub")
    except cognito().exceptions.UsernameExistsException:
        raise HttpError(409, "That email already exists in the user pool")
    try:
        with transaction() as conn:
            check_position(conn, rec["position_id"])
            if rec["team_id"] is not None:
                check_team(conn, rec["team_id"])
            rid = role_id_for(conn, role)
            row = one(conn, """INSERT INTO employee (cognito_sub, first_name, last_name, email, phone, street, city, province, postal_code,
                                                     country, role_id, position_id, team_id, hire_date)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING employee_id""",
                      (sub, rec["first_name"], rec["last_name"], email, rec["phone"], addr["street"], addr["city"], addr["province"],
                       addr["postal_code"], addr["country"], rid, rec["position_id"], rec["team_id"], rec["hire_date"]))
            audit(conn, ctx, "employee", row["employee_id"], "INSERT", None, {**rec, **addr, "role_id": rid})
            out_user = get_user(conn, row["employee_id"])
    except BaseException:

        try:
            cognito().admin_delete_user(UserPoolId=pool(), Username=sub)
        except Exception as e:
            print("Cognito cleanup failed", e)
        raise
    return created(out_user)


def list_users(event, ctx):
    q = qs(event)
    where, p = [], []
    if q.get("status"):
        p.append(one_of(q["status"], "status", ["ACTIVE", "DEACTIVATED"]))
        where.append("u.status = %s")
    if q.get("role"):
        p.append(one_of(q["role"], "role", ["EMPLOYEE"] + ELEVATED))
        where.append("u.role = %s")
    if q.get("teamId"):
        p.append(require_int(q["teamId"], "teamId"))
        where.append("u.team_id = %s")
    if q.get("search"):
        p += [f"%{q['search']}%", f"%{q['search']}%"]
        where.append("(u.first_name || ' ' || u.last_name ILIKE %s OR u.email ILIKE %s)")
    limit, offset = paging(q)
    order = order_by(q, {"id": "u.employee_id", "name": "u.last_name, u.first_name", "email": "u.email"}, "id")
    rows = query(get_conn(), f"""SELECT u.*, COUNT(*) OVER()::int AS total_count FROM ({USER_SELECT}) u
                                  {'WHERE ' + ' AND '.join(where) if where else ''} {order} LIMIT %s OFFSET %s""", p + [limit, offset])
    return {"total": rows[0]["total_count"] if rows else 0, "limit": limit, "offset": offset, "users": [user_json(r) for r in rows]}


def get_one(event, ctx):
    return get_user(get_conn(), path_id(event))


def reset_password(event, ctx):
    emp_id = path_id(event)
    conn = get_conn()
    u = get_user(conn, emp_id)
    if u["status"] != "ACTIVE":
        raise HttpError(409, "Cannot reset the password of a deactivated account")
    sub = one(conn, "SELECT cognito_sub FROM employee WHERE employee_id = %s", (emp_id,))["cognito_sub"]
    cognito().admin_reset_user_password(UserPoolId=pool(), Username=sub)
    with transaction() as c:
        audit(c, ctx, "employee", emp_id, "UPDATE", None, {"password": "reset initiated"})
    return {"message": "Password reset initiated"}


def update_user(event, ctx):
    emp_id, b, ch = path_id(event), parse_body(event), {}
    if "firstName" in b:
        ch["first_name"] = require_str(b["firstName"], "firstName", 100)
    if "lastName" in b:
        ch["last_name"] = require_str(b["lastName"], "lastName", 100)
    if "email" in b:
        ch["email"] = require_email(b["email"])
    if "phone" in b:
        ch["phone"] = phone_e164(b["phone"]) if b["phone"] else None
    if "address" in b:
        ch.update(address(b["address"]))
    if "positionId" in b:
        ch["position_id"] = require_int(b["positionId"], "positionId")
    if "teamId" in b:
        ch["team_id"] = opt_int(b["teamId"], "teamId")
    if not ch:
        bad("No updatable fields supplied")
    with transaction() as conn:
        old = one(conn, "SELECT * FROM employee WHERE employee_id = %s FOR UPDATE", (emp_id,))
        if not old:
            raise HttpError(404, "User not found")
        if "position_id" in ch and ch["position_id"] != old["position_id"]:
            check_position(conn, ch["position_id"])
        if ch.get("team_id") is not None and ch["team_id"] != old["team_id"]:
            check_team(conn, ch["team_id"])
        if "email" in ch and ch["email"] != old["email"] and one(conn, "SELECT 1 AS x FROM employee WHERE email = %s", (ch["email"],)):
            raise HttpError(409, "Email already in use")
        cols = list(ch)
        query(conn, f"UPDATE employee SET {', '.join(c + ' = %s' for c in cols)}, updated_at = now() WHERE employee_id = %s",
              [ch[c] for c in cols] + [emp_id])
        if "email" in ch and ch["email"] != old["email"]:
            cognito().admin_update_user_attributes(UserPoolId=pool(), Username=old["cognito_sub"],
                                                   UserAttributes=[{"Name": "email", "Value": ch["email"]}, {"Name": "email_verified", "Value": "true"}])
        before, after = changed(old, ch)
        if after:
            audit(conn, ctx, "employee", emp_id, "UPDATE", before, after)
        return get_user(conn, emp_id)


def set_status(event, ctx):
    emp_id = path_id(event)
    status = one_of(parse_body(event).get("status"), "status", ["ACTIVE", "DEACTIVATED"])
    if emp_id == ctx["employee_id"] and status == "DEACTIVATED":
        bad("You cannot deactivate your own account")
    with transaction() as conn:
        old = one(conn, "SELECT status, cognito_sub FROM employee WHERE employee_id = %s FOR UPDATE", (emp_id,))
        if not old:
            raise HttpError(404, "User not found")
        if old["status"] != status and status == "DEACTIVATED":
            teams = query(conn, """SELECT t.name FROM team t WHERE t.manager_id = %s AND NOT t.is_deleted
                                      AND EXISTS (SELECT 1 FROM employee e WHERE e.team_id = t.team_id AND e.status = 'ACTIVE')
                                    ORDER BY t.name""", (emp_id,))
            if teams:
                raise HttpError(409, "This manager still has team members; give the team another manager first (PATCH /it/teams/{id})",
                                {"teams": [t["name"] for t in teams]})
        if old["status"] != status:
            query(conn, "UPDATE employee SET status = %s, updated_at = now() WHERE employee_id = %s", (status, emp_id))
            if status == "DEACTIVATED":
                cognito().admin_disable_user(UserPoolId=pool(), Username=old["cognito_sub"])
                cognito().admin_user_global_sign_out(UserPoolId=pool(), Username=old["cognito_sub"])
            else:
                cognito().admin_enable_user(UserPoolId=pool(), Username=old["cognito_sub"])
            audit(conn, ctx, "employee", emp_id, "UPDATE", {"status": old["status"]}, {"status": status})
        return get_user(conn, emp_id)


def set_role(event, ctx):
    emp_id, b = path_id(event), parse_body(event)
    if "role" not in b:
        bad('role is required (use null or "EMPLOYEE" for no elevated role)')
    if b["role"] is not None:
        one_of(b["role"], "role", ["EMPLOYEE"] + ELEVATED)
    if emp_id == ctx["employee_id"]:
        bad("You cannot change your own role")
    with transaction() as conn:
        old = one(conn, "SELECT role_id FROM employee WHERE employee_id = %s FOR UPDATE", (emp_id,))
        if not old:
            raise HttpError(404, "User not found")
        rid = role_id_for(conn, b["role"])
        if b["role"] != "MANAGER" and one(conn, "SELECT 1 AS x FROM team WHERE manager_id = %s AND NOT is_deleted", (emp_id,)):
            raise HttpError(409, "This person still manages a team; give the team another manager first")
        query(conn, "UPDATE employee SET role_id = %s, updated_at = now() WHERE employee_id = %s", (rid, emp_id))
        audit(conn, ctx, "employee", emp_id, "UPDATE", {"role_id": old["role_id"]}, {"role_id": rid})
        return get_user(conn, emp_id)


TEAM_SELECT = """SELECT t.team_id, t.name, t.manager_id, m.first_name || ' ' || m.last_name AS manager_name,
                        (SELECT COUNT(*) FROM employee e WHERE e.team_id = t.team_id)::int AS member_count
                   FROM team t JOIN employee m ON m.employee_id = t.manager_id"""


def team_json(r):
    return {"teamId": r["team_id"], "name": r["name"], "managerId": r["manager_id"], "managerName": r["manager_name"],
            "memberCount": r["member_count"]}


def check_manager(conn, manager_id):
    m = one(conn, "SELECT r.name AS role FROM employee e LEFT JOIN role r ON r.role_id = e.role_id WHERE e.employee_id = %s", (manager_id,))
    if not m:
        raise HttpError(400, f"managerId {manager_id} does not exist")
    if m["role"] != "MANAGER":
        raise HttpError(400, "managerId must belong to a user with the Manager role")


def list_teams(event, ctx):
    rows = query(get_conn(), f"{TEAM_SELECT} WHERE NOT t.is_deleted ORDER BY t.name")
    return {"teams": [team_json(r) for r in rows]}


def create_team(event, ctx):
    b = parse_body(event)
    name, mgr = require_str(b.get("name"), "name", 100), require_int(b.get("managerId"), "managerId")
    with transaction() as conn:
        check_manager(conn, mgr)
        if one(conn, "SELECT 1 AS x FROM team WHERE lower(name) = lower(%s) AND NOT is_deleted", (name,)):
            raise HttpError(409, "A team with that name already exists")
        row = one(conn, "INSERT INTO team (name, manager_id) VALUES (%s, %s) RETURNING team_id", (name, mgr))
        audit(conn, ctx, "team", row["team_id"], "INSERT", None, {"name": name, "manager_id": mgr})
        return created(team_json(one(conn, f"{TEAM_SELECT} WHERE t.team_id = %s", (row["team_id"],))))


def update_team(event, ctx):
    tid, b, ch = path_id(event), parse_body(event), {}
    if "name" in b:
        ch["name"] = require_str(b["name"], "name", 100)
    if "managerId" in b:
        ch["manager_id"] = require_int(b["managerId"], "managerId")
    deleting = "isDeleted" in b and require_bool_true(b["isDeleted"], "isDeleted")
    if not ch and not deleting:
        bad("No updatable fields supplied")
    with transaction() as conn:
        old = one(conn, "SELECT * FROM team WHERE team_id = %s AND NOT is_deleted FOR UPDATE", (tid,))
        if not old:
            raise HttpError(404, "Team not found")
        if deleting and one(conn, "SELECT 1 AS x FROM employee WHERE team_id = %s", (tid,)):
            raise HttpError(409, "This team still has members; move them to another team first")
        if "manager_id" in ch:
            check_manager(conn, ch["manager_id"])
        if "name" in ch and one(conn, "SELECT 1 AS x FROM team WHERE lower(name) = lower(%s) AND NOT is_deleted AND team_id <> %s", (ch["name"], tid)):
            raise HttpError(409, "A team with that name already exists")
        if ch:
            cols = list(ch)
            query(conn, f"UPDATE team SET {', '.join(c + ' = %s' for c in cols)} WHERE team_id = %s", [ch[c] for c in cols] + [tid])
            before, after = changed(old, ch)
            if after:
                audit(conn, ctx, "team", tid, "UPDATE", before, after)
        if deleting:
            query(conn, "UPDATE team SET is_deleted = true WHERE team_id = %s", (tid,))
            audit(conn, ctx, "team", tid, "DELETE", {"is_deleted": False}, {"is_deleted": True})
            return no_content()
        return team_json(one(conn, f"{TEAM_SELECT} WHERE t.team_id = %s", (tid,)))


def list_positions(event, ctx):
    rows = query(get_conn(), "SELECT position_id, title, pay_grade FROM position WHERE NOT is_deleted ORDER BY title")
    return {"positions": [{"positionId": r["position_id"], "title": r["title"], "payGrade": r["pay_grade"]} for r in rows]}


AUDITOR_SELECT = "SELECT auditor_id, first_name, last_name, email, status FROM auditor"


def auditor_json(r):
    return {"auditorId": r["auditor_id"], "firstName": r["first_name"], "lastName": r["last_name"], "email": r["email"],
            "status": r["status"], "role": "AUDITOR"}


def get_auditor(conn, auditor_id):
    r = one(conn, f"{AUDITOR_SELECT} WHERE auditor_id = %s", (auditor_id,))
    if not r:
        raise HttpError(404, "Auditor not found")
    return auditor_json(r)


def create_auditor(event, ctx):
    b = parse_body(event)
    first, last = require_str(b.get("firstName"), "firstName", 100), require_str(b.get("lastName"), "lastName", 100)
    email = require_email(b.get("email"))
    conn = get_conn()
    if one(conn, "SELECT 1 AS x FROM employee WHERE email = %s", (email,)) or one(conn, "SELECT 1 AS x FROM auditor WHERE email = %s", (email,)):
        raise HttpError(409, "An account with that email already exists")
    try:
        out = cognito().admin_create_user(
            UserPoolId=pool(), Username=email, DesiredDeliveryMediums=["EMAIL"],
            UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"},
                            {"Name": "given_name", "Value": first}, {"Name": "family_name", "Value": last}])
        sub = next(a["Value"] for a in out["User"]["Attributes"] if a["Name"] == "sub")
    except cognito().exceptions.UsernameExistsException:
        raise HttpError(409, "That email already exists in the user pool")
    try:
        with transaction() as conn:
            row = one(conn, """INSERT INTO auditor (cognito_sub, first_name, last_name, email, created_by)
                               VALUES (%s, %s, %s, %s, %s) RETURNING auditor_id""", (sub, first, last, email, ctx["employee_id"]))
            audit(conn, ctx, "auditor", row["auditor_id"], "INSERT", None, {"first_name": first, "last_name": last, "email": email})
            out_auditor = get_auditor(conn, row["auditor_id"])
    except BaseException:
        try:
            cognito().admin_delete_user(UserPoolId=pool(), Username=sub)
        except Exception as e:
            print("Cognito cleanup failed", e)
        raise
    return created(out_auditor)


def list_auditors(event, ctx):
    q = qs(event)
    where, p = [], []
    if q.get("status"):
        p.append(one_of(q["status"], "status", ["ACTIVE", "DEACTIVATED"]))
        where.append("status = %s")
    if q.get("search"):
        p += [f"%{q['search']}%", f"%{q['search']}%"]
        where.append("(first_name || ' ' || last_name ILIKE %s OR email ILIKE %s)")
    limit, offset = paging(q)
    order = order_by(q, {"id": "auditor_id", "name": "last_name, first_name", "email": "email"}, "id")
    rows = query(get_conn(), f"""SELECT a.*, COUNT(*) OVER()::int AS total_count FROM ({AUDITOR_SELECT}) a
                                  {'WHERE ' + ' AND '.join(where) if where else ''} {order} LIMIT %s OFFSET %s""", p + [limit, offset])
    return {"total": rows[0]["total_count"] if rows else 0, "limit": limit, "offset": offset, "auditors": [auditor_json(r) for r in rows]}


def get_one_auditor(event, ctx):
    return get_auditor(get_conn(), path_id(event))


def set_auditor_status(event, ctx):
    auditor_id = path_id(event)
    status = one_of(parse_body(event).get("status"), "status", ["ACTIVE", "DEACTIVATED"])
    with transaction() as conn:
        old = one(conn, "SELECT status, cognito_sub FROM auditor WHERE auditor_id = %s FOR UPDATE", (auditor_id,))
        if not old:
            raise HttpError(404, "Auditor not found")
        if old["status"] != status:
            query(conn, "UPDATE auditor SET status = %s, updated_at = now() WHERE auditor_id = %s", (status, auditor_id))
            if status == "DEACTIVATED":
                cognito().admin_disable_user(UserPoolId=pool(), Username=old["cognito_sub"])
                cognito().admin_user_global_sign_out(UserPoolId=pool(), Username=old["cognito_sub"])
            else:
                cognito().admin_enable_user(UserPoolId=pool(), Username=old["cognito_sub"])
            audit(conn, ctx, "auditor", auditor_id, "UPDATE", {"status": old["status"]}, {"status": status})
        return get_auditor(conn, auditor_id)


def reset_auditor_password(event, ctx):
    auditor_id = path_id(event)
    conn = get_conn()
    a = get_auditor(conn, auditor_id)
    if a["status"] != "ACTIVE":
        raise HttpError(409, "Cannot reset the password of a deactivated account")
    sub = one(conn, "SELECT cognito_sub FROM auditor WHERE auditor_id = %s", (auditor_id,))["cognito_sub"]
    cognito().admin_reset_user_password(UserPoolId=pool(), Username=sub)
    with transaction() as c:
        audit(c, ctx, "auditor", auditor_id, "UPDATE", None, {"password": "reset initiated"})
    return {"message": "Password reset initiated"}


lambda_handler = router({
    "POST /it/create-account": with_auth(IT, create_account),
    "GET /it/users": with_auth(IT, list_users),
    "GET /it/users/{id}": with_auth(IT, get_one),
    "POST /it/users/{id}/reset-password": with_auth(IT, reset_password),
    "PATCH /it/users/{id}": with_auth(IT, update_user),
    "PATCH /it/users/{id}/status": with_auth(IT, set_status),
    "PATCH /it/users/{id}/role": with_auth(IT, set_role),
    "GET /it/teams": with_auth(IT, list_teams),
    "POST /it/teams": with_auth(IT, create_team),
    "PATCH /it/teams/{id}": with_auth(IT, update_team),
    "GET /it/positions": with_auth(IT, list_positions),
    "POST /it/auditors": with_auth(IT, create_auditor),
    "GET /it/auditors": with_auth(IT, list_auditors),
    "GET /it/auditors/{id}": with_auth(IT, get_one_auditor),
    "PATCH /it/auditors/{id}/status": with_auth(IT, set_auditor_status),
    "POST /it/auditors/{id}/reset-password": with_auth(IT, reset_auditor_password),
})
