"""Authentication on the VSP service, per AUTH-CONTRACT.md.

Run from backend/vsp:

    cd backend/vsp && python3 -m pytest

conftest.py sets JWT_SECRET and chdirs here before this module is imported;
Vulnerability_Score_Prediction refuses to import without the secret.

Note on scope: the contract names `DELETE /vsp/predictions` (unfiltered
delete-all) and `DELETE /vsp/predictions/:id` as this service's destructive
routes. They are not served here - they are on the pentest Go backend at port
3001, which is what frontend/components/cti/VSPDashboard.js:242 calls. They have
to be gated there; this suite cannot cover them.

What this service actually has is /clear and /clear_last, and they destroy only
the caller's own Flask cookie session - there is no database here. They are
gated to admin as this service's delete verbs, not because they protect shared
state. vsp has no shared destructive route at all.
"""

import os
import pathlib

import pytest

import auth_test_helpers as helpers
import Vulnerability_Score_Prediction as vsp
from auth_test_helpers import (
    BODY_BAD_TOKEN,
    BODY_NO_CREDENTIALS,
    BODY_NOT_ADMIN,
    assert_refusal,
    bearer,
)

SERVICE_ROOT = pathlib.Path(__file__).resolve().parent

VALID_METRICS = {
    "AV": "NETWORK", "AC": "LOW", "PR": "NONE", "UI": "NONE",
    "S": "UNCHANGED", "C": "HIGH", "I": "HIGH", "A": "HIGH",
}

# This service's delete verbs, gated to admin. Note what they actually touch:
# there is no database here, so both only clear the caller's own Flask cookie
# session. vsp has no shared destructive route - see the module docstring.
ADMIN_ROUTES = [("POST", "/clear"), ("POST", "/clear_last")]

NORMAL_ROUTES = [
    ("GET", "/"),
    ("POST", "/"),
    ("POST", "/save"),
    ("GET", "/download"),
    ("POST", "/predict"),
    ("POST", "/recalculate"),
]

EXEMPT_ROUTES = [("GET", "/health")]

ALL_ROUTES = ADMIN_ROUTES + NORMAL_ROUTES + EXEMPT_ROUTES


@pytest.fixture
def anonymous():
    vsp.app.config["TESTING"] = True
    with vsp.app.test_client() as c:
        yield c


def call(client, method, path, **kwargs):
    return client.open(path, method=method, **kwargs)


# --- the vendored module is still the shared one --------------------------

def test_platform_auth_copy_matches_canonical():
    helpers.assert_vendored_copy_is_canonical(SERVICE_ROOT)


# --- no credentials -------------------------------------------------------

@pytest.mark.parametrize("method,path", ADMIN_ROUTES + NORMAL_ROUTES)
def test_no_header_is_401(anonymous, method, path):
    assert_refusal(call(anonymous, method, path), 401, BODY_NO_CREDENTIALS)


def test_health_needs_no_token(anonymous):
    """The orchestration layer polls it, and it leaks nothing but liveness."""
    response = anonymous.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_every_route_is_covered():
    """Every rule in the URL map appears in one of the lists above, so a route
    added later cannot slip in unprotected and untested."""
    declared = {(method, path) for method, path in ALL_ROUTES}
    actual = set()
    for rule in vsp.app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            actual.add((method, rule.rule))
    assert actual == declared, f"url map and test lists disagree: {actual ^ declared}"


# --- bad credentials ------------------------------------------------------

@pytest.mark.parametrize("name,header", helpers.rejected_tokens())
def test_bad_token_is_401(anonymous, name, header):
    response = anonymous.post("/predict", json={"description": "x"},
                              headers={"Authorization": header})
    assert_refusal(response, 401, BODY_BAD_TOKEN)


# --- role ----------------------------------------------------------------

@pytest.mark.parametrize("method,path", ADMIN_ROUTES)
def test_non_admin_is_403_on_destructive_routes(anonymous, method, path):
    response = call(anonymous, method, path, headers=helpers.user_headers())
    assert_refusal(response, 403, BODY_NOT_ADMIN)


@pytest.mark.parametrize("method,path", ADMIN_ROUTES)
def test_admin_reaches_the_destructive_handlers(anonymous, method, path):
    """Both redirect to / on success, which means the view ran."""
    response = call(anonymous, method, path, headers=helpers.admin_headers())
    assert response.status_code == 302
    assert response.headers["Location"] == "/"


