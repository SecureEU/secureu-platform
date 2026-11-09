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
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app)
