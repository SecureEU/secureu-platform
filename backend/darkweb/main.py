import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
import uvicorn
import platform_auth
from app.darkweb_search_service import (  # Importing search function from api.py
    EnginesUnavailable,
    SearchIncomplete,
    search_keyword,
    start_tor,
)

logger = logging.getLogger("darkweb")

# A single search forks a multiprocessing pool and talks to Tor for minutes, so
# only a few may be in flight at once. Extra callers get 429 instead of forking
# the container to death.
MAX_CONCURRENT_SEARCHES = int(os.environ.get("DARKWEB_MAX_CONCURRENT_SEARCHES", "2"))
_search_slots = threading.BoundedSemaphore(MAX_CONCURRENT_SEARCHES)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Bootstrap Tor while the container starts, not on the first user request."""
    threading.Thread(target=start_tor, name="tor-bootstrap", daemon=True).start()
    yield


# Default-deny every route. Passed to the constructor, not appended later:
# FastAPI copies router-level dependencies into each route as it is registered.
#
# /search is admin-only. It is the product's whole function, so normal-user was
# arguable - but it drives Tor for minutes, forks a multiprocessing pool and
# fetches from remote engines, which is exactly the contract's "starts a scan ... or
# triggers an outbound fetch" clause, and it is the same property that makes
# sslchecker's POST /api/scan admin. Two services must not read one clause two
# ways. To make dark web search available to every logged-in user, delete the
# admin_paths argument below - nothing else changes.
#
# Nothing is exempt: this service has no health endpoint, and start.sh waits on
# the TCP port rather than polling HTTP.
#
# Reads JWT_SECRET at import, so uvicorn fails to start without it.
_auth = platform_auth.fastapi_dependency(
    "darkweb", admin_paths=("/search",)
)

app = FastAPI(
    lifespan=lifespan,
    dependencies=[_auth],
    # app-level dependencies do not cover these - verified, they answer 200
    # without a token - so leaving them on publishes the endpoint map.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
platform_auth.install_fastapi_errors(app)

app.add_middleware(
    CORSMiddleware,
    # Explicit origins, never "*". This used to be "*" paired with
    # allow_credentials=True, which a browser is required to refuse for
    # credentialed requests but which still handed any page the operator
    # visited a readable response to an uncredentialed one.
    # DASHBOARD_ORIGIN comes from start.sh.
    allow_origins=platform_auth.dashboard_origins(),
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning"],
)
# GET to post POST request
@app.get("/search")
def search(
    keyword: str = Query(default="bannerbuzz.com", min_length=1, max_length=256, description="Enter the keyword to search"),
    engines: Optional[List[str]] = Query(default=["clone_systems_engine"], description="List of search engines to include"),
    exclude: Optional[List[str]] = Query(default=None, description="List of search engines to exclude"),
    mp_units: int = Query(default=2, ge=1, le=8, description="Number of multiprocessing units"),
    proxy: str = Query(default="localhost:9050", max_length=64, description="Tor proxy (default: localhost:9050), loopback only"),
    limit: int = Query(default=3, ge=1, le=20, description="Set a max number of pages per engine to load"),
    continuous_write: bool = Query(default=False, description="Deprecated, accepted but ignored")
):
    """
    Controller function that calls the `search_keyword` function from api.py
    and returns the result.
    """
    if not _search_slots.acquire(blocking=False):
        raise HTTPException(
            status_code=429,
            detail="Too many dark web searches in progress. Please retry later.",
        )
    try:
        result = search_keyword(
            keyword=keyword,
            engines=engines,
            exclude=exclude,
            mp_units=mp_units,
            proxy=proxy,
            limit=limit,
            continuous_write=continuous_write
        )
        return result  # Return the response from darkweb_search_service
    except EnginesUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except SearchIncomplete as e:
        # 503, not 200-with-[]: the engines answered but the search did not
        # finish, so we do not know whether the keyword leaked.
        logger.warning("Dark web search incomplete for keyword %r: %s", keyword, e)
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        # InvalidSearchRequest and the engine selection errors are both ValueErrors
        # raised for the caller, so their message is safe to echo back.
        logger.info("Rejected dark web search: %s", e)
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        # Never leak internals (stack traces, attribute errors, file paths) to clients.
        logger.exception("Dark web search failed for keyword %r", keyword)
        raise HTTPException(status_code=500, detail="Internal server error")
    finally:
        _search_slots.release()

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
