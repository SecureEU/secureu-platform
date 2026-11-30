"""The host list and the host detail page must report the same thing, and a
check that did not run must never be reported as a check that passed."""

import json
import sqlite3

import auth_test_helpers

import pytest

from conftest import CLEAN_PROTOCOLS, clean_row, in_days, untested_row

# Every check /api/host reports, and the three that roll up into "vulnerable".
CHECKS = [
    "rc4", "heartbleed", "poodle", "beast", "crime",
    "freak", "logjam", "sweet32", "insecure_ciphers", "weak_ciphers",
]


def detail(client, scan_id):
    response = client.post("/api/host", json={"id": str(scan_id)})
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def listing(client):
    response = client.get("/api/scans")
    assert response.status_code == 200
    return response.get_json()


def only(rows, scan_id):
    return next(row for row in rows if row["id"] == scan_id)


# --------------------------------------------------------------------------
# Defect 1: the list used to carry no verdict at all, so every host read
# "Secure" whatever the detail page said about it.
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "row, expected_vulnerable",
    [
        (clean_row(), False),
        (clean_row(weak_ciphers=1), True),
        (clean_row(heartbleed=1), True),
        (clean_row(sslv3_supported=1), True),
        (untested_row(), None),
    ],
    ids=["clean", "weak-ciphers", "heartbleed", "sslv3", "nothing-tested"],
)
def test_list_and_detail_report_the_same_verdict(client, add_scan, row, expected_vulnerable):
    scan_id = add_scan(row)

    listed = only(listing(client), scan_id)
    detailed = detail(client, scan_id)["scan"]

    assert listed["vulnerable"] is expected_vulnerable
    assert detailed["vulnerable"] is expected_vulnerable
    # The fields the host list renders exist under these names on both sides,
    # and hold the same values.
    for field in ("host", "port", "server", "date", "vulnerable", "has_issues"):
        assert listed[field] == detailed[field], field


def test_list_row_carries_the_fields_the_table_renders(client, add_scan):
    scan_id = add_scan(clean_row(host="listed.test", port=8443, server_type="Apache"))

    listed = only(listing(client), scan_id)

    assert listed["host"] == "listed.test"
    assert listed["port"] == 8443
    assert listed["server"] == "Apache"
    assert listed["date"] == "2026-11-09 12:00:00"


def test_both_endpoints_format_the_scan_date_identically(client, add_scan):
    scan_id = add_scan(clean_row())

    assert only(listing(client), scan_id)["date"] == detail(client, scan_id)["scan"]["date"]
    assert detail(client, scan_id)["scan"]["date"] == "2026-11-09 12:00:00"


# --------------------------------------------------------------------------
# Defects 2 and 4: unknown is not safe.
# --------------------------------------------------------------------------

def test_a_scan_with_no_cipher_data_reports_every_check_as_not_tested(client, add_scan):
    scan_id = add_scan(untested_row())

    protocols = detail(client, scan_id)["protocols"]

    assert protocols["success"] is False
    for check in CHECKS:
        assert protocols[check] is None, f"{check} claims an answer it does not have"


def test_a_scan_with_no_cipher_data_is_not_called_secure(client, add_scan):
    scan_id = add_scan(untested_row())

    assert only(listing(client), scan_id)["vulnerable"] is None
    assert detail(client, scan_id)["scan"]["vulnerable"] is None


def test_the_five_hardcoded_checks_are_no_longer_hardcoded(client, add_scan):
    """rc4, crime, freak, logjam and sweet32 were emitted as False for every
    scan, which drew five green "Safe" tiles for checks that never ran."""
    weak = {
        "TLSv1.0": [
            {"name": "TLS_RSA_WITH_RC4_128_SHA", "strength": "C", "kex_info": "rsa 2048"},
            {"name": "TLS_RSA_WITH_3DES_EDE_CBC_SHA", "strength": "C", "kex_info": "rsa 2048"},
            {"name": "TLS_RSA_EXPORT_WITH_RC4_40_MD5", "strength": "F", "kex_info": "rsa 512"},
            {"name": "TLS_DHE_RSA_WITH_AES_128_CBC_SHA", "strength": "A", "kex_info": "dh 1024"},
        ]
    }
    scan_id = add_scan(clean_row(protocols=json.dumps(weak), tls1_supported=1))

    protocols = detail(client, scan_id)["protocols"]

    assert protocols["rc4"] is True
    assert protocols["sweet32"] is True          # 3DES
    assert protocols["freak"] is True            # EXPORT RSA
    assert protocols["logjam"] is True           # 1024-bit DH group
    assert protocols["insecure_ciphers"] is True  # grade C and F
    assert protocols["beast"] is True            # TLS 1.0 offered


