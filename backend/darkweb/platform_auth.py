"""Platform JWT verification — the single implementation, shared by every
Python service.

This file is CANONICAL. A byte-identical copy is vendored into each service
directory (sslchecker/, vsp/, sqs/, darkweb/, redflags/api/) because the five
services are built as five independent Docker images, each with its own build
context and requirements.txt: a module outside the build context cannot be
COPYd in, and a shared package nobody installs is a shared package that drifts.
Each service's test suite asserts its copy still hashes equal to this one, so
"five files" stays "one implementation".

    Edit backend/_shared/platform_auth.py, then re-run:
        backend/_shared/sync.sh

Everything about a token — parsing, algorithm pinning, claim requirements and
the error bodies — lives in verify() below. The two framework adapters are
thin: they turn an AuthError into that framework's response and nothing else.

Contract: AUTH-CONTRACT.md at the repository root.
"""

import logging
import os

import jwt  # PyJWT

LOG = logging.getLogger("platform.auth")

# The only algorithm this platform mints (frontend/lib/jwt.js) and therefore the
# only one it accepts. Passing a list to PyJWT is what prevents the token's own
# header from choosing — `alg: none` and the RS*/ES* confusion attacks both come
# from letting the library trust that field.
ALGORITHM = "HS256"

# Response bodies, verbatim from the contract. Never add the parse error, the
# token or the secret to these; the reason is logged server-side instead.
ERROR_NO_CREDENTIALS = "authentication required"
ERROR_BAD_TOKEN = "invalid or expired token"
ERROR_NOT_ADMIN = "insufficient permissions"

ADMIN_ROLE = "admin"

_FALSEY = frozenset({"0", "false", "no", "off"})


class AuthError(Exception):
    """A request that must be refused.

    `status` and `public` are what the caller sees; `reason` is for the log and
    must never reach the response.
    """

    def __init__(self, status, public, reason):
        super().__init__(reason)
        self.status = status
        self.public = public
        self.reason = reason

    @property
    def body(self):
        return {"error": self.public}


def load_secret():
    """The HMAC key, or raise RuntimeError so the service fails to start.

    Never falls back to a default, never generates one, never disables auth.
    An empty or whitespace-only value is rejected as well as a missing one: an
    empty HMAC key still signs and verifies perfectly, so it is not a
    misconfiguration that fails safe, it is a key an attacker already knows.
    """
    value = os.environ.get("JWT_SECRET")
    if value is None or not value.strip():
        raise RuntimeError(
            "JWT_SECRET is not set (or is empty). This service refuses to start "
            "without it. backend/gen-secrets.sh creates it and backend/start.sh "
            "exports it; a container also needs it listed in the service's "
            "docker-compose.yml environment block."
        )
    return value


def is_enforced():
    """AUTH_ENFORCED, default true.

    False logs what would have been rejected and allows it, so an operator can
    diagnose a lockout on a running deployment. It is not a ship-disabled flag.
    """
    raw = os.environ.get("AUTH_ENFORCED")
    if raw is None:
        return True
    return raw.strip().lower() not in _FALSEY


def warn_if_unenforced(service):
    """Log the prominent per-startup warning the contract requires."""
    if not is_enforced():
        LOG.warning(
            "=" * 72 + "\n"
            "  AUTH_ENFORCED=false — %s is accepting UNAUTHENTICATED requests.\n"
            "  Every request that would have been rejected is logged and allowed.\n"
            "  This is a diagnostic setting. Never run a deployment this way.\n"
            + "=" * 72,
            service,
        )


def dashboard_origins():
    """The browser origins allowed to call these services, newest-first.

    Never "*": every service here reads a credential out of a request header,
    and "*" paired with credentials is reachable from any page the operator's
    browser happens to have open. DASHBOARD_ORIGIN is exported by
    backend/start.sh from the deployment's own SERVER_IP and passed through each
    docker-compose.yml; the localhost default is for a developer running the
    service by hand, not for a deployment.
    """
    raw = os.environ.get("DASHBOARD_ORIGIN", "").strip()
    if not raw:
        return ["http://localhost:3000"]
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def _bearer(header):
    """The token out of an Authorization header, or raise."""
    if header is None or not header.strip():
        raise AuthError(401, ERROR_NO_CREDENTIALS, "no Authorization header")

    parts = header.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise AuthError(401, ERROR_BAD_TOKEN, "Authorization header is not 'Bearer <token>'")
    if not parts[1]:
        raise AuthError(401, ERROR_BAD_TOKEN, "Bearer header carries no token")
    return parts[1]


