import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opensearchpy.exceptions import (
    ConnectionError as OpenSearchConnectionError,
    ConnectionTimeout,
    OpenSearchException,
)

import platform_auth

from app.routers import alerts, dashboard, ddos, http_logs, flows, et_alerts

logger = logging.getLogger("sqs.api")

# Default-deny every route. Passed to the constructor, not appended later:
# FastAPI copies router-level dependencies into each route as it is registered,
# so a dependency added after include_router() would miss every route.
#
# /health is the orchestration layer's liveness probe and is the only exemption.
# Every route here is a read, so none is admin-gated.
#
# Reads JWT_SECRET at import, so uvicorn fails to start without it.
_auth = platform_auth.fastapi_dependency("sqs", exempt_paths=("/health",))

app = FastAPI(
    title="SECUR-EU DASHBOARDS",
    version="1.0.0",
    dependencies=[_auth],
    # The interactive docs and the schema they read are served by routes that
    # app-level dependencies do not cover - verified, they answer 200 without a
    # token - so leaving them on would publish the full endpoint map of an
    # otherwise authenticated service.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
platform_auth.install_fastapi_errors(app)

app.add_middleware(
    CORSMiddleware,
    # Explicit origins, never "*" - these routes now read a credential out of a
    # request header. DASHBOARD_ORIGIN comes from start.sh.
    allow_origins=platform_auth.dashboard_origins(),
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning"],
)


# Every endpoint is a thin wrapper over one OpenSearch query, so the errors
# that client can raise are handled once here, not in each handler. Without
# this, a rejected query or an unreachable cluster is an unhandled exception and
# the dashboard gets a 500 with a traceback in the logs.
@app.exception_handler(OpenSearchException)
def opensearch_exception_handler(request: Request, exc: OpenSearchException):
    if isinstance(exc, (OpenSearchConnectionError, ConnectionTimeout)):
        logger.warning("opensearch unreachable for %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=503,
            content={"detail": "Search backend unavailable"},
        )

    logger.warning("opensearch rejected query for %s: %s", request.url.path, exc)
    return JSONResponse(
        status_code=502,
        content={"detail": "Search backend error"},
    )


app.include_router(alerts.router)
app.include_router(ddos.router)
app.include_router(http_logs.router)
app.include_router(dashboard.router)
app.include_router(flows.router)
app.include_router(et_alerts.router)


@app.get("/health")
def health_check():
    return {"status": "healthy"}
