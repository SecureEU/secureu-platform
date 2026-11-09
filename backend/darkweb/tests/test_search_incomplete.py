"""A search that never ran must not be reported as a search that found nothing.

This is the defect that mattered most in this tool: `starmap_async(...).get()` is
all-or-nothing, so a Tor timeout meant NO engine was searched - but the timeout
was caught, printed, and left `self.results` empty. The service returned HTTP 200
with `[]` and the dashboard drew a green CheckCircle: "No leaked credentials
found". A false negative on a credential-leak check, presented as reassurance.
"""

import multiprocessing
import sys
import types

import pytest

from app import dark_web_engine as d_eng
from app.darkweb_search_service import SearchIncomplete


class FakePool:
    """Stands in for multiprocessing.Pool. `raises` is thrown from .get()."""

    def __init__(self, raises=None, results=None):
        self._raises = raises
        self._results = results or []
        self.terminated = False

    def __call__(self, units):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starmap_async(self, func, args):
        pool = self

        class Async:
            def get(self, timeout=None):
                if pool._raises is not None:
                    raise pool._raises
                return pool._results

        return Async()

    def terminate(self):
        self.terminated = True


def make_search(monkeypatch, pool):
    monkeypatch.setattr(d_eng, "Pool", pool)
    monkeypatch.setattr(d_eng, "freeze_support", lambda: None)

    search = d_eng.DarkWebSearch.__new__(d_eng.DarkWebSearch)
    search.mp_units = 1
    search.timeout = 5
    search.error = None
    search.results = []
    search.parser_args = types.SimpleNamespace()
    search.proxies = {}
    search.supported_engines = {}
    search.desktop_agents = []
    search.up_engines = ["clone_systems_engine"]
    return search


def test_timeout_is_recorded_not_just_printed(monkeypatch):
    pool = FakePool(raises=multiprocessing.TimeoutError())
    search = make_search(monkeypatch, pool)

    search.run()

    assert search.results == []
    assert search.error, "a timed-out search must record why it gave up"
    assert "timed out" in search.error.lower()
    assert pool.terminated, "the pool must still be torn down"


def test_unexpected_failure_is_recorded(monkeypatch):
    pool = FakePool(raises=RuntimeError("socks connection reset"))
    search = make_search(monkeypatch, pool)

    search.run()

    assert search.results == []
    assert search.error
    assert "socks connection reset" in search.error


def test_successful_empty_search_is_not_an_error(monkeypatch):
    """The honest zero: every engine answered and nothing matched.

    This is what the green "no leaks found" is actually for, and it must stay
    distinguishable from the two cases above.
    """
    pool = FakePool(results=[[]])
    search = make_search(monkeypatch, pool)

    search.run()

    assert search.results == []
    assert search.error is None


def test_successful_search_with_hits(monkeypatch):
    pool = FakePool(results=[[{"link": "http://x.onion", "times": 2}]])
    search = make_search(monkeypatch, pool)

    search.run()

    assert len(search.results) == 1
    assert search.error is None


def test_service_raises_rather_than_returning_an_empty_result(monkeypatch):
    """The service layer must convert a recorded failure into an exception.

    Without this, every fix above is invisible: run() would record the error and
    search_keyword would return `[]` anyway.
    """
    from app import darkweb_search_service as svc

    monkeypatch.setattr(svc, "start_tor", lambda: None)
    monkeypatch.setattr(svc, "validate_engines", lambda args, supported: {"e": "http://e.onion"})
    monkeypatch.setattr(svc, "check_status", lambda engines: ({"e": "http://e.onion"}, []))

    class FailedSearch:
        def __init__(self, *a, **kw):
            self.error = "Search timed out after 600 seconds; no engine returned any results."
            self.results = []

    monkeypatch.setattr(svc.d_eng, "DarkWebSearch", FailedSearch)
    # main() must never be reached; if it is, the guard did not fire.
    monkeypatch.setattr(
        svc, "main",
        lambda *a, **kw: pytest.fail("main() ran despite an incomplete search"),
    )

    with pytest.raises(SearchIncomplete) as excinfo:
        svc.search_keyword(keyword="leak", proxy="localhost:9050")
    assert "timed out" in str(excinfo.value).lower()


def test_service_returns_normally_when_the_search_completed(monkeypatch):
    from app import darkweb_search_service as svc

    monkeypatch.setattr(svc, "start_tor", lambda: None)
    monkeypatch.setattr(svc, "validate_engines", lambda args, supported: {"e": "http://e.onion"})
    monkeypatch.setattr(svc, "check_status", lambda engines: ({"e": "http://e.onion"}, []))

    class OkSearch:
        def __init__(self, *a, **kw):
            self.error = None
            self.results = []

    monkeypatch.setattr(svc.d_eng, "DarkWebSearch", OkSearch)
    monkeypatch.setattr(svc, "main", lambda *a, **kw: {"results": []})

    assert svc.search_keyword(keyword="leak", proxy="localhost:9050") == {"results": []}
