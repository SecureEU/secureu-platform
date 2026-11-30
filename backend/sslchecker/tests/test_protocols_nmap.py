"""The cipher enumeration: what it reports when nmap produced nothing, and the
SSLv3 table it used to throw away."""

import pytest

from app.services import protocols

CIPHER_FLAGS = ("weak_ciphers", "sslv3", "tls1", "tls1_1")


def nmap_xml(*tables):
    return (
        '<?xml version="1.0"?><nmaprun><host><ports>'
        '<port protocol="tcp" portid="443">'
        '<script id="ssl-enum-ciphers">' + "".join(tables) + "</script>"
        "</port></ports></host></nmaprun>"
    )


def version_table(version, name, strength="A", kex_info="rsa 2048"):
    return (
        f'<table key="{version}"><table key="ciphers"><table>'
        f'<elem key="name">{name}</elem>'
        f'<elem key="strength">{strength}</elem>'
        f'<elem key="kex_info">{kex_info}</elem>'
        "</table></table></table>"
    )


@pytest.fixture
def port_is_open(monkeypatch):
    monkeypatch.setattr(protocols, "is_port_open", lambda *a, **k: 1)


def test_the_sslv3_table_is_kept():
    """It was filtered out by startswith("TLS"), which meant the SSLv3 flag was
    always False and the POODLE check it feeds could never fire."""
    parsed = protocols.extract_tls_info(
        nmap_xml(
            version_table("SSLv3", "TLS_RSA_WITH_3DES_EDE_CBC_SHA", "C"),
            version_table("TLSv1.2", "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256"),
        )
    )

    assert set(parsed) == {"SSLv3", "TLSv1.2"}


def test_the_key_exchange_is_captured():
    """Logjam needs the Diffie-Hellman group size, which only kex_info has."""
    parsed = protocols.extract_tls_info(
        nmap_xml(version_table("TLSv1.2", "TLS_DHE_RSA_WITH_AES_128_CBC_SHA", kex_info="dh 1024"))
    )

    assert parsed["TLSv1.2"][0]["kex_info"] == "dh 1024"


def test_a_successful_enumeration_reports_what_it_found(port_is_open, monkeypatch):
    monkeypatch.setattr(
        protocols,
        "run_nmap_ssl_enum",
        lambda host, port: nmap_xml(
            version_table("SSLv3", "TLS_RSA_WITH_3DES_EDE_CBC_SHA", "C"),
            version_table("TLSv1.0", "TLS_RSA_WITH_AES_128_CBC_SHA", "B"),
        ),
    )

    result = protocols.get_protocols_nmap("example.test", 443)

    assert result["success"] is True
    assert result["sslv3"] is True
    assert result["tls1"] is True
    assert result["tls1_1"] is False
    assert result["weak_ciphers"] is True


def test_nmap_returning_nothing_is_not_a_clean_bill_of_health(port_is_open, monkeypatch):
    """run_nmap_ssl_enum answers None when nmap is missing, exits non-zero or
    times out. extract_tls_info then produced {} and `any()` over it was False,
    so the scan was stored as "no weak ciphers, no SSLv3, no TLS 1.0"."""
    monkeypatch.setattr(protocols, "run_nmap_ssl_enum", lambda host, port: None)

    result = protocols.get_protocols_nmap("example.test", 443)

    assert result["success"] is False
    assert result["protocols"] is None
    for flag in CIPHER_FLAGS:
        assert result[flag] is None, flag


def test_an_answer_without_cipher_tables_is_not_a_clean_bill_of_health(port_is_open, monkeypatch):
    """nmap ran and reported no SSL/TLS on the port at all."""
    monkeypatch.setattr(
        protocols,
        "run_nmap_ssl_enum",
        lambda host, port: '<?xml version="1.0"?><nmaprun><host><ports/></host></nmaprun>',
    )

    result = protocols.get_protocols_nmap("example.test", 443)

    assert result["success"] is False
    for flag in CIPHER_FLAGS:
        assert result[flag] is None, flag


def test_a_closed_port_reports_nothing_tested(monkeypatch):
    monkeypatch.setattr(protocols, "is_port_open", lambda *a, **k: 0)

    result = protocols.get_protocols_nmap("example.test", 443)

    assert result["success"] is False
    for flag in CIPHER_FLAGS:
        assert result[flag] is None, flag


def test_unparsable_output_reports_nothing_tested(port_is_open, monkeypatch):
    monkeypatch.setattr(protocols, "run_nmap_ssl_enum", lambda host, port: "not xml at all")

    result = protocols.get_protocols_nmap("example.test", 443)

    assert result["success"] is False
    for flag in CIPHER_FLAGS:
        assert result[flag] is None, flag
