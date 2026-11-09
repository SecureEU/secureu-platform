from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Query

from app.hits import hit_total
from app.opensearch_client import get_client

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary")
def get_dashboard_summary(
    hours: int = Query(24, ge=1, le=720),
):
    client = get_client()
    now = datetime.now(timezone.utc)
    start_time = now - timedelta(hours=hours)

    time_filter = {
        "range": {"@timestamp": {"gte": start_time.isoformat(), "lte": now.isoformat()}}
    }

    alerts_query = {
        "size": 0,
        # The aggregations below already visit every matching document, so an
        # exact hit count costs one increment per doc instead of stopping at
        # 10,000 and reporting that cap as the total.
        "track_total_hits": True,
        "query": time_filter,
        "aggs": {
            "critical": {"filter": {"term": {"alert_severity": 1}}},
            "high": {"filter": {"term": {"alert_severity": 2}}},
            "medium": {"filter": {"term": {"alert_severity": 3}}},
            "unique_src_ips": {"cardinality": {"field": "src_ip.keyword"}},
            "unique_dest_ips": {"cardinality": {"field": "dest_ip.keyword"}},
        },
    }

    ddos_query = {
        "size": 0,
        "track_total_hits": True,
        "query": time_filter,
        "aggs": {
            "critical": {"filter": {"term": {"severity_level.keyword": "critical"}}},
            "total_bytes": {"sum": {"field": "flow.bytes_toserver"}},
            "total_packets": {"sum": {"field": "flow.pkts_toserver"}},
        },
    }

    alerts_resp = client.search(index="mirai-alerts*", body=alerts_query)
    ddos_resp = client.search(index="mirai-ddos*", body=ddos_query)

    # Nothing on this card but the number itself, and _count has no 10,000 cap
    # and fetches no documents, so it is both exact and cheaper than a search.
    http_total = client.count(index="mirai-http*", body={"query": time_filter}).get("count", 0)

    alerts_aggs = alerts_resp.get("aggregations", {})
    ddos_aggs = ddos_resp.get("aggregations", {})

    alerts_total, alerts_relation = hit_total(alerts_resp, source="/dashboard/summary alerts")
    ddos_total, ddos_relation = hit_total(ddos_resp, source="/dashboard/summary ddos")

    return {
        "alerts": {
            "total": alerts_total,
            "total_relation": alerts_relation,
            "critical": alerts_aggs.get("critical", {}).get("doc_count", 0),
            "high": alerts_aggs.get("high", {}).get("doc_count", 0),
            "medium": alerts_aggs.get("medium", {}).get("doc_count", 0),
            "unique_sources": alerts_aggs.get("unique_src_ips", {}).get("value", 0),
            "unique_targets": alerts_aggs.get("unique_dest_ips", {}).get("value", 0),
        },
        "ddos": {
            "total": ddos_total,
            "total_relation": ddos_relation,
            "critical": ddos_aggs.get("critical", {}).get("doc_count", 0),
            "total_bytes": ddos_aggs.get("total_bytes", {}).get("value", 0),
            "total_packets": ddos_aggs.get("total_packets", {}).get("value", 0),
        },
        "http": {
            "total": http_total,
            "total_relation": "eq",
        },
        "time_range": {"start": start_time.isoformat(), "end": now.isoformat(), "hours": hours},
    }


@router.get("/timeline")
def get_timeline(
    hours: int = Query(24, ge=1, le=720),
):
    client = get_client()
    now = datetime.now(timezone.utc)
    start_time = now - timedelta(hours=hours)

    interval = f"{max(1, hours // 24)}h"

    time_filter = {
        "range": {"@timestamp": {"gte": start_time.isoformat(), "lte": now.isoformat()}}
    }

    base_query = {
        "size": 0,
        "query": time_filter,
        "aggs": {
            "over_time": {
                "date_histogram": {
                    "field": "@timestamp",
                    "fixed_interval": interval,
                    "min_doc_count": 0,
                    "extended_bounds": {
                        "min": start_time.isoformat(),
                        "max": now.isoformat(),
                    },
                }
            }
        },
    }

    alerts_resp = client.search(index="mirai-alerts*", body=base_query)
    ddos_resp = client.search(index="mirai-ddos*", body=base_query)
    http_resp = client.search(index="mirai-http*", body=base_query)

    return {
        "alerts": alerts_resp.get("aggregations", {}).get("over_time", {}).get("buckets", []),
        "ddos": ddos_resp.get("aggregations", {}).get("over_time", {}).get("buckets", []),
        "http": http_resp.get("aggregations", {}).get("over_time", {}).get("buckets", []),
        "interval": interval,
    }


@router.get("/recent-alerts")
def get_recent_alerts(
    hours: int = Query(24, ge=1, le=720),
    size: int = Query(20, ge=1, le=100),
):
    client = get_client()
    now = datetime.now(timezone.utc)
    start_time = now - timedelta(hours=hours)

    # match_all ignored the dashboard's time-range selector entirely: picking
    # "1h" showed "Total Alerts: 0" above rows from days ago.
    query = {
        "size": size,
        "query": {
            "bool": {
                "must": [
                    {"range": {"@timestamp": {"gte": start_time.isoformat(), "lte": now.isoformat()}}}
                ]
            }
        },
        "sort": [{"@timestamp": {"order": "desc"}}],
        "_source": [
            "@timestamp",
            "alert_signature",
            "alert_severity",
            "alert_category",
            "src_ip",
            "dest_ip",
            "mirai_stage",
            "proto",
        ],
    }

    response = client.search(index="mirai-alerts*", body=query)
    hits = response.get("hits", {}).get("hits", [])

    return {"alerts": [hit.get("_source", {}) for hit in hits]}


@router.get("/top-attackers")
def get_top_attackers(
    hours: int = Query(24, ge=1, le=720),
    size: int = Query(10, ge=1, le=50),
):
    client = get_client()
    now = datetime.now(timezone.utc)
    start_time = now - timedelta(hours=hours)

    query = {
        "size": 0,
        "query": {
            "range": {"@timestamp": {"gte": start_time.isoformat(), "lte": now.isoformat()}}
        },
        "aggs": {
            "top_sources": {
                "terms": {"field": "src_ip.keyword", "size": size},
                "aggs": {
                    "signatures": {"terms": {"field": "alert_signature.keyword", "size": 5}},
                    "targets": {"cardinality": {"field": "dest_ip.keyword"}},
                },
            }
        },
    }

    response = client.search(index="mirai-alerts*", body=query)
    buckets = response.get("aggregations", {}).get("top_sources", {}).get("buckets", [])

    return {
        "attackers": [
            {
                "ip": b.get("key"),
                "count": b.get("doc_count", 0),
                "unique_targets": b.get("targets", {}).get("value", 0),
                "top_signatures": [
                    s.get("key") for s in b.get("signatures", {}).get("buckets", [])
                ],
            }
            for b in buckets
        ]
    }
