"""Authentication on the SSL checker, per AUTH-CONTRACT.md.

Run from backend/sslchecker:

    cd backend/sslchecker && python3 -m pytest tests/

The scanners are stubbed by the fixtures in conftest.py, so nothing here needs
nmap, a network or a host to scan.
"""

import pathlib
import sys

import pytest

import auth_test_helpers as helpers
from auth_test_helpers import (
    BODY_BAD_TOKEN,
    BODY_NO_CREDENTIALS,
    BODY_NOT_ADMIN,
    assert_refusal,
    bearer,
)

SERVICE_ROOT = pathlib.Path(__file__).resolve().parent.parent

# Views that spend time, network or CPU, so the contract puts them behind
# role == "admin". check_ssl is reachable at two URLs on purpose.
ADMIN_ROUTES = [
    ("POST", "/api/scan"),
    ("POST", "/api/check"),
    ("POST", "/api/ask"),
    ("POST", "/api/ask/stream"),
]

NORMAL_ROUTES = [
    ("GET", "/"),
    ("GET", "/api/scans"),
    ("GET", "/api/latest"),
    ("POST", "/api/host"),
]

ALL_ROUTES = ADMIN_ROUTES + NORMAL_ROUTES


def call(client, method, path, **kwargs):
    return client.open(path, method=method, json=kwargs.pop("json", {}), **kwargs)


# --- the vendored module is still the shared one --------------------------

def test_platform_auth_copy_matches_canonical():
    helpers.assert_vendored_copy_is_canonical(SERVICE_ROOT)


# --- no credentials -------------------------------------------------------

@pytest.mark.parametrize("method,path", ALL_ROUTES)
def test_no_header_is_401(anonymous_client, method, path):
    assert_refusal(call(anonymous_client, method, path), 401, BODY_NO_CREDENTIALS)


def test_every_route_is_covered(app):
    """Every rule in the URL map is in one of the lists above.

    Without this, a route added later is unprotected and no test notices,
    because the lists above are hand-written.
    """
    declared = {path for _, path in ALL_ROUTES}
    actual = {
        rule.rule for rule in app.url_map.iter_rules()
        if rule.endpoint != "static"
    }
    assert actual == declared, f"url map and test lists disagree: {actual ^ declared}"


# --- bad credentials ------------------------------------------------------

@pytest.mark.parametrize("name,header", helpers.rejected_tokens())
def test_bad_token_is_401(anonymous_client, name, header):
    response = call(anonymous_client, "GET", "/api/scans", headers={"Authorization": header})
    assert_refusal(response, 401, BODY_BAD_TOKEN)


# --- role ----------------------------------------------------------------

@pytest.mark.parametrize("method,path", ADMIN_ROUTES)
def test_non_admin_is_403_on_admin_routes(anonymous_client, method, path):
    response = call(anonymous_client, method, path, headers=helpers.user_headers())
    assert_refusal(response, 403, BODY_NOT_ADMIN)


@pytest.mark.parametrize("method,path", NORMAL_ROUTES)
def test_non_admin_passes_auth_on_normal_routes(anonymous_client, method, path):
    """A normal user reaches the handler. 400/404 are fine - what matters is
    that the response is not a 401 or a 403."""
    response = call(anonymous_client, method, path, headers=helpers.user_headers())
    assert response.status_code not in (401, 403)


@pytest.mark.parametrize("role", ["Admin", "ADMIN", "administrator", "", "user", None])
def test_near_miss_roles_are_not_admin(anonymous_client, role):
    """The contract says treat any non-"admin" value as a normal user."""
    token = helpers.token(role=role) if role is not None else helpers.jwt.encode(
        {"sub": "x", "email": "e", "exp": helpers._exp(15)}, helpers.SECRET, algorithm="HS256"
    )
    response = call(anonymous_client, "POST", "/api/scan", headers=bearer(token))
    assert_refusal(response, 403, BODY_NOT_ADMIN)


# --- valid admin ----------------------------------------------------------

def test_admin_reaches_the_handler(client):
    """The default client carries an admin token (see conftest)."""
    assert client.get("/api/scans").status_code == 200
    assert client.get("/").status_code == 200


