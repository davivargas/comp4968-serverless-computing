"""End-to-end tests: real Cognito sign-in, then real calls to the deployed API.

They are skipped unless a deployment is configured. See tests/README.md, "End-to-end tests".

Settings (environment variables):
  E2E_API_URL        API base URL ending in /prod. Defaults to VITE_API_BASE_URL in frontend/.env.local.
  E2E_USER_POOL_ID   Cognito user pool. Defaults to VITE_COGNITO_USER_POOL_ID in frontend/.env.local.
  E2E_CLIENT_ID      Cognito app client. Defaults to VITE_COGNITO_CLIENT_ID in frontend/.env.local.
  E2E_PASSWORD       Password of the demo accounts. Signing in uses ADMIN_USER_PASSWORD_AUTH, so it also
                     needs AWS credentials allowed to call cognito-idp:AdminInitiateAuth.
  E2E_TOKEN_<ROLE>   An ID token to use instead of signing in (EMPLOYEE, MANAGER, PAYROLL_ADMIN, IT, AUDITOR).
  E2E_<ROLE>_EMAIL   The account to sign in as. Defaults to the demo data accounts below.
"""
import json
import os
import pathlib
import urllib.error
import urllib.parse
import urllib.request

import pytest

DEMO_ACCOUNTS = {
    "EMPLOYEE": "sam.silva@test.com",
    "MANAGER": "oliver.fraser@test.com",
    "PAYROLL_ADMIN": "grace.wong@test.com",
    "IT": "ben.ng@test.com",
    "AUDITOR": "auditor@test.com",
}

ENV_LOCAL = pathlib.Path(__file__).resolve().parents[3] / "frontend" / ".env.local"


def _env_local():
    if not ENV_LOCAL.exists():
        return {}
    out = {}
    for line in ENV_LOCAL.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip().strip('"').strip("'")
    return out


def _setting(name, vite_name=None):
    return os.environ.get(name) or (_env_local().get(vite_name) if vite_name else None)


API_URL = (_setting("E2E_API_URL", "VITE_API_BASE_URL") or "").rstrip("/")
USER_POOL_ID = _setting("E2E_USER_POOL_ID", "VITE_COGNITO_USER_POOL_ID")
CLIENT_ID = _setting("E2E_CLIENT_ID", "VITE_COGNITO_CLIENT_ID")
PASSWORD = os.environ.get("E2E_PASSWORD")


def _has_credentials():
    return bool(PASSWORD) or any(os.environ.get(f"E2E_TOKEN_{r}") for r in DEMO_ACCOUNTS)


def pytest_collection_modifyitems(config, items):
    reason = None
    if not API_URL:
        reason = "No deployment configured: set E2E_API_URL (or VITE_API_BASE_URL in frontend/.env.local)"
    elif not _has_credentials():
        reason = "No credentials: set E2E_PASSWORD or E2E_TOKEN_<ROLE> to run the end-to-end tests"
    here = pathlib.Path(__file__).parent
    for item in items:
        if here in pathlib.Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.e2e)
            if reason:
                item.add_marker(pytest.mark.skip(reason=reason))


class Response:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    def __repr__(self):
        return f"<{self.status} {json.dumps(self.body)[:300]}>"


class Api:
    """A signed-in caller. Each request sends the ID token and X-Active-Role, like the web app."""

    def __init__(self, token, role, me=None):
        self.token = token
        self.role = role
        self.me = me or {}

    def call(self, method, path, body=None, params=None, role=None, auth=True):
        url = API_URL + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        headers = {"Content-Type": "application/json", "X-Active-Role": role or self.role}
        if auth and self.token:
            headers["Authorization"] = self.token
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                raw = res.read()
                status = res.status
        except urllib.error.HTTPError as err:
            raw = err.read()
            status = err.code
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = raw.decode(errors="replace")
        return Response(status, parsed)

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.call("POST", path, body=body, **kw)

    def patch(self, path, body=None, **kw):
        return self.call("PATCH", path, body=body, **kw)

    def delete(self, path, **kw):
        return self.call("DELETE", path, **kw)


def _sign_in(role):
    token = os.environ.get(f"E2E_TOKEN_{role}")
    if token:
        return token
    if not PASSWORD:
        pytest.skip(f"No E2E_TOKEN_{role} and no E2E_PASSWORD")
    if not (USER_POOL_ID and CLIENT_ID):
        pytest.skip("Signing in needs E2E_USER_POOL_ID and E2E_CLIENT_ID")
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError
    email = os.environ.get(f"E2E_{role}_EMAIL") or DEMO_ACCOUNTS[role]
    try:
        out = boto3.client("cognito-idp", region_name=USER_POOL_ID.split("_")[0]).admin_initiate_auth(
            UserPoolId=USER_POOL_ID, ClientId=CLIENT_ID, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": PASSWORD})
    except (BotoCoreError, ClientError) as err:
        pytest.fail(f"Could not sign in as {email} ({role}): {err}")
    if "AuthenticationResult" not in out:
        pytest.fail(f"{email} needs a {out.get('ChallengeName')} challenge first; sign in once in the web app")
    return out["AuthenticationResult"]["IdToken"]


_callers = {}


def _caller(role):
    if role not in _callers:
        api = Api(_sign_in(role), role)
        res = api.get("/me")
        assert res.status == 200, f"GET /me as {role} failed: {res}"
        api.me = res.body
        _callers[role] = api
    return _callers[role]


@pytest.fixture
def anonymous():
    return Api(None, "EMPLOYEE")


@pytest.fixture
def employee():
    return _caller("EMPLOYEE")


@pytest.fixture
def manager():
    return _caller("MANAGER")


@pytest.fixture
def payroll_admin():
    return _caller("PAYROLL_ADMIN")


@pytest.fixture
def it_admin():
    return _caller("IT")


@pytest.fixture
def auditor():
    return _caller("AUDITOR")
