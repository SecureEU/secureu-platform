from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Query

from app.hits import hit_total
from app.opensearch_client import get_client

router = APIRouter(prefix="/flows", tags=["flows"])


@router.get("/stats")
def get_flow_stats(
    hours: int = Query(24, ge=1, le=720),
):
    client = get_client()
    now = datetime.now(timezone.utc)
    start_time = now - timedelta(hours=hours)

    query = {
        "size": 0,
        "track_total_hits": True,
        "query": {
            "bool": {
                "must": [
                    {"range": {"@timestamp": {"gte": start_time.isoformat(), "lte": now.isoformat()}}},
                    {"term": {"event_type.keyword": "flow"}}
                ]
            }
        },
        "aggs": {
            # "Protocols" on the Network tab is a count of distinct application
            # protocols, not the length of a top-10 list.
            "unique_app_protos": {"cardinality": {"field": "app_proto.keyword"}},
            "by_proto": {"terms": {"field": "proto.keyword", "size": 10}},
            "by_app_proto": {"terms": {"field": "app_proto.keyword", "size": 10}},
            "by_dest_port": {"terms": {"field": "dest_port", "size": 15}},
            # Both tables render one column headed "Traffic", so both report the
            # same quantity: total bytes in both directions. Summing only
            # bytes_toserver for sources and only bytes_toclient for
            # destinations put two different measurements under one header.
            "top_src_ips": {
                "terms": {"field": "src_ip.keyword", "size": 10},
                "aggs": {
                    "bytes_toserver": {"sum": {"field": "flow.bytes_toserver"}},
                    "bytes_toclient": {"sum": {"field": "flow.bytes_toclient"}},
                }
            },
            "top_dest_ips": {
                "terms": {"field": "dest_ip.keyword", "size": 10},
                "aggs": {
                    "bytes_toserver": {"sum": {"field": "flow.bytes_toserver"}},
                    "bytes_toclient": {"sum": {"field": "flow.bytes_toclient"}},
                }
            },
            "total_bytes_toserver": {"sum": {"field": "flow.bytes_toserver"}},
            "total_bytes_toclient": {"sum": {"field": "flow.bytes_toclient"}},
            "total_pkts_toserver": {"sum": {"field": "flow.pkts_toserver"}},
            "total_pkts_toclient": {"sum": {"field": "flow.pkts_toclient"}},
            "by_state": {"terms": {"field": "flow.state.keyword", "size": 10}},
            "over_time": {
                "date_histogram": {
                    "field": "@timestamp",
                    "fixed_interval": f"{max(1, hours // 24)}h",
                    "min_doc_count": 0,
                },
                "aggs": {
                    "bytes_toserver": {"sum": {"field": "flow.bytes_toserver"}},
                    "bytes_toclient": {"sum": {"field": "flow.bytes_toclient"}},
                }
            },
        },
    }

    response = client.search(index="suricata-*", body=query)
    aggs = response.get("aggregations", {})

    def top_talkers(agg_name):
        """Top-N buckets with total traffic in both directions."""
        rows = []
        for bucket in aggs.get(agg_name, {}).get("buckets", []):
            to_server = bucket.get("bytes_toserver", {}).get("value", 0) or 0
            to_client = bucket.get("bytes_toclient", {}).get("value", 0) or 0
            rows.append({
                "key": bucket.get("key"),
                "doc_count": bucket.get("doc_count", 0),
                "bytes": to_server + to_client,
                "bytes_toserver": to_server,
                "bytes_toclient": to_client,
            })
        return rows

    top_src = top_talkers("top_src_ips")
    top_dest = top_talkers("top_dest_ips")

    total, relation = hit_total(response, source="/flows/stats")

    return {
        "total": total,
        "total_relation": relation,
        "unique_app_protos": aggs.get("unique_app_protos", {}).get("value", 0),
        "by_proto": aggs.get("by_proto", {}).get("buckets", []),
        "by_proto_other": aggs.get("by_proto", {}).get("sum_other_doc_count", 0),
        "by_app_proto": aggs.get("by_app_proto", {}).get("buckets", []),
        "by_app_proto_other": aggs.get("by_app_proto", {}).get("sum_other_doc_count", 0),
        "by_dest_port": aggs.get("by_dest_port", {}).get("buckets", []),
        "by_state": aggs.get("by_state", {}).get("buckets", []),
        "top_src_ips": top_src,
        "top_dest_ips": top_dest,
        "total_bytes_toserver": aggs.get("total_bytes_toserver", {}).get("value", 0),
        "total_bytes_toclient": aggs.get("total_bytes_toclient", {}).get("value", 0),
        "total_pkts_toserver": aggs.get("total_pkts_toserver", {}).get("value", 0),
        "total_pkts_toclient": aggs.get("total_pkts_toclient", {}).get("value", 0),
        "over_time": aggs.get("over_time", {}).get("buckets", []),
    }