def test_non_admin_can_predict(anonymous):
    """A prediction only computes, so it stays open to every logged-in user."""
    response = anonymous.post("/predict", json={"description": "buffer overflow in the parser"},
                              headers=helpers.user_headers())
    assert response.status_code == 200
    assert "cvss_score" in response.get_json()


def test_non_admin_can_recalculate(anonymous):
    response = anonymous.post("/recalculate", json=VALID_METRICS,
                              headers=helpers.user_headers())
    assert response.status_code == 200


@pytest.mark.parametrize("role", ["Admin", "ADMIN", "administrator", "", "user"])
def test_near_miss_roles_are_not_admin(anonymous, role):
    """The contract treats any value that is not exactly "admin" as a normal
    user, so neither case nor prefix may be enough."""
    response = anonymous.post("/clear", headers=bearer(helpers.token(role=role)))
    assert_refusal(response, 403, BODY_NOT_ADMIN)


# --- CORS -----------------------------------------------------------------

def test_preflight_needs_no_token(anonymous):
    response = anonymous.options(
        "/predict",
        headers={
            "Origin": "http://dashboard.test:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert response.status_code < 400
    assert response.headers.get("Access-Control-Allow-Origin") == "http://dashboard.test:3000"


def test_the_401_still_carries_cors_headers(anonymous):
    """frontend/lib/auth.js refreshes its token when a call answers 401, so the
    browser has to be able to READ the 401 rather than see an opaque CORS
    error."""
    response = anonymous.post("/predict", json={"description": "x"},
                              headers={"Origin": "http://dashboard.test:3000"})
    assert response.status_code == 401
    assert response.headers.get("Access-Control-Allow-Origin") == "http://dashboard.test:3000"


def test_the_static_route_needs_a_token(anonymous):
    """Flask registers a `static` endpoint on every app, and this service's
    static/ directory holds the model pickles. The route-coverage test skips
    that endpoint, so it gets its own check here."""
    response = anonymous.get("/static/cvss_score_model.pkl")
    assert response.status_code == 401
    assert response.get_json() == {"error": "authentication required"}


def test_cors_does_not_allow_every_origin(anonymous):
    response = anonymous.post("/predict", json={"description": "x"},
                              headers={**helpers.user_headers(), "Origin": "http://evil.test"})
    assert response.headers.get("Access-Control-Allow-Origin") not in ("*", "http://evil.test")


# --- startup --------------------------------------------------------------

@pytest.mark.parametrize("secret,label", [(None, "unset"), ("", "empty"), ("   ", "whitespace")])
def test_refuses_to_start_without_a_usable_secret(secret, label):
    """gunicorn is pointed at Vulnerability_Score_Prediction:app with
    --preload, so importing that module is what "starting" means: the master
    dies before forking a worker."""
    code, stderr = helpers.startup_without_secret(
        SERVICE_ROOT, "Vulnerability_Score_Prediction", secret_value=secret,
    )
    assert code != 0, f"service started with a {label} JWT_SECRET"
    assert "JWT_SECRET" in stderr


def test_starts_with_a_secret():
    code, stderr = helpers.startup_without_secret(
        SERVICE_ROOT, "Vulnerability_Score_Prediction", secret_value=helpers.SECRET,
    )
    assert code == 0, stderr


# --- the rollout flag -----------------------------------------------------

def test_auth_enforced_false_allows_and_logs(anonymous, monkeypatch, caplog):
    """AUTH_ENFORCED is read per request, so the flag can be observed without
    rebuilding the app."""
    monkeypatch.setenv("AUTH_ENFORCED", "false")
    with caplog.at_level("WARNING"):
        response = anonymous.post("/clear")
    assert response.status_code == 302
    assert any("would have been refused" in record.message for record in caplog.records)


def test_auth_enforced_defaults_to_true(monkeypatch):
    monkeypatch.delenv("AUTH_ENFORCED", raising=False)
    import platform_auth

    assert platform_auth.is_enforced() is True


@pytest.mark.parametrize("value", ["false", "FALSE", "False", "0", "no", "off", " false "])
def test_auth_enforced_off_values(monkeypatch, value):
    monkeypatch.setenv("AUTH_ENFORCED", value)
    import platform_auth

    assert platform_auth.is_enforced() is False


@pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", "", "anything-else"])
def test_everything_else_leaves_auth_enforced(monkeypatch, value):
    """Fails closed: only an explicit off-value disables enforcement, so a
    typo in the compose file cannot silently turn authentication off."""
    monkeypatch.setenv("AUTH_ENFORCED", value)
    import platform_auth

    assert platform_auth.is_enforced() is True
