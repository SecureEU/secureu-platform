"""Shared fixtures for the SQS API tests.

Run from backend/sqs:

    cd backend/sqs && python3 -m pytest tests/

No OpenSearch is involved. `app.opensearch_client` builds its client at import
time but does not connect, so every test swaps `get_client` in the router module
under test for a recorder that returns a canned response and keeps the query
body it was handed - which is the thing most of these assertions are about.
"""

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SQS_ROOT = os.path.dirname(HERE)
if SQS_ROOT not in sys.path:
    sys.path.insert(0, SQS_ROOT)

# backend/_shared holds the canonical platform_auth.py and the auth test
# helpers. Test-only: not inside any image, but these tests run from the
# repository, where it exists.
SHARED_ROOT = os.path.join(os.path.dirname(SQS_ROOT), "_shared")
if SHARED_ROOT not in sys.path:
    sys.path.insert(0, SHARED_ROOT)

import auth_test_helpers  # noqa: E402

# app.main reads JWT_SECRET at import and refuses to build the app without it.
os.environ.setdefault("JWT_SECRET", auth_test_helpers.SECRET)
os.environ.setdefault("AUTH_ENFORCED", "true")
os.environ.setdefault("DASHBOARD_ORIGIN", "http://dashboard.test:3000")


class FakeClient:
    """Stands in for an OpenSearch client and records what it was asked."""

    def __init__(self, response=None, count=0):
        self._response = response if response is not None else {}
        self._count = count
        self.searches = []
        self.counts = []

    def search(self, index=None, body=None):
        self.searches.append({"index": index, "body": body})
        if callable(self._response):
            return self._response(index, body)
        return self._response

    def count(self, index=None, body=None):
        self.counts.append({"index": index, "body": body})
        return {"count": self._count}

    @property
    def body(self):
        """The body of the only search, for the single-query endpoints."""
        assert len(self.searches) == 1, f"expected one search, got {len(self.searches)}"
        return self.searches[0]["body"]


def make_response(total=0, relation="eq", aggregations=None, hits=None):
    """A minimal OpenSearch search response."""
    return {
        "hits": {
            "total": {"value": total, "relation": relation},
            "hits": hits or [],
        },
        "aggregations": aggregations or {},
    }


def terms_agg(buckets, sum_other_doc_count=0):
    return {"buckets": buckets, "sum_other_doc_count": sum_other_doc_count}


@pytest.fixture
def client_factory(monkeypatch):
    """Install a FakeClient into one router module and hand it back."""

    def install(module, response=None, count=0):
        fake = FakeClient(response=response, count=count)
        monkeypatch.setattr(module, "get_client", lambda: fake)
        return fake

    return install


@pytest.fixture
def api():
    """Authenticated by default.

    Every route needs a token now, and none of them is admin-gated, so the
    default client carries a normal-user token rather than making each of the
    existing tests grow a headers= argument. test_auth.py builds its own
    unauthenticated client for the refusals.
    """
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app, headers=auth_test_helpers.user_headers())


@pytest.fixture
def anonymous_api():
    """No Authorization header at all."""
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app)