def test_crime_is_never_reported_as_safe(client, add_scan):
    """Nothing in this scanner looks at TLS compression, so there is no honest
    answer to give for CRIME."""
    for row in (clean_row(), untested_row()):
        scan_id = add_scan(row)
        assert detail(client, scan_id)["protocols"]["crime"] is None


def test_a_clean_scan_still_reports_safe(client, add_scan):
    """The point is not to replace every pass with "unknown"; a check that ran
    and found nothing still says so."""
    scan_id = add_scan(clean_row())

    protocols = detail(client, scan_id)["protocols"]

    assert protocols["success"] is True
    for check in ("rc4", "sweet32", "freak", "poodle", "beast",
                  "weak_ciphers", "insecure_ciphers", "heartbleed"):
        assert protocols[check] is False, check
    assert protocols["logjam"] is False  # key exchange reported, none of it DH


def test_logjam_is_unknown_when_the_group_size_was_not_recorded(client, add_scan):
    """Scans taken before kex_info was captured cannot answer Logjam."""
    old_style = {"TLSv1.2": [{"name": "TLS_DHE_RSA_WITH_AES_128_CBC_SHA", "strength": "A"}]}
    scan_id = add_scan(clean_row(protocols=json.dumps(old_style)))

    assert detail(client, scan_id)["protocols"]["logjam"] is None


def test_poodle_is_unknown_for_a_scan_taken_before_sslv3_was_testable(client, add_scan):
    """The parser discarded nmap's SSLv3 table, so a row scanned before that was
    fixed cannot answer POODLE. kex_info was captured by the same change, and its
    absence is what marks such a row."""
    pre_fix = {"TLSv1.2": [{"name": "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256", "strength": "A"}]}
    scan_id = add_scan(clean_row(protocols=json.dumps(pre_fix), sslv3_supported=0))

    detailed = detail(client, scan_id)

    assert detailed["protocols"]["poodle"] is None
    assert detailed["protocols"]["weak_ciphers"] is False  # the grades are still readable
    assert detailed["scan"]["vulnerable"] is None
    assert only(listing(client), scan_id)["vulnerable"] is None


def test_freak_is_not_claimed_for_an_export_cipher_with_a_dhe_key_exchange(client, add_scan):
    """FREAK is export-grade RSA key exchange. TLS_DHE_RSA_EXPORT_* contains
    both "EXPORT" and "RSA" but its key exchange is DHE - that is Logjam."""
    export_dhe = {
        "TLSv1.0": [
            {"name": "TLS_DHE_RSA_EXPORT_WITH_DES40_CBC_SHA", "strength": "F", "kex_info": "dh 512"}
        ]
    }
    scan_id = add_scan(clean_row(protocols=json.dumps(export_dhe)))

    protocols = detail(client, scan_id)["protocols"]

    assert protocols["freak"] is False
    assert protocols["logjam"] is True


def test_headers_are_not_reported_as_missing_when_they_were_never_fetched(client, add_scan):
    """A failed header fetch stores the JSON text "null". The ten header keys
    used to be emitted as null for it, and the UI drew all ten as missing."""
    scan_id = add_scan(clean_row(header_values=json.dumps(None)))

    headers = detail(client, scan_id)["headers"]

    assert headers["success"] is False
    assert "strict_transport_security" not in headers


def test_headers_are_reported_when_they_were_fetched(client, add_scan):
    scan_id = add_scan(clean_row())

    headers = detail(client, scan_id)["headers"]

    assert headers["success"] is True
    assert headers["strict_transport_security"] == "max-age=63072000"
    assert headers["content_security_policy"] is None  # genuinely absent


def test_poodle_is_reported_when_nmap_found_an_sslv3_table(client, add_scan):
    """extract_tls_info used to discard the SSLv3 table, so this could not
    happen at all."""
    with_sslv3 = dict(CLEAN_PROTOCOLS)
    with_sslv3["SSLv3"] = [
        {"name": "TLS_RSA_WITH_3DES_EDE_CBC_SHA", "strength": "C", "kex_info": "rsa 2048"}
    ]
    scan_id = add_scan(clean_row(protocols=json.dumps(with_sslv3), sslv3_supported=0))

    assert detail(client, scan_id)["protocols"]["poodle"] is True
    assert detail(client, scan_id)["scan"]["vulnerable"] is True


