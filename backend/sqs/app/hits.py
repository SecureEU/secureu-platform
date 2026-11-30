"""Helpers for reading the match count out of an OpenSearch response.

OpenSearch stops counting matching documents at 10,000 unless the query asks it
not to, and says so by setting `hits.total.relation` to "gte" instead of "eq".
Reading `hits.total.value` and throwing the relation away turns "at least
10,000" into "exactly 10,000", which is how every total on the dashboard came to
flatline at that number.

Two things fix it, and both are applied:

* Every query behind a stat card sets `track_total_hits`. Those queries already
  run a terms/cardinality/sum aggregation, so their collectors visit every
  document matching the range filter anyway; the cap only short-circuits the
  separate hit counter. An exact total is therefore one increment per document
  that is already being iterated - far cheaper than it looks, and cheaper than
  teaching every card to explain itself.
* The relation is returned alongside the value regardless. If a query ever ends
  up without the flag, the UI renders "10,000+" rather than a confident wrong
  number.
"""

import logging

logger = logging.getLogger("sqs.api")


def hit_total(response, *, source: str = "query", capped_ok: bool = False):
    """Return (value, relation) for `hits.total`.

    `relation` is "eq" when the count is exact and "gte" when OpenSearch gave up
    at the cap. A missing `total` is reported as an exact 0, which is both what
    an empty result set looks like and what the previous `.get("value", 0)` did.

    `capped_ok` marks the endpoints that leave the cap on deliberately - the ones
    returning a page of documents, where counting a whole index exactly to label
    one page is not worth it. Those must not log a warning every request once
    their index passes 10,000, or the warning stops meaning anything on the
    queries where it does matter.
    """
    total = (response or {}).get("hits", {}).get("total", {})

    if isinstance(total, int):
        # Pre-7.x style bare integer; always an exact count.
        return total, "eq"

    value = total.get("value", 0)
    relation = total.get("relation", "eq")

    if relation != "eq" and not capped_ok:
        # Not fatal - the caller still reports the relation and the UI renders
        # "10,000+" - but it means a query lost its track_total_hits and the
        # number shown is a floor, so leave a trace.
        logger.warning(
            "%s returned a capped hit total (value=%s relation=%s); "
            "the query is missing track_total_hits",
            source, value, relation,
        )

    return value, relation
