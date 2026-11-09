"""Shared fixtures for the SSL checker tests.

Run from backend/sslchecker:

    cd backend/sslchecker && python3 -m pytest tests/

Everything runs against a throwaway sqlite file in tmp_path, so no test touches
the scan history on the volume, and the scanners are stubbed - none of this
needs nmap, a network or a host to scan.
"""

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# routes.py imports its scanners as `app.services.*`, so the service directory
# has to be importable as a top-level package.
SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))


# A single modern cipher that nmap grades A, which is what a clean scan looks
# like in the protocols column.
CLEAN_PROTOCOLS = {
    "TLSv1.2": [
        {
            "name": "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256",
            "strength": "A",
            "kex_info": "ecdh_x25519",
        }
    ],
    "TLSv1.3": [
        {"name": "TLS_AES_256_GCM_SHA384", "strength": "A", "kex_info": "ecdh_x25519"}
    ],
}


def in_days(days):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(sep=" ")


def clean_row(**overrides):
    """A row as a successful scan of a well-configured host stores it."""
    row = {
        "host": "example.test",
        "port": 443,
        "server_type": "nginx",
        "ssl_version": "TLSv1.3",
        "cipher": "TLS_AES_256_GCM_SHA384",
        "header_values": json.dumps(
            {"server": "nginx", "strict-transport-security": "max-age=63072000"}
        ),
        "key_type": "EC",
        "key_size": "256",
        "serial_number": "599428844261890116302263461085882851983579",
        "subject": json.dumps([["commonName", "example.test"]]),
        "issuer": "Test CA",
        "valid_until": in_days(30),
        "expires_in": "30",
        "has_expired": 0,
        "scan_month": 11,
        "status": 1,
        "rsa_modulus_n": None,
        "rsa_modulus_e": None,
        "protocols": json.dumps(CLEAN_PROTOCOLS),
        "ai_analysis": "No AI analysis was generated. Tick the AI checkbox in the scanner tab to request one.",
        "weak_ciphers": 0,
        "sslv3_supported": 0,
        "tls1_supported": 0,
        "tls1_1_supported": 0,
        "heartbleed": 0,
        "scan_date": "2026-11-09 12:00:00",
    }
    row.update(overrides)
    return row


def untested_row(**overrides):
    """A row as a scan stores it when the cipher enumeration never produced
    anything: every cipher-derived column is NULL, not 0."""
    untested = {
        "protocols": json.dumps(None),
        "weak_ciphers": None,
        "sslv3_supported": None,
        "tls1_supported": None,
        "tls1_1_supported": None,
        "heartbleed": None,
        "status": 0,
    }
    untested.update(overrides)
    return clean_row(**untested)


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "scans.db"


@pytest.fixture
def app(db_path, monkeypatch):
    monkeypatch.setenv("SSLCHECKER_DB", str(db_path))
    from app import create_app

    application = create_app()
    application.config.update(TESTING=True)
    return application


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def add_scan(app, db_path):
    """Insert a row straight into the table and return its id.

    Deliberately not via /api/scan: insert_scan_result closes the connection it
    took from `g` without removing it, so a second query in the same request
    would hit a closed handle.
    """

    def insert(row):
        columns = ", ".join(row)
        placeholders = ", ".join("?" for _ in row)
        connection = sqlite3.connect(db_path)
        try:
            cursor = connection.execute(
                f"INSERT INTO scans ({columns}) VALUES ({placeholders})",
                tuple(row.values()),
            )
            connection.commit()
            return cursor.lastrowid
        finally:
            connection.close()

    return insert
