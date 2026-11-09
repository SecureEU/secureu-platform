"""Every panel must answer for the window the cards are counted over.

`/dashboard/recent-alerts` was `{"match_all": {}}` and `/et-alerts/recent` had no
range clause at all, so selecting "1h" produced "Total Alerts: 0" above thirty
rows from days ago.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.routers import dashboard, et_alerts
from conftest import make_response


def timestamp_range(body):
    """The @timestamp range clause of a query, wherever it is nested."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            if "range" in node and "@timestamp" in node.get("range", {}):
                found.append(node["range"]["@timestamp"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(body)
    return found


@pytest.mark.parametrize("module, path", [
    (dashboard, "/dashboard/recent-alerts"),
    (et_alerts, "/et-alerts/recent"),
])
def test_recent_tables_filter_by_time(module, path, client_factory, api):
    fake = client_factory(module, response=make_response())

    assert api.get(f"{path}?hours=1&size=30").status_code == 200

    ranges = timestamp_range(fake.body["query"])
    assert ranges, f"{path} does not filter on @timestamp, so it ignores the selector"

    gte = datetime.fromisoformat(ranges[0]["gte"])
    lte = datetime.fromisoformat(ranges[0]["lte"])
    window = lte - gte
    assert timedelta(minutes=59) < window < timedelta(minutes=61), window


@pytest.mark.parametrize("module, path", [
    (dashboard, "/dashboard/recent-alerts"),
    (et_alerts, "/et-alerts/recent"),
])
def test_recent_tables_honour_a_wider_window(module, path, client_factory, api):
    fake = client_factory(module, response=make_response())

    api.get(f"{path}?hours=168")

    ranges = timestamp_range(fake.body["query"])
    window = datetime.fromisoformat(ranges[0]["lte"]) - datetime.fromisoformat(ranges[0]["gte"])
    assert timedelta(hours=167) < window < timedelta(hours=169), window


@pytest.mark.parametrize("module, path", [
    (dashboard, "/dashboard/recent-alerts"),
    (et_alerts, "/et-alerts/recent"),
])
def test_recent_tables_are_never_match_all(module, path, client_factory, api):
    fake = client_factory(module, response=make_response())

    api.get(path)

    assert "match_all" not in str(fake.body["query"])


@pytest.mark.parametrize("module, path", [
    (dashboard, "/dashboard/recent-alerts"),
    (et_alerts, "/et-alerts/recent"),
])
def test_hours_stays_inside_its_bounds(module, path, client_factory, api):
    client_factory(module, response=make_response())

    assert api.get(f"{path}?hours=0").status_code == 422
    assert api.get(f"{path}?hours=721").status_code == 422
