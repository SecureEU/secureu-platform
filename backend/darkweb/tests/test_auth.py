"""Authentication on the dark web search API, per AUTH-CONTRACT.md.

Run from backend/darkweb:

    cd backend/darkweb && python3 -m pytest tests/

No Tor and no network. TestClient is built WITHOUT the `with` form on purpose:
entering the context manager runs main.py's lifespan, which spawns the
tor-bootstrap thread. Every test here either stops before the handler or has
search_keyword stubbed.

On the role: /search is admin-only. It is the product's whole function, so
normal-user was arguable, but it drives Tor for minutes, forks a multiprocessing
pool and fetches from remote engines - the contract's "starts a scan ... or
triggers an outbound fetch" clause, and the same property that makes
sslchecker's POST /api/scan admin. One clause must not be read two ways by two
services. Flipping it to normal-user is deleting one argument in main.py.
"""

import pathlib

import pytest
from fastapi.testclient import TestClient

import auth_test_helpers as helpers
import main
from auth_test_helpers import (
    BODY_BAD_TOKEN,
    BODY_NO_CREDENTIALS,
    BODY_NOT_ADMIN,
    assert_refusal,
    bearer,
)

SERVICE_ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def api():
    """No lifespan: `with TestClient(...)` would start Tor."""
    return TestClient(main.app)


@pytest.fixture
def stub_search(monkeypatch):
    """Stop the handler reaching Tor, and record that it ran."""
    calls = []

    def fake_search_keyword(**kwargs):
        calls.append(kwargs)
        return [{"engine": "clone_systems_engine", "results": []}]

    monkeypatch.setattr(main, "search_keyword", fake_search_keyword)
    return calls


# --- the vendored module is still the shared one --------------------------

def test_platform_auth_copy_matches_canonical():
    helpers.assert_vendored_copy_is_canonical(SERVICE_ROOT)


# --- no credentials -------------------------------------------------------

def test_no_header_is_401(api, stub_search):
    assert_refusal(api.get("/search?keyword=leak"), 401, BODY_NO_CREDENTIALS)
    assert stub_search == [], "the handler ran for an unauthenticated request"


def test_every_route_is_protected(api, stub_search):
    """This service has exactly one route and no health endpoint, so nothing is
    exempt. Enumerated from the app so a route added later is covered."""
    paths = {
        route.path for route in main.app.routes
        if getattr(route, "methods", None) and "GET" in route.methods
    }
    assert paths == {"/search"}, f"unexpected routes: {paths}"
    for path in paths:
        assert api.get(path).status_code == 401


# --- bad credentials ------------------------------------------------------

@pytest.mark.parametrize("name,header", helpers.rejected_tokens())
def test_bad_token_is_401(api, stub_search, name, header):
    response = api.get("/search?keyword=leak", headers={"Authorization": header})
    assert_refusal(response, 401, BODY_BAD_TOKEN)
    assert stub_search == [], "the handler ran for a rejected token"


def test_the_refusal_is_not_fastapis_detail_shape(api):
    body = api.get("/search?keyword=leak").json()
    assert "detail" not in body
    assert set(body) == {"error"}


# --- role ----------------------------------------------------------------

def test_non_admin_is_403(api, stub_search):
    response = api.get("/search?keyword=leak", headers=helpers.user_headers())
    assert_refusal(response, 403, BODY_NOT_ADMIN)
    assert stub_search == [], "a non-admin reached the search handler"


@pytest.mark.parametrize("role", ["Admin", "ADMIN", "administrator", "", "user"])
def test_near_miss_roles_are_not_admin(api, stub_search, role):
    response = api.get("/search?keyword=leak", headers=bearer(helpers.token(role=role)))
    assert_refusal(response, 403, BODY_NOT_ADMIN)


def test_admin_reaches_the_search(api, stub_search):
    response = api.get("/search?keyword=leak", headers=helpers.admin_headers())
    assert response.status_code == 200
    assert len(stub_search) == 1
    assert stub_search[0]["keyword"] == "leak"


def test_admin_still_gets_the_query_bounds(api, stub_search):
    """Auth runs before validation, but it must not replace it: the Query(ge=,
    le=) bounds still apply to an authenticated caller."""
    response = api.get("/search?keyword=leak&mp_units=99", headers=helpers.admin_headers())
    assert response.status_code == 422
    assert stub_search == []


# --- the docs routes ------------------------------------------------------

@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_docs_are_not_served(api, path):
    assert api.get(path).status_code == 404


# --- CORS -----------------------------------------------------------------

def test_preflight_needs_no_token(api):
    response = api.options(
        "/search",
        headers={
            "Origin": "http://dashboard.test:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert response.status_code < 400
    assert response.headers.get("access-control-allow-origin") == "http://dashboard.test:3000"


def test_cors_no_longer_allows_every_origin(api):
    """This used to be allow_origins=["*"] with allow_credentials=True, which is
    exploitable from any page the operator visits."""
    response = api.get("/search?keyword=leak", headers={"Origin": "http://evil.test"})
    assert response.headers.get("access-control-allow-origin") not in ("*", "http://evil.test")


def test_credentials_are_not_paired_with_a_wildcard(api):
    response = api.get("/search?keyword=leak", headers={"Origin": "http://dashboard.test:3000"})
    allowed = response.headers.get("access-control-allow-origin")
    assert allowed == "http://dashboard.test:3000"
    assert not (allowed == "*" and response.headers.get("access-control-allow-credentials"))


# --- startup --------------------------------------------------------------

@pytest.mark.parametrize("secret,label", [(None, "unset"), ("", "empty"), ("   ", "whitespace")])
def test_refuses_to_start_without_a_usable_secret(secret, label):
    """uvicorn is pointed at main:app, so importing that module is what
    "starting" means."""
    code, stderr = helpers.startup_without_secret(SERVICE_ROOT, "main", secret_value=secret)
    assert code != 0, f"service started with a {label} JWT_SECRET"
    assert "JWT_SECRET" in stderr


def test_starts_with_a_secret():
    code, stderr = helpers.startup_without_secret(
        SERVICE_ROOT, "main", secret_value=helpers.SECRET)
    assert code == 0, stderr


# --- the rollout flag -----------------------------------------------------

def test_auth_enforced_false_allows_and_logs(api, stub_search, monkeypatch, caplog):
    monkeypatch.setenv("AUTH_ENFORCED", "false")
    with caplog.at_level("WARNING"):
        response = api.get("/search?keyword=leak")
    assert response.status_code == 200
    assert any("would have been refused" in record.message for record in caplog.records)
