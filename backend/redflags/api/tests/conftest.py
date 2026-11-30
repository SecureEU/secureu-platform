"""Shared fixtures for the Red Flags API tests.

Run from backend/redflags/api:

    cd backend/redflags/api && python3 -m pytest tests/

`main.py` is deliberately not imported: it pulls in slowapi, drain3 and
psycopg2. These tests exercise the log reader directly against ndjson files in
tmp_path, which is where the counting logic actually lives.
"""

import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
API_ROOT = os.path.dirname(HERE)
if API_ROOT not in sys.path:
    sys.path.insert(0, API_ROOT)


# One real filebeat document, taken verbatim from the redflags_aggregated_logs
# volume (message truncated). This is the shape the dashboard has to read, and
# the reason it read blanks: log_type and source_host are under `fields`, the
# file is at log.file.path and the collection time is `@timestamp`.
REAL_DOCUMENT = {
    "@timestamp": "2026-07-02T11:09:05.934Z",
    "@metadata": {"beat": "filebeat", "type": "_doc", "version": "8.11.0"},
    "message": '{"timestamp":"2026-07-02T11:09:05.002781+0000","event_type":"stats"}',
    "input": {"type": "filestream"},
    "fields": {"log_type": "system", "source_host": "dtm-suricata"},
    "ecs": {"version": "8.0.0"},
    "host": {"name": "log-aggregator"},
    "agent": {"type": "filebeat", "version": "8.11.0"},
    "log": {
        "file": {"path": "/suricata_logs/eve.json", "inode": "20888746"},
        "offset": 387098045,
    },
}


def document(log_type="system", source_host="test-system", message="entry", path="/sample_logs/system.log"):
    """A filebeat document in the real nested shape."""
    return {
        "@timestamp": "2026-07-02T11:09:05.934Z",
        "message": message,
        "fields": {"log_type": log_type, "source_host": source_host},
        "log": {"file": {"path": path}},
    }


@pytest.fixture
def log_dir(tmp_path):
    """An empty directory standing in for /aggregated_logs."""
    return tmp_path


@pytest.fixture
def reader_for(log_dir):
    """Write documents as ndjson and return a reader pointed at them."""
    from raw_log_reader import RawLogReader

    def build(documents, name="aggregated.ndjson"):
        target = log_dir / name
        with open(target, "w") as handle:
            for entry in documents:
                handle.write(json.dumps(entry) + "\n")
        return RawLogReader(str(log_dir))

    return build

# backend/_shared holds the canonical platform_auth.py and the auth test
# helpers. Test-only: not inside any image, but these tests run from the
# repository, where it exists.
SHARED_ROOT = os.path.join(os.path.dirname(os.path.dirname(API_ROOT)), "_shared")
if SHARED_ROOT not in sys.path:
    sys.path.insert(0, SHARED_ROOT)

import auth_test_helpers  # noqa: E402

# main.py reads JWT_SECRET at import and refuses to build the app without it.
os.environ.setdefault("JWT_SECRET", auth_test_helpers.SECRET)
os.environ.setdefault("AUTH_ENFORCED", "true")
os.environ.setdefault("DASHBOARD_ORIGIN", "http://dashboard.test:3000")
