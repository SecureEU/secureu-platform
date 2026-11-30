"""Token minting and the shared contract assertions, for every service's auth
suite.

Test-only: it lives in backend/_shared/ and is NOT vendored into the services or
into any image. Each service's tests put this directory on sys.path, which they
can do because they run from the repository, not from a container.

Keeping the helpers here means the contract's status codes and bodies are
asserted from one place: a service whose auth is subtly different fails against
the same expectations as the other four.
"""

import datetime
import hashlib
import os
import pathlib
import subprocess
import sys

import jwt

SECRET = "test-secret-not-a-real-deployment-key"
OTHER_SECRET = "a-different-secret-entirely"

SHARED_DIR = pathlib.Path(__file__).resolve().parent
CANONICAL = SHARED_DIR / "platform_auth.py"

# The three bodies the contract specifies, verbatim.
BODY_NO_CREDENTIALS = {"error": "authentication required"}
BODY_BAD_TOKEN = {"error": "invalid or expired token"}
BODY_NOT_ADMIN = {"error": "insufficient permissions"}


def _exp(minutes):
    return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=minutes)


def claims(role="user", sub="507f1f77bcf86cd799439011", email="user@example.test"):
    """The claim set frontend/app/api/v1/auth/login/route.js mints."""
    return {"sub": sub, "email": email, "role": role}


def token(role="user", secret=SECRET, minutes=15, algorithm="HS256", with_exp=True):
    payload = claims(role)
    if with_exp:
        payload["exp"] = _exp(minutes)
    return jwt.encode(payload, secret, algorithm=algorithm)


def admin_token(**kwargs):
    return token(role="admin", **kwargs)


def bearer(value):
    return {"Authorization": f"Bearer {value}"}


def admin_headers():
    return bearer(admin_token())


def user_headers():
    return bearer(token())


def alg_none_token():
    """A token whose header says alg: none and which carries no signature.

    PyJWT refuses to *encode* this without an explicit opt-out, which is the
    point: the attack is a token an attacker hand-builds, so the test has to
    hand-build it too.
    """
    return jwt.encode(claims(role="admin") | {"exp": _exp(15)}, key="", algorithm="none")


def rejected_tokens():
    """(id, Authorization header value) for every token that must be refused.

    One list so no service can quietly accept a shape another refuses.
    """
    return [
        ("wrong-secret", f"Bearer {token(secret=OTHER_SECRET)}"),
        ("wrong-secret-admin", f"Bearer {admin_token(secret=OTHER_SECRET)}"),
        ("alg-none", f"Bearer {alg_none_token()}"),
        # Correctly signed with the right secret, but a different HMAC
        # algorithm: accepted by a library call that passes `algorithms` loosely.
        ("alg-hs512", f"Bearer {token(algorithm='HS512')}"),
        ("expired", f"Bearer {token(minutes=-1)}"),
        # Valid signature, no exp: a token that never expires.
        ("no-exp", f"Bearer {token(with_exp=False)}"),
        ("not-bearer", f"Basic {token()}"),
        ("bearer-no-token", "Bearer"),
        ("bearer-empty", "Bearer "),
        ("raw-token-no-scheme", token()),
        ("garbage", "Bearer not-a-jwt"),
        ("two-tokens", f"Bearer {token()} {token()}"),
    ]


def assert_vendored_copy_is_canonical(service_dir):
    """The service's platform_auth.py is byte-identical to the canonical file.

    Vendoring is what lets five independently-built images share one
    implementation; this is what stops them becoming five implementations.
    """
    vendored = pathlib.Path(service_dir) / "platform_auth.py"
    assert vendored.is_file(), f"{vendored} is missing - run backend/_shared/sync.sh"
    want = hashlib.sha256(CANONICAL.read_bytes()).hexdigest()
    got = hashlib.sha256(vendored.read_bytes()).hexdigest()
    assert got == want, (
        f"{vendored} has drifted from {CANONICAL}.\n"
        "Edit the canonical file and re-run backend/_shared/sync.sh."
    )


def assert_refusal(response, status, body):
    """Status and body both, because a 401 carrying FastAPI's {"detail": ...}
    satisfies the status code and still breaks every client."""
    assert response.status_code == status, (
        f"expected {status}, got {response.status_code}: {_text(response)[:200]}"
    )
    assert _json(response) == body, f"body was {_json(response)!r}, expected {body!r}"


def _json(response):
    # Works for both the Flask test client and the Starlette one.
    getter = getattr(response, "get_json", None)
    return getter() if getter else response.json()


def _text(response):
    data = getattr(response, "data", None)
    return data.decode("utf-8", "replace") if data is not None else response.text


def startup_without_secret(service_dir, import_target, secret_value=None,
                           extra_env=None, preamble=""):
    """Import the real entry module in a subprocess and return (rc, stderr).

    A subprocess, because "the service fails to start" means the import of the
    module gunicorn/uvicorn is pointed at raises - which cannot be observed in a
    process that has already imported it successfully.

    `preamble` is Python run before the import, for a service whose entry module
    needs something installed first (redflags stubs its optional dependencies).
    """
    env = dict(os.environ)
    env.pop("JWT_SECRET", None)
    if secret_value is not None:
        env["JWT_SECRET"] = secret_value
    env.update(extra_env or {})
    env["PYTHONPATH"] = os.pathsep.join(
        [str(service_dir)] + [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    )
    result = subprocess.run(
        [sys.executable, "-c", f"{preamble}\nimport {import_target}"],
        cwd=str(service_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return result.returncode, result.stderr
