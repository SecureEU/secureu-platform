"""Every total behind a stat card must be exact, not the 10,000 cap.

OpenSearch stops counting at 10,000 and flags it with relation "gte". These
tests feed exactly that response to each endpoint and assert two things: the
query asked for an exact count (track_total_hits), and the relation reaches the
client either way so the UI can render "10,000+" instead of a wrong 10,000.
"""

import pytest

from app.routers import alerts, dashboard, ddos, et_alerts, flows, http_logs
from conftest import make_response

# (module, path, json pointer to the total) for everything a stat card reads.
STATS_ENDPOINTS = [
    (alerts, "/alerts/stats", ("total",)),
    (ddos, "/ddos/stats", ("total",)),
    (http_logs, "/http/stats", ("total",)),
    (flows, "/flows/stats", ("total",)),
    (et_alerts, "/et-alerts/stats", ("total",)),
]


def dig(payload, path):
    for key in path:
        payload = payload[key]
    return payload


@pytest.mark.parametrize("module, path, pointer", STATS_ENDPOINTS)
def test_stats_query_asks_for_an_exact_total(module, path, pointer, client_factory, api):
    fake = client_factory(module, response=make_response(total=10000, relation="gte"))

    api.get(path)

    assert fake.body.get("track_total_hits") is True, (
        f"{path} does not set track_total_hits, so its total silently stops at 10,000"
    )


@pytest.mark.parametrize("module, path, pointer", STATS_ENDPOINTS)
def test_stats_reports_a_capped_total_as_capped(module, path, pointer, client_factory, api):
    """Belt and braces: if the flag is ever lost, the UI must still be honest."""
    client_factory(module, response=make_response(total=10000, relation="gte"))

    payload = api.get(path).json()

    assert dig(payload, pointer) == 10000
    assert payload["total_relation"] == "gte"


@pytest.mark.parametrize("module, path, pointer", STATS_ENDPOINTS)
def test_stats_reports_an_exact_total_as_exact(module, path, pointer, client_factory, api):
    client_factory(module, response=make_response(total=24531, relation="eq"))

    payload = api.get(path).json()

    assert dig(payload, pointer) == 24531
    assert payload["total_relation"] == "eq"


def test_dashboard_summary_totals_are_exact(client_factory, api):
    """Three indices, two searches and a _count, all of them uncapped."""
    fake = client_factory(
        dashboard,
        response=make_response(total=57000, relation="eq"),
        count=31337,
    )

    payload = api.get("/dashboard/summary").json()

    for search in fake.searches:
        assert search["body"].get("track_total_hits") is True

    assert payload["alerts"]["total"] == 57000
    assert payload["alerts"]["total_relation"] == "eq"
    assert payload["ddos"]["total"] == 57000
    # The HTTP card has no aggregations, so it uses _count, which has no cap.
    assert payload["http"]["total"] == 31337
    assert payload["http"]["total_relation"] == "eq"
    assert fake.counts and fake.counts[0]["index"] == "mirai-http*"


def test_document_list_endpoints_report_the_relation(client_factory, api):
    """These page through documents, so the cap stays on - but it is declared."""
    for module, path in ((alerts, "/alerts"), (ddos, "/ddos"), (http_logs, "/http")):
        client_factory(module, response=make_response(total=10000, relation="gte"))
        payload = api.get(path).json()
        assert payload["total"] == 10000
        assert payload["total_relation"] == "gte", f"{path} drops the relation"
