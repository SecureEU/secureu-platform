from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Query

from app.hits import hit_total
from app.opensearch_client import get_client

router = APIRouter(prefix="/http", tags=["http"])

# RFC 9110 methods plus the WebDAV set. Suricata stores the first token of a
# request line as http_method, so anything that is not really HTTP - port scans,
# RAT beacons, exploit payloads - lands in this field as raw bytes. Counting
# those is the security signal, but each individual byte sequence has a
# doc_count near 1 and so never enters a top-10 terms agg: the "Malformed /
# non-HTTP" slice has to come from a filter over the whole window, not from the
# tail of the top-10.
#
# This list is duplicated in frontend/components/sqs/charts/httpMethodBuckets.mjs,
# which still needs it to decide which *buckets* are malformed for the sample
# labels. Both must stay in step.
STANDARD_HTTP_METHODS = [
    "GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE", "CONNECT",
    "PROPFIND", "PROPPATCH", "MKCOL", "COPY", "MOVE", "LOCK", "UNLOCK",
]


@router.get("")
def get_http_logs(
    hours: int = Query(24, ge=1, le=720),
    size: int = Query(100, ge=1, le=1000),
    method: Optional[str] = Query(None, max_length=255),
    src_ip: Optional[str] = Query(None, max_length=255),
    hostname: Optional[str] = Query(None, max_length=255),
):
    client = get_client()
    now = datetime.now(timezone.utc)
    start_time = now - timedelta(hours=hours)

    must_clauses = [
        {"range": {"@timestamp": {"gte": start_time.isoformat(), "lte": now.isoformat()}}}
    ]

    if method:
        must_clauses.append({"term": {"http_method.keyword": method}})
    if src_ip:
        must_clauses.append({"term": {"src_ip.keyword": src_ip}})
    if hostname:
        must_clauses.append({"term": {"http_hostname.keyword": hostname}})

    query = {
        "size": size,
        "query": {"bool": {"must": must_clauses}},
        "sort": [{"@timestamp": {"order": "desc"}}],
    }

    response = client.search(index="mirai-http*", body=query)
    hits = response.get("hits", {}).get("hits", [])
    total, relation = hit_total(response, source="/http", capped_ok=True)

    return {
        "total": total,
        "total_relation": relation,
        "logs": [hit.get("_source", {}) for hit in hits],
    }


@router.get("/stats")
def get_http_stats(
    hours: int = Query(24, ge=1, le=720),
):
    client = get_client()
    now = datetime.now(timezone.utc)
    start_time = now - timedelta(hours=hours)

    query = {
        "size": 0,
        "track_total_hits": True,
        "query": {
            "range": {"@timestamp": {"gte": start_time.isoformat(), "lte": now.isoformat()}}
        },
        "aggs": {
            # Three stat cards count distinct values. Taking .length of these
            # top-10 terms aggs made "Unique Sources" read a permanent 10 and
            # contradict the real cardinality card of the same name on the
            # Overview and Alerts tabs.
            "unique_sources": {"cardinality": {"field": "src_ip.keyword"}},
            "unique_hostnames": {"cardinality": {"field": "http_hostname.keyword"}},
            "unique_user_agents": {"cardinality": {"field": "http_user_agent.keyword"}},
            # Counted over the whole window, not from the top-10 tail.
            "malformed_methods": {
                "filter": {
                    "bool": {
                        "must_not": [
                            {"terms": {"http_method.keyword": STANDARD_HTTP_METHODS}}
                        ]
                    }
                }
            },
            "by_method": {"terms": {"field": "http_method.keyword", "size": 10}},
            "by_hostname": {"terms": {"field": "http_hostname.keyword", "size": 10}},
            "by_user_agent": {"terms": {"field": "http_user_agent.keyword", "size": 10}},
            "top_src_ips": {"terms": {"field": "src_ip.keyword", "size": 10}},
            "top_dest_ips": {"terms": {"field": "dest_ip.keyword", "size": 10}},
            "over_time": {
                "date_histogram": {
                    "field": "@timestamp",
                    "fixed_interval": f"{max(1, hours // 24)}h",
                    "min_doc_count": 0,
                }
            },
        },
    }

    response = client.search(index="mirai-http*", body=query)
    aggs = response.get("aggregations", {})
    total, relation = hit_total(response, source="/http/stats")

    return {
        "total": total,
        "total_relation": relation,
        "unique_sources": aggs.get("unique_sources", {}).get("value", 0),
        "unique_hostnames": aggs.get("unique_hostnames", {}).get("value", 0),
        "unique_user_agents": aggs.get("unique_user_agents", {}).get("value", 0),
        "malformed_methods": aggs.get("malformed_methods", {}).get("doc_count", 0),
        "by_method": aggs.get("by_method", {}).get("buckets", []),
        "by_method_other": aggs.get("by_method", {}).get("sum_other_doc_count", 0),
        "by_hostname": aggs.get("by_hostname", {}).get("buckets", []),
        "by_user_agent": aggs.get("by_user_agent", {}).get("buckets", []),
        "top_src_ips": aggs.get("top_src_ips", {}).get("buckets", []),
        "top_dest_ips": aggs.get("top_dest_ips", {}).get("buckets", []),
        "over_time": aggs.get("over_time", {}).get("buckets", []),
    }