def test_admin_scan_succeeds(client, monkeypatch):
    """An admin token gets all the way through the scan route and stores a row.

    The scanners are stubbed locally rather than reusing test_scan_endpoint.py's
    fixture, which is defined in that module and not in conftest.
    """
    import socket

    from app import routes

    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    monkeypatch.setattr(routes, "get_header", lambda *a: {"success": True, "header_values": {}})
    monkeypatch.setattr(routes, "get_certificate", lambda *a: {"success": True})
    monkeypatch.setattr(routes, "get_protocols_nmap", lambda *a: {"success": True, "protocols": {}})
    monkeypatch.setattr(routes, "check_heartbleed", lambda *a: {"heartbleed": False})

    assert client.post("/api/scan", json={"hostname": "example.test", "port": 443}).status_code == 204
    assert len(client.get("/api/scans").get_json()) == 1


# --- CORS preflight -------------------------------------------------------

def test_preflight_needs_no_token(anonymous_client):
    """A browser preflight carries no Authorization header by definition.
    Refusing it turns every authenticated call into an opaque CORS failure."""
    response = anonymous_client.options(
        "/api/scans",
        headers={
            "Origin": "http://dashboard.test:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert response.status_code < 400
    assert response.headers.get("Access-Control-Allow-Origin") == "http://dashboard.test:3000"


def test_the_401_still_carries_cors_headers(anonymous_client):
    """frontend/lib/auth.js refreshes its token when a call answers 401, so the
    browser has to be able to READ the 401. Without CORS headers on the refusal
    it sees an opaque network error instead and never refreshes."""
    response = anonymous_client.get("/api/scans", headers={"Origin": "http://dashboard.test:3000"})
    assert response.status_code == 401
    assert response.headers.get("Access-Control-Allow-Origin") == "http://dashboard.test:3000"


def test_the_static_route_needs_a_token(anonymous_client):
    """Flask registers a `static` endpoint on every app. It is skipped by the
    route-coverage test above, so it gets its own: it must not be a hole."""
    response = anonymous_client.get("/static/anything.txt")
    assert response.status_code == 401


def test_cors_does_not_allow_every_origin(client):
    response = client.get("/api/scans", headers={"Origin": "http://evil.test"})
    assert response.headers.get("Access-Control-Allow-Origin") != "*"
    assert response.headers.get("Access-Control-Allow-Origin") != "http://evil.test"


# --- startup --------------------------------------------------------------

@pytest.mark.parametrize("secret,label", [(None, "unset"), ("", "empty"), ("   ", "whitespace")])
def test_refuses_to_start_without_a_usable_secret(tmp_path, secret, label):
    """gunicorn is pointed at server:app, so importing that module is what
    "starting" means. An empty or whitespace secret is rejected too: an empty
    HMAC key signs and verifies perfectly, so it is a key an attacker has."""
    code, stderr = helpers.startup_without_secret(
        SERVICE_ROOT, "server", secret_value=secret,
        extra_env={"SSLCHECKER_DB": str(tmp_path / "scans.db")},
    )
    assert code != 0, f"service started with a {label} JWT_SECRET"
    assert "JWT_SECRET" in stderr


def test_starts_with_a_secret(tmp_path):
    code, stderr = helpers.startup_without_secret(
        SERVICE_ROOT, "server", secret_value=helpers.SECRET,
        extra_env={"SSLCHECKER_DB": str(tmp_path / "scans.db")},
    )
    assert code == 0, stderr


# --- the rollout flag -----------------------------------------------------

def test_auth_enforced_false_allows_and_logs(db_path, monkeypatch, caplog):
    monkeypatch.setenv("SSLCHECKER_DB", str(db_path))
    monkeypatch.setenv("JWT_SECRET", helpers.SECRET)
    monkeypatch.setenv("AUTH_ENFORCED", "false")
    import importlib

    import app as app_package
    importlib.reload(app_package)
    unenforced = app_package.create_app()
    unenforced.config.update(TESTING=True)

    with caplog.at_level("WARNING"):
        response = unenforced.test_client().get("/api/scans")
    assert response.status_code == 200
    assert any("would have been refused" in record.message for record in caplog.records)