# --------------------------------------------------------------------------
# Defect 5: certificate display.
# --------------------------------------------------------------------------

def test_expiry_is_recomputed_rather_than_read_from_the_scan(client, add_scan):
    """The stored values were written on the day of the scan and never
    recalculated, so an expired certificate still reported the days it had left
    back then."""
    scan_id = add_scan(
        clean_row(valid_until=in_days(-212), expires_in="39", has_expired=0)
    )

    certificate = detail(client, scan_id)["certificate"]

    assert certificate["has_expired"] is True
    assert certificate["expires_in"] < 0


def test_a_certificate_with_hours_left_has_not_expired(client, add_scan):
    scan_id = add_scan(clean_row(valid_until=in_days(0.5)))

    certificate = detail(client, scan_id)["certificate"]

    assert certificate["has_expired"] is False
    assert certificate["expires_in"] == 0


def test_missing_fields_are_null_rather_than_the_string_none(client, add_scan):
    """Every column went through str() on the way in, so a missing value was
    stored as the literal "None" - truthy in JavaScript, which is what rendered
    "None (None days remaining)"."""
    scan_id = add_scan(
        clean_row(key_type="None", key_size="None", issuer="None",
                  valid_until="None", serial_number="None", server_type="None")
    )

    detailed = detail(client, scan_id)
    for field in ("key_type", "key_size", "issuers", "serial_number", "expire_date"):
        assert detailed["certificate"][field] is None, field
    assert detailed["certificate"]["expires_in"] is None
    assert detailed["scan"]["server"] is None


def test_the_subject_is_returned_as_components(client, add_scan):
    json_subject = add_scan(clean_row())
    # Rows written before the subject was stored as JSON hold its Python repr.
    repr_subject = add_scan(
        clean_row(subject="[['commonName', 'legacy.test']]", host="legacy.test")
    )

    assert detail(client, json_subject)["subjects"] == [{"value": "example.test"}]
    assert detail(client, repr_subject)["subjects"] == [{"value": "legacy.test"}]


def test_the_port_is_reported_rather_than_assumed(client, add_scan):
    scanned = add_scan(clean_row(port=8443))
    # Rows written before the port column existed have none to report. The
    # detail endpoint used to answer a hardcoded 443 for all of them.
    legacy = add_scan(clean_row(port=None, host="legacy.test"))

    assert detail(client, scanned)["scan"]["port"] == 8443
    assert detail(client, legacy)["scan"]["port"] is None


# --------------------------------------------------------------------------
# The port column has to be added to the databases already on the volumes.
# --------------------------------------------------------------------------

# The CREATE TABLE as it shipped, without the port column.
ORIGINAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    host TEXT, server_type TEXT, ssl_version TEXT, cipher TEXT,
    header_values TEXT, key_type TEXT, key_size TEXT, serial_number TEXT,
    subject TEXT, issuer TEXT, valid_until TEXT, expires_in TEXT,
    has_expired BOOLEAN, scan_month INTEGER, status BOOLEAN,
    rsa_modulus_n TEXT, rsa_modulus_e TEXT, protocols TEXT, ai_analysis TEXT,
    weak_ciphers BOOLEAN, sslv3_supported BOOLEAN, tls1_supported BOOLEAN,
    tls1_1_supported BOOLEAN, heartbleed BOOLEAN,
    scan_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


def test_an_existing_database_is_migrated_and_keeps_its_rows(db_path, monkeypatch):
    connection = sqlite3.connect(db_path)
    connection.executescript(ORIGINAL_SCHEMA)
    connection.execute(
        "INSERT INTO scans (host, server_type, status, scan_date) VALUES (?, ?, ?, ?)",
        ("old.test", "Apache", 1, "2026-03-04 13:29:13"),
    )
    connection.commit()
    connection.close()

    monkeypatch.setenv("SSLCHECKER_DB", str(db_path))
    # This test builds its own app rather than using the `client` fixture, so
    # it has to supply the secret and the token itself.
    monkeypatch.setenv("JWT_SECRET", auth_test_helpers.SECRET)
    from app import create_app

    client = create_app().test_client()
    client.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {auth_test_helpers.admin_token()}"
    rows = client.get("/api/scans").get_json()

    assert [row["host"] for row in rows] == ["old.test"]
    assert rows[0]["port"] is None
    assert rows[0]["date"] == "2026-03-04 13:29:13"
