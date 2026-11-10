"""Authentication on the SQS API, per AUTH-CONTRACT.md.

Run from backend/sqs:

    cd backend/sqs && python3 -m pytest tests/

No OpenSearch is involved: the refusals all happen before a handler runs, and
the one test that needs a 200 installs the FakeClient from conftest.
"""

import pathlib

import pytest

import auth_test_helpers as helpers
from auth_test_helpers import (
    BODY_BAD_TOKEN,
    BODY_NO_CREDENTIALS,
    assert_refusal,
    bearer,
)

SERVICE_ROOT = pathlib.Path(__file__).resolve().parent.parent

# The orchestration layer polls this, so it takes no token. It is also the only
# exemption: every other route is a read of collected security data.
EXEMPT = "/health"


def service_routes():
    """Every non-exempt path the app serves, read from the app itself.

    Enumerated rather than hand-listed so a router added later is covered the
    day it lands - which is definition-of-done item 1, "every non-exempt route
    returns 401 without a token".
    """
    from app.main import app

    paths = set()
    for route in app.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", set()) or set()
        if path and path != EXEMPT and "GET" in methods:
            paths.add(path)
    return sorted(paths)


# --- the vendored module is still the shared one --------------------------

def test_platform_auth_copy_matches_canonical():
    helpers.assert_vendored_copy_is_canonical(SERVICE_ROOT)


# --- no credentials -------------------------------------------------------

@pytest.mark.parametrize("path", service_routes())
def test_no_header_is_401(anonymous_api, path):
    assert_refusal(anonymous_api.get(path), 401, BODY_NO_CREDENTIALS)


def test_there_are_routes_to_protect():
    """Guards the parametrisation above: an empty list would make every one of
    those tests vacuously pass."""
    assert len(service_routes()) >= 13


def test_health_needs_no_token(anonymous_api):
    response = anonymous_api.get(EXEMPT)
    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


# --- bad credentials ------------------------------------------------------

@pytest.mark.parametrize("name,header", helpers.rejected_tokens())
def test_bad_token_is_401(anonymous_api, name, header):
    response = anonymous_api.get("/alerts/stats", headers={"Authorization": header})
    assert_refusal(response, 401, BODY_BAD_TOKEN)


def test_the_refusal_is_not_fastapis_detail_shape(anonymous_api):
    """FastAPI's own HTTPException renders {"detail": ...}. The contract says
    {"error": ...}, and a client that reads .error would see undefined."""
    body = anonymous_api.get("/alerts/stats").json()
    assert "detail" not in body
    assert set(body) == {"error"}


# --- valid tokens ---------------------------------------------------------

def test_a_normal_user_reaches_the_handler(anonymous_api, client_factory):
    """Nothing here is destructive, so no route is admin-gated."""
    from app.routers import alerts
    from conftest import make_response

    client_factory(alerts, response=make_response(total=0), count=0)
    response = anonymous_api.get("/alerts/stats", headers=helpers.user_headers())
    assert response.status_code == 200


def test_an_admin_also_reaches_the_handler(anonymous_api, client_factory):
    from app.routers import alerts
    from conftest import make_response

    client_factory(alerts, response=make_response(total=0), count=0)
    response = anonymous_api.get("/alerts/stats", headers=helpers.admin_headers())
    assert response.status_code == 200


# --- the docs routes ------------------------------------------------------

@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_docs_are_not_served(anonymous_api, path):
    """FastAPI's docs routes are not covered by app-level dependencies - they
    answer 200 without a token - so an authenticated service that left them on
    would publish its full endpoint map. They are disabled instead."""
    assert anonymous_api.get(path).status_code == 404


# --- CORS -----------------------------------------------------------------

def test_preflight_needs_no_token(anonymous_api):
    response = anonymous_api.options(
        "/alerts/stats",
        headers={
            "Origin": "http://dashboard.test:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert response.status_code < 400
    assert response.headers.get("access-control-allow-origin") == "http://dashboard.test:3000"


def test_cors_does_not_allow_every_origin(anonymous_api):
    response = anonymous_api.get("/alerts/stats", headers={"Origin": "http://evil.test"})
    assert response.headers.get("access-control-allow-origin") not in ("*", "http://evil.test")


def test_the_401_still_carries_cors_headers(anonymous_api):
    """The guard is a dependency rather than an outer middleware precisely so
    that refusals pass back out through CORSMiddleware; without this the
    browser reports an opaque CORS error instead of a 401."""
    response = anonymous_api.get("/alerts/stats", headers={"Origin": "http://dashboard.test:3000"})
    assert response.status_code == 401
    assert response.headers.get("access-control-allow-origin") == "http://dashboard.test:3000"


# --- startup --------------------------------------------------------------

@pytest.mark.parametrize("secret,label", [(None, "unset"), ("", "empty"), ("   ", "whitespace")])
def test_refuses_to_start_without_a_usable_secret(secret, label):
    """uvicorn is pointed at app.main:app, so importing that module is what
    "starting" means."""
    code, stderr = helpers.startup_without_secret(SERVICE_ROOT, "app.main", secret_value=secret)
    assert code != 0, f"service started with a {label} JWT_SECRET"
    assert "JWT_SECRET" in stderr


def test_starts_with_a_secret():
    code, stderr = helpers.startup_without_secret(
        SERVICE_ROOT, "app.main", secret_value=helpers.SECRET)
    assert code == 0, stderr


# --- the rollout flag -----------------------------------------------------

def test_auth_enforced_false_allows_and_logs(anonymous_api, client_factory, monkeypatch, caplog):
    monkeypatch.setenv("AUTH_ENFORCED", "false")
    from app.routers import alerts
    from conftest import make_response

    client_factory(alerts, response=make_response(total=0), count=0)
    with caplog.at_level("WARNING"):
        response = anonymous_api.get("/alerts/stats")
    assert response.status_code == 200
    assert any("would have been refused" in record.message for record in caplog.records)
