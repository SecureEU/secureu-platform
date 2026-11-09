"""A count of distinct values must not be the length of a top-N list.

Nine stat cards read `?.length` of a terms aggregation whose size is fixed
backend-side, so they saturate at that size: "Unique Sources" on the HTTP tab
read a permanent 10 while the identically named card on Overview and Alerts
showed a real cardinality. These tests pin the cardinality aggregations that
replaced them, and the sum_other_doc_count the pie charts need in order to add
up.
"""

import pytest

from app.routers import alerts, ddos, et_alerts, flows, http_logs
from conftest import make_response, terms_agg

# A top-N terms agg saturated at its size, with far more documents outside it.
SATURATED = terms_agg(
    [{"key": f"v{i}", "doc_count": 100} for i in range(10)],
    sum_other_doc_count=8400,
)

# (module, path, response aggregations, response key, expected value)
CARDINALITY_CARDS = [
    (alerts, "/alerts/stats", {"unique_categories": {"value": 37}},
     "unique_categories", 37),
    (ddos, "/ddos/stats", {"unique_signatures": {"value": 142}},
     "unique_signatures", 142),
    (http_logs, "/http/stats", {"unique_sources": {"value": 4821}},
     "unique_sources", 4821),
    (http_logs, "/http/stats", {"unique_hostnames": {"value": 311}},
     "unique_hostnames", 311),
    (http_logs, "/http/stats", {"unique_user_agents": {"value": 96}},
     "unique_user_agents", 96),
    (et_alerts, "/et-alerts/stats", {"unique_categories": {"value": 18}},
     "unique_categories", 18),
    (et_alerts, "/et-alerts/stats", {"unique_signatures": {"value": 2204}},
     "unique_signatures", 2204),
    (et_alerts, "/et-alerts/stats", {"unique_protos": {"value": 6}},
     "unique_protos", 6),
    (flows, "/flows/stats", {"unique_app_protos": {"value": 23}},
     "unique_app_protos", 23),
]


@pytest.mark.parametrize("module, path, aggs, key, expected", CARDINALITY_CARDS)
def test_distinct_count_comes_from_a_cardinality_agg(
    module, path, aggs, key, expected, client_factory, api
):
    fake = client_factory(module, response=make_response(aggregations=aggs))

    payload = api.get(path).json()

    # The query asks for a real distinct count...
    agg_name = key
    requested = fake.body["aggs"]
    assert agg_name in requested, f"{path} has no {agg_name} aggregation"
    assert "cardinality" in requested[agg_name], (
        f"{path}:{agg_name} is not a cardinality agg, so it cannot count distinct values"
    )
    # ...and reports it unchanged.
    assert payload[key] == expected


@pytest.mark.parametrize("module, path, aggs, key, expected", CARDINALITY_CARDS)
def test_distinct_count_exceeds_the_top_n_list_it_replaced(
    module, path, aggs, key, expected, client_factory, api
):
    """The regression this guards: a count capped at the terms agg's size."""
    if expected <= 10:
        pytest.skip("value is below the old cap, so it cannot demonstrate the defect")

    client_factory(module, response=make_response(aggregations=aggs))
    payload = api.get(path).json()

    assert payload[key] > 10


def test_terms_aggs_are_kept_for_the_charts(client_factory, api):
    """Cardinality is additive: the top-N lists the tables render still ship."""
    client_factory(http_logs, response=make_response(aggregations={
        "by_method": SATURATED,
        "by_hostname": SATURATED,
        "unique_sources": {"value": 4821},
    }))

    payload = api.get("/http/stats").json()

    assert len(payload["by_method"]) == 10
    assert len(payload["by_hostname"]) == 10


@pytest.mark.parametrize("module, path, agg_name, key", [
    (alerts, "/alerts/stats", "by_protocol", "by_protocol_other"),
    (flows, "/flows/stats", "by_proto", "by_proto_other"),
    (flows, "/flows/stats", "by_app_proto", "by_app_proto_other"),
    (http_logs, "/http/stats", "by_method", "by_method_other"),
])
def test_pie_charts_get_the_real_remainder(module, path, agg_name, key, client_factory, api):
    """Without sum_other_doc_count an "Other" slice is only ranks 6-10."""
    client_factory(module, response=make_response(aggregations={agg_name: SATURATED}))

    payload = api.get(path).json()

    assert payload[key] == 8400


def test_malformed_http_methods_are_counted_over_the_whole_window(client_factory, api):
    """Garbage methods have doc_count ~1 and never enter a top-10 terms agg."""
    fake = client_factory(http_logs, response=make_response(aggregations={
        "by_method": terms_agg([{"key": "GET", "doc_count": 900}], sum_other_doc_count=5000),
        "malformed_methods": {"doc_count": 4900},
    }))

    payload = api.get("/http/stats").json()

    agg = fake.body["aggs"]["malformed_methods"]
    assert "filter" in agg, "malformed methods must be a filter over the window"
    excluded = agg["filter"]["bool"]["must_not"][0]["terms"]["http_method.keyword"]
    assert "GET" in excluded and "PROPFIND" in excluded
    assert payload["malformed_methods"] == 4900


def test_top_talkers_traffic_is_the_same_measurement_in_both_tables(client_factory, api):
    """One column headed "Traffic" must not be toserver here and toclient there."""
    bucket = {
        "key": "10.0.0.1",
        "doc_count": 5,
        "bytes_toserver": {"value": 1000},
        "bytes_toclient": {"value": 250},
    }
    client_factory(flows, response=make_response(aggregations={
        "top_src_ips": {"buckets": [bucket]},
        "top_dest_ips": {"buckets": [bucket]},
    }))

    payload = api.get("/flows/stats").json()

    assert payload["top_src_ips"][0]["bytes"] == 1250
    assert payload["top_dest_ips"][0]["bytes"] == 1250
    assert payload["top_src_ips"][0]["bytes"] == payload["top_dest_ips"][0]["bytes"]


def test_attack_target_is_gone(client_factory, api):
    """Nothing in Suricata's output identifies a target's role; see the report."""
    fake = client_factory(ddos, response=make_response())

    payload = api.get("/ddos/stats").json()

    assert "by_attack_target" not in fake.body["aggs"]
    assert "by_attack_target" not in payload
