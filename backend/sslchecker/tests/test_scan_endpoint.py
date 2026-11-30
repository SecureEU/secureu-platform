"""/api/scan, with the scanners stubbed: what a partly failed scan stores, and
what the host list and detail page then report about it."""

import socket

import pytest

from app import routes

HEADERS_OK = {
    "success": True,
    "ssl_version": "TLSv1.3",
    "cipher_suite": "TLS_AES_256_GCM_SHA384",
    "header_values": {"server": "nginx"},
}
CERT_OK = {
    "success": True,
    "key_type": "EC",
    "key_size": 256,
    "serial_number": 599428844261890116302263461085882851983579,
    "subject": [["commonName", "example.test"]],
    "issuer": "Test CA",
    "valid_until": "2027-01-01 00:00:00+00:00",
    "expires_in": 52,
    "has_expired": False,
    "rsa_modulus_n": None,
    "rsa_modulus_e": None,
}
CIPHERS_OK = {
    "success": True,
    "protocols": {"TLSv1.3": [{"name": "TLS_AES_256_GCM_SHA384", "strength": "A", "kex_info": "ecdh_x25519"}]},
    "weak_ciphers": False,
    "sslv3": False,
    "tls1": False,
    "tls1_1": False,
}
HEARTBLEED_OK = {"success": True, "response": "Server is secure", "heartbleed": False}

# What each scanner answers when it could not reach the host at all.
HEADERS_FAILED = {"success": False, "response": "SSL error occurred: wrong version number"}
CERT_FAILED = {"success": False, "response": "Error [SSL] record layer failure"}
CIPHERS_FAILED = {
    "success": False,
    "response": "nmap could not enumerate the ciphers of example.test:443",
    "protocols": None,
    "weak_ciphers": None,
    "sslv3": None,
    "tls1": None,
    "tls1_1": None,
}
HEARTBLEED_FAILED = {"success": False, "response": "Couldn't connect", "heartbleed": None}


@pytest.fixture
def stub_scanners(monkeypatch):
    """Point the route's scanners at fixed answers and stop the hostname check
    from needing DNS."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    def stub(headers=HEADERS_OK, cert=CERT_OK, ciphers=CIPHERS_OK, heartbleed=HEARTBLEED_OK):
        monkeypatch.setattr(routes, "get_header", lambda *a: headers)
        monkeypatch.setattr(routes, "get_certificate", lambda *a: cert)
        monkeypatch.setattr(routes, "get_protocols_nmap", lambda *a: ciphers)
        monkeypatch.setattr(routes, "check_heartbleed", lambda *a: heartbleed)

    return stub


def test_a_complete_scan_is_stored_and_reported_as_checked(client, stub_scanners):
    stub_scanners()

    assert client.post("/api/scan", json={"hostname": "example.test", "port": 8443}).status_code == 204

    listed = client.get("/api/scans").get_json()[0]
    detailed = client.post("/api/host", json={"id": str(listed["id"])}).get_json()

    assert listed["port"] == 8443
    assert listed["vulnerable"] is False
    assert listed["has_issues"] is False
    assert detailed["protocols"]["success"] is True
    assert detailed["protocols"]["weak_ciphers"] is False
    # str() used to turn these into the literal string "None".
    assert detailed["certificate"]["serial_number"] == str(CERT_OK["serial_number"])
    assert detailed["subjects"] == [{"value": "example.test"}]


def test_a_failed_cipher_enumeration_stores_unknown_not_safe(client, stub_scanners):
    """The host answers, the certificate reads fine, nmap produces nothing.
    Everything nmap would have told us must come back as "not tested"."""
    stub_scanners(ciphers=CIPHERS_FAILED)

    assert client.post("/api/scan", json={"hostname": "example.test"}).status_code == 204

    listed = client.get("/api/scans").get_json()[0]
    detailed = client.post("/api/host", json={"id": str(listed["id"])}).get_json()

    # Still stored: the certificate and header results are real and worth keeping.
    assert detailed["certificate"]["key_type"] == "EC"
    assert detailed["headers"]["success"] is True
    # But nothing is claimed about the ciphers.
    assert detailed["protocols"]["success"] is False
    for check in ("rc4", "poodle", "beast", "sweet32", "freak", "weak_ciphers"):
        assert detailed["protocols"][check] is None, check
    assert detailed["scan"]["vulnerable"] is None
    assert listed["vulnerable"] is None
    # has_issues means "a check did not complete".
    assert listed["has_issues"] is True


def test_a_failed_heartbleed_probe_is_not_reported_as_secure(client, stub_scanners):
    stub_scanners(heartbleed=HEARTBLEED_FAILED)

    assert client.post("/api/scan", json={"hostname": "example.test"}).status_code == 204

    listed = client.get("/api/scans").get_json()[0]
    detailed = client.post("/api/host", json={"id": str(listed["id"])}).get_json()

    assert detailed["protocols"]["heartbleed"] is None
    # One unknown among the checks that roll up means the verdict is unknown,
    # not secure.
    assert detailed["scan"]["vulnerable"] is None
    assert listed["vulnerable"] is None


def test_a_failed_header_fetch_does_not_become_ten_missing_headers(client, stub_scanners):
    stub_scanners(headers=HEADERS_FAILED)

    assert client.post("/api/scan", json={"hostname": "example.test"}).status_code == 204

    scan_id = client.get("/api/scans").get_json()[0]["id"]
    headers = client.post("/api/host", json={"id": str(scan_id)}).get_json()["headers"]

    assert headers["success"] is False
    assert "strict_transport_security" not in headers


def test_an_ssl_error_is_no_longer_recorded_as_sslv3_support(client, stub_scanners):
    """The header fetch and the certificate read both fail with an SSL error -
    the ordinary answer for a port whose handshake this scanner cannot complete
    - while nmap enumerates the port and finds no SSLv3.

    The route used to search that error text for "SSL", and every ssl.SSLError
    message contains it, so the host was stored as supporting SSLv3 and the
    detail page reported "POODLE: Affected".
    """
    stub_scanners(headers=HEADERS_FAILED, cert=CERT_FAILED, heartbleed=HEARTBLEED_FAILED)

    assert client.post("/api/scan", json={"hostname": "example.test"}).status_code == 204

    scan_id = client.get("/api/scans").get_json()[0]["id"]
    protocols = client.post("/api/host", json={"id": str(scan_id)}).get_json()["protocols"]

    assert protocols["poodle"] is False


def test_a_port_with_no_ssl_service_is_rejected_rather_than_stored(client, stub_scanners):
    """Nothing - not the header fetch, the certificate read or nmap - learned
    anything about TLS on that port, so there is no scan to record."""
    stub_scanners(headers=HEADERS_FAILED, cert=CERT_FAILED, ciphers=CIPHERS_FAILED, heartbleed=HEARTBLEED_FAILED)

    response = client.post("/api/scan", json={"hostname": "example.test", "port": 8080})

    assert response.status_code == 400
    assert "No SSL/TLS service answered" in response.get_json()["error"]
    assert client.get("/api/scans").get_json() == []
