"""The 10,000 cap, read straight off an OpenSearch response."""

import logging

from app.hits import hit_total


def test_exact_total_is_reported_as_exact():
    assert hit_total({"hits": {"total": {"value": 42, "relation": "eq"}}}) == (42, "eq")


def test_capped_total_keeps_its_relation():
    """The defect: value 10000 / relation gte became "exactly 10,000"."""
    response = {"hits": {"total": {"value": 10000, "relation": "gte"}}}
    assert hit_total(response) == (10000, "gte")


def test_capped_total_is_logged(caplog):
    with caplog.at_level(logging.WARNING, logger="sqs.api"):
        hit_total({"hits": {"total": {"value": 10000, "relation": "gte"}}}, source="/x")
    assert "track_total_hits" in caplog.text
    assert "/x" in caplog.text


def test_exact_total_is_not_logged(caplog):
    with caplog.at_level(logging.WARNING, logger="sqs.api"):
        hit_total({"hits": {"total": {"value": 10000, "relation": "eq"}}})
    assert caplog.text == ""


def test_deliberately_capped_endpoints_do_not_warn(caplog):
    """The document-list endpoints keep the cap on by design, so warning on
    every request once the index passes 10,000 would train people to ignore the
    warning on the queries where it is a real defect."""
    with caplog.at_level(logging.WARNING, logger="sqs.api"):
        value, relation = hit_total(
            {"hits": {"total": {"value": 10000, "relation": "gte"}}},
            source="/alerts", capped_ok=True,
        )
    assert (value, relation) == (10000, "gte")
    assert caplog.text == ""


def test_bare_integer_total_is_exact():
    """Pre-7.x responses put a plain int here and were never capped."""
    assert hit_total({"hits": {"total": 7}}) == (7, "eq")


def test_missing_total_is_an_exact_zero():
    assert hit_total({}) == (0, "eq")
    assert hit_total({"hits": {}}) == (0, "eq")
    assert hit_total(None) == (0, "eq")


def test_total_without_relation_is_treated_as_exact():
    assert hit_total({"hits": {"total": {"value": 5}}}) == (5, "eq")
