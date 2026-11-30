"""The reader must hand the dashboard the keys the dashboard reads.

filebeat.yml sets `fields_under_root: false`, so log_type and source_host live
under `fields`. The reader filtered on the nested paths correctly but returned
the document verbatim, while RedFlagsDashboard.js read log.source_host,
log.log_type, log.file_path and log.timestamp at the root. Every one of those
was undefined, which is why the Source Host dropdown offered only "All Hosts",
expanded rows showed blank badges and a blank timestamp, and Export JSON emitted
nothing but the message - while typing a host into the filter still worked,
because only the frontend was reading the wrong level.
"""

import pytest

from conftest import REAL_DOCUMENT, document
from raw_log_reader import RawLogReader, normalize_log

# The root keys RedFlagsDashboard.js reads off each log.
DASHBOARD_KEYS = ("message", "log_type", "source_host", "file_path", "timestamp")


def test_normalize_flattens_a_real_filebeat_document():
    flat = normalize_log(REAL_DOCUMENT)

    assert flat["log_type"] == "system"
    assert flat["source_host"] == "dtm-suricata"
    assert flat["file_path"] == "/suricata_logs/eve.json"
    assert flat["timestamp"] == "2026-07-02T11:09:05.934Z"


def test_normalize_keeps_the_original_document():
    """Additive: other consumers of /raw-logs/recent keep what they had."""
    flat = normalize_log(REAL_DOCUMENT)

    assert flat["fields"] == REAL_DOCUMENT["fields"]
    assert flat["log"] == REAL_DOCUMENT["log"]
    assert flat["message"] == REAL_DOCUMENT["message"]


def test_normalize_does_not_overwrite_root_values():
    """If filebeat is ever set to fields_under_root, the root wins."""
    log = dict(REAL_DOCUMENT, log_type="web", source_host="already-set")

    flat = normalize_log(log)

    assert flat["log_type"] == "web"
    assert flat["source_host"] == "already-set"


@pytest.mark.parametrize("log", [{}, {"fields": {}}, {"fields": None}, {"log": None}, {"log": {}}])
def test_normalize_survives_incomplete_documents(log):
    flat = normalize_log(log)
    assert flat.get("source_host") is None
    assert flat.get("file_path") is None


def test_normalize_passes_through_non_dicts():
    assert normalize_log("not a document") == "not a document"
    assert normalize_log(None) is None


def test_recent_logs_carry_every_key_the_dashboard_reads(reader_for):
    reader = reader_for([
        document(source_host="test-system", message="a"),
        document(source_host="test-apache", log_type="web", message="b"),
    ])

    result = reader.get_recent_logs(n=10)

    assert result["total_returned"] == 2
    for log in result["logs"]:
        for key in DASHBOARD_KEYS:
            assert log.get(key) is not None, f"{key} is missing, so the UI renders a blank"


def test_host_dropdown_populates(reader_for):
    """The exact expression RedFlagsDashboard.js uses to build availableHosts."""
    reader = reader_for([
        document(source_host="test-system"),
        document(source_host="test-apache", log_type="web"),
        document(source_host="test-system"),
    ])

    logs = reader.get_recent_logs(n=10)["logs"]

    hosts = sorted({log.get("source_host") for log in logs if log.get("source_host")})
    assert hosts == ["test-apache", "test-system"]


def test_export_json_is_not_just_the_message(reader_for):
    """Export JSON maps exactly these four keys."""
    reader = reader_for([document(source_host="test-system")])

    log = reader.get_recent_logs(n=10)["logs"][0]
    exported = {
        "Message": log.get("message"),
        "Log type": log.get("log_type"),
        "Source Host": log.get("source_host"),
        "Collection time": log.get("timestamp"),
    }

    assert all(value is not None for value in exported.values()), exported


def test_filtering_still_uses_the_nested_fields(reader_for):
    """The filter worked before this change and must keep working."""
    reader = reader_for([
        document(source_host="test-system", log_type="system"),
        document(source_host="test-apache", log_type="web"),
    ])

    by_host = reader.get_recent_logs(n=10, source_host="test-apache")
    assert by_host["total_returned"] == 1
    assert by_host["logs"][0]["source_host"] == "test-apache"

    by_type = reader.get_recent_logs(n=10, log_type="system")
    assert by_type["total_returned"] == 1
    assert by_type["logs"][0]["log_type"] == "system"


def test_filter_and_normalized_keys_agree(reader_for):
    """A host typed into the filter must be one the dropdown could offer."""
    reader = reader_for([document(source_host="dtm-suricata")])

    offered = {log["source_host"] for log in reader.get_recent_logs(n=10)["logs"]}
    for host in offered:
        assert reader.get_recent_logs(n=10, source_host=host)["total_returned"] == 1


def test_n_caps_the_number_returned(reader_for):
    reader = reader_for([document(message=str(i)) for i in range(50)])

    assert reader.get_recent_logs(n=5)["total_returned"] == 5


def test_no_log_files_is_reported_not_guessed(tmp_path):
    reader = RawLogReader(str(tmp_path))

    result = reader.get_recent_logs(n=10)

    assert result["total_returned"] == 0
    assert result["logs"] == []
    assert result["source_file"] is None


def test_malformed_lines_are_skipped_not_fatal(log_dir):
    target = log_dir / "aggregated.ndjson"
    target.write_text(
        '{"@timestamp":"t","message":"good","fields":{"log_type":"system","source_host":"h"}}\n'
        "{not json at all\n"
        "\n"
        '{"@timestamp":"t","message":"also good","fields":{"log_type":"web","source_host":"h"}}\n'
    )
    reader = RawLogReader(str(log_dir))

    result = reader.get_recent_logs(n=10)

    assert result["total_returned"] == 2
    assert [log["message"] for log in result["logs"]] == ["good", "also good"]


def test_latest_file_is_chosen_by_mtime(log_dir):
    import os
    import time

    older = log_dir / "aggregated-1.ndjson"
    newer = log_dir / "aggregated-2.ndjson"
    older.write_text('{"message":"old","fields":{"source_host":"old-host"}}\n')
    newer.write_text('{"message":"new","fields":{"source_host":"new-host"}}\n')
    now = time.time()
    os.utime(older, (now - 500, now - 500))
    os.utime(newer, (now, now))

    reader = RawLogReader(str(log_dir))

    assert reader.get_recent_logs(n=10)["logs"][0]["source_host"] == "new-host"
