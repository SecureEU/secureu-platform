import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opensearchpy.exceptions import (
    ConnectionError as OpenSearchConnectionError,
    ConnectionTimeout,
    OpenSearchException,
)

from app.routers import alerts, dashboard, ddos, http_logs, flows, et_alerts

logger = logging.getLogger("sqs.api")

app = FastAPI(title="SECUR-EU DASHBOARDS", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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
