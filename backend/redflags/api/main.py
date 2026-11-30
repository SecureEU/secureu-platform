from fastapi import FastAPI, HTTPException, Query, Path, Header, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import IPvAnyAddress
from typing import Optional, List, Literal
from datetime import datetime, timedelta
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from fastapi.middleware.cors import CORSMiddleware
import logging
import os

import psycopg2
import psycopg2.pool

import platform_auth

from database import db
from drain_analysis import drain_analyzer
from raw_log_reader import raw_log_reader

logger = logging.getLogger("redflags.api")

# Default-deny every route. Passed to the constructor, not appended later:
# FastAPI copies router-level dependencies into each route as it is registered,
# so a dependency added after the route decorators would miss every one of them.
#
# Every route here reads: nothing deletes, overwrites or starts a scan, so none
# is admin-gated. /analyze/templates is a POST but only re-parses incidents
# already in the database, bounded by max_logs.
#
# Nothing is exempt: this service has no health endpoint, and `/` lists the API
# surface rather than reporting liveness.
#
# Reads JWT_SECRET at import, so uvicorn fails to start without it. This also
# replaces the API-key check that was commented out below - the contract forbids
# a second token type, so the user JWT is the only credential here.
_auth = platform_auth.fastapi_dependency("redflags")

app = FastAPI(
    title = "Red Flags API",
    description = "REST API for querying security incidents detected.",
    version = "1.0.0",
    dependencies = [_auth],
    # The interactive docs and the schema they read are served by routes that
    # app-level dependencies do not cover - verified, they answer 200 without a
    # token - so leaving them on would publish the full endpoint map of an
    # otherwise authenticated service.
    docs_url = None,
    redoc_url = None,
    openapi_url = None
)
platform_auth.install_fastapi_errors(app)

# Was a hardcoded list carrying origins from the upstream project's own
# deployment (iee.ihu.gr, an ngrok tunnel), which have no business being trusted
# by a customer install. DASHBOARD_ORIGIN comes from start.sh.
app.add_middleware(
    CORSMiddleware,
    allow_origins=platform_auth.dashboard_origins(),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning"],
)

# Limit request rate
limiter = Limiter(key_func = get_remote_address)
# slowapi's handler reads request.app.state.limiter; with any other name the
# 429 response itself raises AttributeError and the client gets a 500.
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Values the detector is allowed to write, so a filter can never carry anything
# else as far as the database.
Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO", "UNKNOWN"]
LogType = Literal["system", "web", "application"]
HOSTNAME_PATTERN = r"^[A-Za-z0-9._:-]+$"
MAX_INCIDENT_ID = 2147483647  # security_incidents.id is a 32-bit serial

# The commented-out API key check that used to sit here is gone: every route is
# now behind the platform JWT (see _auth above), and the contract forbids adding
# a second token type or a per-service shared key alongside it.


def backend_error(exc: Exception, what: str) -> HTTPException:
    """Log the real cause, hand the client a response that leaks nothing."""
    logger.exception(what)
    if isinstance(exc, (psycopg2.OperationalError, psycopg2.InterfaceError,
                        psycopg2.pool.PoolError)):
        return HTTPException(status_code = 503, detail = "Database unavailable")
    return HTTPException(status_code = 500, detail = what)


@app.get("/")
@limiter.limit("100/minute")
def root(request: Request):
    return {
        "service": "Red Flags API",
        "version": "1.0.0",
        "status": "running",
        "endpoints": {
            "incidents": "/incidents",
            "statistics": "/statistics"
        }
    }

@app.get("/raw-logs/recent")
@limiter.limit("100/minute")
def get_recent_raw_logs(
    request: Request,
    n: int = Query(100, ge=1, le=1000, description="Number of recent logs to return (max 1000)"),
    log_type: Optional[LogType] = Query(None, description="Filter by log type (e.g. system logs, web logs)"),
    source_host: Optional[str] = Query(None, max_length=255, pattern=HOSTNAME_PATTERN, description="Filter by source host")
):
    try:
        result = raw_log_reader.get_recent_logs(
            n = n,
            log_type = log_type,
            source_host = source_host
        )

        result["filters"] = {
            "n": n,
            "log_type": log_type,
            "source_host": source_host
        }

        return result

    except Exception as e:
        raise backend_error(e, "Failed to read raw logs")

@app.get("/raw-logs/stats")
@limiter.limit("100/minute")
def get_raw_log_stats(request: Request):
    try:
        stats = raw_log_reader.get_statistics()
        return stats
    except Exception as e:
        raise backend_error(e, "Failed to get log statistics")


