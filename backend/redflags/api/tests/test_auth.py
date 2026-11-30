"""Authentication on the Red Flags API, per AUTH-CONTRACT.md.

Run from backend/redflags/api:

    cd backend/redflags/api && python3 -m pytest tests/

Unlike the rest of this suite, these tests DO import main.py - the point is to
prove the real app object is wired, so importing a stand-in would prove nothing.
main.py pulls in slowapi and drain3, which are in requirements.txt but are not
always present in a bare checkout, so the two are stubbed when, and only when,
they cannot be imported: wherever the real packages exist (the image, CI) the
real ones are used and the stubs never load. This is deliberately not
pytest.importorskip - a skipped auth suite is a false green.

No database: every refusal happens before a handler runs, and the one route used
for the 200 case, `/`, returns a static dict.
"""

import pathlib
import sys

import pytest

SERVICE_ROOT = pathlib.Path(__file__).resolve().parent.parent
TESTS_DIR = pathlib.Path(__file__).resolve().parent

# Must run before `import main`: it pulls in slowapi and drain3.
sys.path.insert(0, str(TESTS_DIR))
import _optional_deps  # noqa: E402

_optional_deps.install()

import auth_test_helpers as helpers  # noqa: E402
from auth_test_helpers import (  # noqa: E402
    BODY_BAD_TOKEN,
    BODY_NO_CREDENTIALS,
    assert_refusal,
)
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402


@pytest.fixture
def api():
    return TestClient(main.app)


def service_routes():
    """Every path the app serves, read from the app itself, so a route added
    later is covered the day it lands.

    Nothing is exempt here: this service has no health endpoint, and `/` lists
    the API surface rather than reporting liveness.
    """
    routes = []
    for route in main.app.routes:
        path = getattr(route, "path", None)
        methods = (getattr(route, "methods", set()) or set()) - {"HEAD", "OPTIONS"}
        for method in sorted(methods):
            if path:
                routes.append((method, path))
    return sorted(routes)


def call(api, method, path):
    # Path parameters need a value that satisfies the route's own bounds, so the
    # request reaches the auth layer rather than failing validation first.
    path = path.replace("{incident_id}", "1").replace("{ip_address}", "192.0.2.1")
    return api.request(method, path)


# --- the vendored module is still the shared one --------------------------

def test_platform_auth_copy_matches_canonical():
    helpers.assert_vendored_copy_is_canonical(SERVICE_ROOT)


def test_platform_auth_is_in_the_image():
    """This service's Dockerfile copies files one by one, so a module that is
    not listed there is simply absent from the image and main.py dies on
    ImportError at startup."""
    dockerfile = (SERVICE_ROOT / "dockerfile").read_text()
    assert "COPY platform_auth.py ." in dockerfile


# --- no credentials -------------------------------------------------------

@pytest.mark.parametrize("method,path", service_routes())
def test_no_header_is_401(api, method, path):
    assert_refusal(call(api, method, path), 401, BODY_NO_CREDENTIALS)


def test_there_are_routes_to_protect():
    """Guards the parametrisation above: an empty list would make every one of
    those tests vacuously pass."""
    assert len(service_routes()) >= 8


# --- bad credentials ------------------------------------------------------

@pytest.mark.parametrize("name,header", helpers.rejected_tokens())
def test_bad_token_is_401(api, name, header):
    response = api.get("/", headers={"Authorization": header})
    assert_refusal(response, 401, BODY_BAD_TOKEN)


def test_the_refusal_is_not_fastapis_detail_shape(api):
    body = api.get("/").json()
    assert "detail" not in body
    assert set(body) == {"error"}


# --- valid tokens ---------------------------------------------------------

def test_a_normal_user_reaches_the_handler(api):
    """Every route here reads, so none is admin-gated: a normal user is enough
    and an admin is not required."""
    response = api.get("/", headers=helpers.user_headers())
    assert response.status_code == 200
    assert response.json()["service"] == "Red Flags API"


def test_an_admin_also_reaches_the_handler(api):
    assert api.get("/", headers=helpers.admin_headers()).status_code == 200


# --- the API key that used to be commented out ----------------------------

def test_the_commented_out_api_key_check_is_gone():
    """It sat disabled at main.py:63-66 for the whole life of the service. The
    contract forbids a second token type, so it is replaced, not revived."""
    source = (SERVICE_ROOT / "main.py").read_text()
    assert "verify_api_key" not in source
    assert 'API_KEY = os.getenv' not in source


# --- the docs routes ------------------------------------------------------

@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_docs_are_not_served(api, path):
    """They were on at /docs and /redoc, and app-level dependencies do not
    cover them, so they would have published the endpoint map of an otherwise
    authenticated service."""
    assert api.get(path).status_code == 404


def test_the_root_response_no_longer_advertises_docs(api):
    body = api.get("/", headers=helpers.user_headers()).json()
    assert "docs" not in body


# --- CORS -----------------------------------------------------------------

def test_preflight_needs_no_token(api):
    response = api.options(
        "/incidents",
        headers={
            "Origin": "http://dashboard.test:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert response.status_code < 400
    assert response.headers.get("access-control-allow-origin") == "http://dashboard.test:3000"


def test_the_upstream_hardcoded_origins_are_gone(api):
    """The list used to carry iee.ihu.gr and an ngrok tunnel from the upstream
    project's own deployment, which a customer install has no reason to trust."""
    for origin in ("https://redflags.iee.ihu.gr",
                   "https://ventricular-ariah-burly.ngrok-free.dev"):
        response = api.get("/", headers={**helpers.user_headers(), "Origin": origin})
        assert response.headers.get("access-control-allow-origin") != origin


# --- startup --------------------------------------------------------------

@pytest.mark.parametrize("secret,label", [(None, "unset"), ("", "empty"), ("   ", "whitespace")])
def test_refuses_to_start_without_a_usable_secret(secret, label):
    """uvicorn is pointed at main:app, so importing that module is what
    "starting" means."""
    code, stderr = helpers.startup_without_secret(
        SERVICE_ROOT, "main", secret_value=secret,
        preamble=f"import sys; sys.path.insert(0, {str(TESTS_DIR)!r}); "
                 "import _optional_deps; _optional_deps.install()",
    )
    assert code != 0, f"service started with a {label} JWT_SECRET"
    assert "JWT_SECRET" in stderr


# --- the rollout flag -----------------------------------------------------

def test_auth_enforced_false_allows_and_logs(api, monkeypatch, caplog):
    monkeypatch.setenv("AUTH_ENFORCED", "false")
    with caplog.at_level("WARNING"):
        response = api.get("/")
    assert response.status_code == 200
    assert any("would have been refused" in record.message for record in caplog.records)