def verify(header, secret, require_admin=False):
    """Validate an Authorization header and return the token's claims.

    Raises AuthError (401 or 403). The caller passes the raw header value, so
    this function is identical under Flask and FastAPI and is the only place a
    token is ever parsed.
    """
    token = _bearer(header)

    # Read the header before decoding and refuse anything that is not exactly
    # HS256. PyJWT's `algorithms=` already rejects these, but an explicit check
    # means an accidental loosening of that argument cannot silently re-open
    # algorithm confusion, and it gives a precise log line for `alg: none`.
    try:
        declared = jwt.get_unverified_header(token).get("alg")
    except jwt.PyJWTError as exc:
        raise AuthError(401, ERROR_BAD_TOKEN, f"unreadable token header: {exc}") from exc
    if declared != ALGORITHM:
        raise AuthError(
            401, ERROR_BAD_TOKEN, f"token declares alg={declared!r}, only {ALGORITHM} is accepted"
        )

    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            # PyJWT validates `exp` when present but accepts a token without
            # one, which is a token that never expires. The contract says access
            # tokens live 15 minutes, so a missing exp is a malformed token.
            options={"require": ["exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError(401, ERROR_BAD_TOKEN, "token expired") from exc
    except jwt.PyJWTError as exc:
        raise AuthError(401, ERROR_BAD_TOKEN, f"token rejected: {type(exc).__name__}: {exc}") from exc

    if require_admin and not is_admin(claims):
        raise AuthError(
            403,
            ERROR_NOT_ADMIN,
            "role=%r is not admin (sub=%s)" % (claims.get("role"), claims.get("sub")),
        )

    return claims


def is_admin(claims):
    """Exact match on "admin". The contract treats every other value, including
    "Admin" and "administrator", as a normal user."""
    return claims.get("role") == ADMIN_ROLE


def _authorise(header, secret, require_admin, method, path):
    """Shared adapter body: returns (claims, error_or_None).

    Under AUTH_ENFORCED=false a refusal is logged and downgraded to a pass with
    no claims, which is the whole point of the flag.
    """
    try:
        return verify(header, secret, require_admin=require_admin), None
    except AuthError as exc:
        if is_enforced():
            LOG.warning("auth refused %s %s: %s", method, path, exc.reason)
            return None, exc
        LOG.warning(
            "AUTH_ENFORCED=false — ALLOWING %s %s which would have been refused %d: %s",
            method, path, exc.status, exc.reason,
        )
        return None, None


# ---------------------------------------------------------------------------
# Flask
# ---------------------------------------------------------------------------

def install_flask_auth(app, service, exempt_views=(), admin_views=()):
    """Default-deny every view on `app`, with the named exemptions.

    `exempt_views` and `admin_views` hold *view function names*, not paths, so a
    view reachable at two routes cannot be half-protected: sslchecker serves one
    function at both /api/scan and /api/check.

    Reads JWT_SECRET once, here, so a service with no secret dies during app
    construction instead of answering requests.
    """
    secret = load_secret()
    warn_if_unenforced(service)
    exempt = frozenset(exempt_views)
    admin = frozenset(admin_views)

    @app.before_request
    def _authenticate():
        from flask import g, jsonify, request

        # A CORS preflight carries no Authorization header by definition, so
        # refusing it would make the browser report a CORS failure for every
        # authenticated call rather than a 401.
        if request.method == "OPTIONS":
            return None

        # Blueprint endpoints are "<blueprint>.<view>"; match on the view.
        endpoint = (request.endpoint or "").rsplit(".", 1)[-1]
        if endpoint in exempt:
            return None
        # No endpoint means Werkzeug matched nothing: let it 404 rather than
        # answering 401 for every unroutable path.
        if not endpoint:
            return None

        claims, error = _authorise(
            request.headers.get("Authorization"), secret,
            endpoint in admin, request.method, request.path,
        )
        if error is not None:
            # jsonify directly, not abort(): abort() raises an HTTPException and
            # sslchecker's handler for those adds a "status" key, which is not
            # the body the contract specifies.
            return jsonify(error.body), error.status
        g.claims = claims
        return None

    return app


# ---------------------------------------------------------------------------
# FastAPI
# ---------------------------------------------------------------------------

def fastapi_dependency(service, exempt_paths=(), admin_paths=()):
    """The dependency that default-denies every route, for
    FastAPI(dependencies=[...]).

    It has to be a dependency rather than a middleware so that a 401 still
    passes back out through CORSMiddleware and the browser can read it, and it
    has to be passed to the constructor rather than appended afterwards:
    FastAPI copies router-level dependencies into each route as that route is
    registered, so a dependency added later would silently miss every route
    already defined.

    `exempt_paths` and `admin_paths` are exact request paths. Reads JWT_SECRET
    here, at import time, so a service with no secret dies on startup instead of
    answering requests.

    Pair with install_fastapi_errors(app), which shapes the refusal.
    """
    from fastapi import Depends, Request

    secret = load_secret()
    warn_if_unenforced(service)
    exempt = frozenset(exempt_paths)
    admin = frozenset(admin_paths)

    def _authenticate(request: Request):
        # A CORS preflight carries no Authorization header by definition, so
        # refusing it would make the browser report a CORS failure for every
        # authenticated call rather than a readable 401.
        if request.method == "OPTIONS":
            return None
        path = request.url.path
        if path in exempt:
            return None
        claims, error = _authorise(
            request.headers.get("authorization"), secret,
            path in admin, request.method, path,
        )
        if error is not None:
            raise error
        request.state.claims = claims
        return claims

    return Depends(_authenticate)


def install_fastapi_errors(app):
    """Render AuthError as the contract's body.

    FastAPI's own HTTPException renders {"detail": ...}; the contract specifies
    {"error": ...}, so the refusal cannot be an HTTPException.
    """
    from fastapi.responses import JSONResponse

    async def _handler(request, exc):
        return JSONResponse(status_code=exc.status, content=exc.body)

    app.add_exception_handler(AuthError, _handler)
    return app
