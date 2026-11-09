"""Boundary validation for the dark web search endpoint.

Each case here corresponds to a defect that was fixed without a test to hold it
in place. Notably the `proxy` parameter: it reaches
`socks5h://{proxy}` in DarkWebEngine, so without an allowlist the service is an
open SOCKS relay towards anything its container can reach. The guard is a
regex, and a regex that is quietly loosened (or anchored wrong) fails open -
which is exactly the kind of change a test should catch.
"""

import pytest

from app.darkweb_search_service import (
    InvalidSearchRequest,
    MAX_ENGINE_LIST_LENGTH,
    MAX_KEYWORD_LENGTH,
    validate_request,
)

OK_PROXY = "localhost:9050"


def validate(keyword="leak", engines=None, exclude=None, proxy=OK_PROXY):
    return validate_request(keyword, engines, exclude, proxy)


# --- proxy: the SSRF guard ------------------------------------------------

@pytest.mark.parametrize("proxy", [
    "localhost:9050",
    "127.0.0.1:9050",
    "localhost:1",
    "127.0.0.1:65535",
])
def test_loopback_proxies_are_accepted(proxy):
    assert validate(proxy=proxy) == "leak"


@pytest.mark.parametrize("proxy", [
    # Plain redirection to someone else's host.
    "evil.example.com:9050",
    "10.0.0.1:9050",
    "169.254.169.254:80",          # cloud metadata
    "[::1]:9050",                  # not in the allowlist, even though loopback
    # Anchoring: all of these contain a valid proxy but are not one. A pattern
    # missing ^ or $ would accept them.
    "localhost:9050.evil.com",
    "evil.com/localhost:9050",
    "localhost:9050 evil.com",
    "localhost:9050\nevil.com:80",
    "@localhost:9050",
    "user:pass@localhost:9050",
    # Shape errors.
    "localhost",
    "localhost:",
    ":9050",
    "localhost:0x2382",
    "localhost:905a",
    "",
    None,
])
def test_non_loopback_or_malformed_proxies_are_rejected(proxy):
    with pytest.raises(InvalidSearchRequest):
        validate(proxy=proxy)


def test_proxy_port_zero_is_rejected():
    # Matches the pattern (\d{1,5}) but is not a usable port.
    with pytest.raises(InvalidSearchRequest):
        validate(proxy="localhost:0")


# --- keyword --------------------------------------------------------------

def test_keyword_is_stripped():
    assert validate(keyword="  leak  ") == "leak"


@pytest.mark.parametrize("keyword", ["", "   ", "\t\n"])
def test_blank_keyword_is_rejected(keyword):
    with pytest.raises(InvalidSearchRequest):
        validate(keyword=keyword)


def test_overlong_keyword_is_rejected():
    assert validate(keyword="a" * MAX_KEYWORD_LENGTH)
    with pytest.raises(InvalidSearchRequest):
        validate(keyword="a" * (MAX_KEYWORD_LENGTH + 1))


@pytest.mark.parametrize("keyword", ["lea\x00k", "lea\x1bk", "lea\x7fk"])
def test_control_characters_are_rejected(keyword):
    with pytest.raises(InvalidSearchRequest):
        validate(keyword=keyword)


def test_non_string_keyword_is_rejected():
    with pytest.raises(InvalidSearchRequest):
        validate(keyword=["leak"])


# --- engine selection -----------------------------------------------------

def test_engines_and_exclude_are_mutually_exclusive():
    with pytest.raises(InvalidSearchRequest):
        validate(engines=["clone_systems_engine"], exclude=["clone_systems_engine"])


def test_unknown_engine_is_rejected_and_names_the_supported_set():
    with pytest.raises(InvalidSearchRequest) as excinfo:
        validate(engines=["definitely_not_an_engine"])
    assert "Supported engines" in str(excinfo.value)


def test_overlong_engine_list_is_rejected():
    with pytest.raises(InvalidSearchRequest):
        validate(engines=["clone_systems_engine"] * (MAX_ENGINE_LIST_LENGTH + 1))


def test_engine_names_are_truncated_in_the_error():
    # The names come from the caller and are echoed back, so they are bounded.
    with pytest.raises(InvalidSearchRequest) as excinfo:
        validate(engines=["x" * 500])
    assert "x" * 500 not in str(excinfo.value)