@app.get("/incidents")
@limiter.limit("100/minute")
def list_incidents(
    request: Request,
    limit: int = Query(20, ge=1, le=100, description="Number of results (max 100)"),
    offset: int = Query(0, ge=0, le=1000000, description = "Skip N results (pagination)"),
    severity: Optional[Severity] = Query(None, description = "Filter by severity (CRITICAL, HIGH, MEDIUM, LOW, INFO)"),
    log_type: Optional[LogType] = Query(None, description="Filter by log type (system, web, application)"),
    source_host: Optional[str] = Query(None, max_length=255, pattern=HOSTNAME_PATTERN, description="Filter by source host"),
    hours: Optional[int] = Query(None, ge=0, le=8760, description="Last N hours (e.g., 24)")
    ):
    try:
        # Date range if hours is provided
        date_from = None
        if hours:
            date_from = datetime.now() - timedelta(hours=hours)

        incidents = db.get_incidents(
            limit = limit,
            offset = offset,
            severity = severity,
            log_type = log_type,
            source_host = source_host,
            date_from = date_from
        )

        return {
            "total_returned": len(incidents),
            "limit": limit,
            "offset": offset,
            "filters": {
                "severity": severity,
                "log_type": log_type,
                "source_host": source_host,
                "hours": hours
            },
            "incidents": incidents
        }
    except Exception as e:
        raise backend_error(e, "Database error")

@app.get("/incidents/{incident_id}")
@limiter.limit("100/minute")
def get_incident(
    request: Request,
    incident_id: int = Path(..., ge=1, le=MAX_INCIDENT_ID, description="Incident id")
):
    try:
        incident = db.get_single_incident(incident_id)

        if not incident:
            raise HTTPException(status_code = 404, detail = "Incident not found")

        return incident

    except HTTPException:
        raise
    except Exception as e:
        raise backend_error(e, "Database error")

@app.get("/statistics")
@limiter.limit("100/minute")
def get_statistics(
    request: Request,
    hours: int = Query(24, ge=0, le=8760, description = "Time range in hours (0 for all-time, max 8760 = 1 year)")
):
    try:
        stats = db.get_stats(
            hours=hours
        )
        return stats
    except Exception as e:
        raise backend_error(e, "Database error")


@app.get("/search/ip/{ip_address}")
@limiter.limit("100/minute")
def search_by_ip(
    request: Request,
    ip_address: IPvAnyAddress = Path(..., description="IPv4 or IPv6 address"),
    limit: int = Query(100, ge=1, le=1000, description="Number of results (max 1000)")
):
    try:
        incidents = db.search_by_ip(str(ip_address), limit = limit)

        return {
            "ip_address": str(ip_address),
            "total_found": len(incidents),
            "incidents": incidents
        }
    except Exception as e:
        raise backend_error(e, "Database error")

@app.get("/recent")
@limiter.limit("100/minute")
def get_recent_incidents(
    request: Request,
    hours: int = Query(24, ge=1, le=168, description = "Number of hours to look back (max 168 = 1 week)"),
    limit: int = Query(100, ge=1, le=1000, description="Number of results (max 1000)")
):
    try:
        incidents = db.get_recent(hours = hours, limit = limit)

        return {
            "hours": hours,
            "total_found": len(incidents),
            "incidents": incidents
        }
    except Exception as e:
        raise backend_error(e, "Database error")

@app.post("/analyze/templates")
@limiter.limit("100/minute")
def extract_attack_patterns(
    request: Request,
    hours: int = Query(4, ge=1, le=168, description = "Hours to analyze"),
    log_type: Optional[LogType] = Query(None, description="Filter by log type (system/web)"),
    severity: Optional[Severity] = Query(None, description="Filter by severity (CRITICAL/HIGH/MEDIUM/LOW/INFO)"),
    anomaly_only: bool = Query(False, description="Extract only anomalous logs, if selected"),
    max_logs: int = Query(5000, ge=1, le=20000, description="Maximum incidents to feed the parser")
):
    """
    Extract templates for security incidents using the Drain3 parser

    **Purpose**: Identify attack patterns over time
    **Use case**: Dashboard button "Analyze Attack Patterns"

    **Example requests**:
    - POST /analyze/templates?hours=4
    - POST /analyze/templates?hours=24&severity=HIGH
    - POST /analyze/templates?hours=4&log_type=system
    """
    try:
        logs = db.get_incidents_by_timerange(
            hours = hours,
            log_type = log_type,
            severity = severity,
            anomaly_only = anomaly_only,
            max_rows = max_logs
        )
        if not logs:
            return {
                "message": "No security incidents found in specified time range",
                "total_logs_processed": 0,
                "total_templates": 0,
                "time_range_hours": hours,
                "filters": {
                    "log_type": log_type,
                    "severity": severity
                },
                "templates": []
            }
        results = drain_analyzer.extract_templates(logs)

        results["time_range_hours"] = hours
        results["filters"] = {
            "log_type": log_type,
            "severity": severity
        }
        results["anomaly_only"] = anomaly_only

        return results

    except Exception as e:
        raise backend_error(e, "Template extraction failed")

@app.on_event("shutdown")
async def shutdown_event():
    db.close()

# Run with: uvicorn main:app --host 0.0.0.0 --port 8000
