"""The heartbleed probe: a handshake that never completed is not a negative."""

import struct

import pytest

from app.services import heartbleed


class FakeSocket:
    """Replays a scripted series of TLS records and remembers what was sent."""

    def __init__(self, *records):
        self.data = b"".join(records)
        self.sent = []

    def send(self, payload):
        self.sent.append(bytes(payload))
        return len(payload)

    def recv(self, size):
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk


def record(content_type, payload, version=0x0303):
    return struct.pack(">BHH", content_type, version, len(payload)) + payload


@pytest.fixture
def connect_returning(monkeypatch):
    def use(socket_like):
        monkeypatch.setattr(heartbleed, "connect", lambda host, port: socket_like)

    return use


def test_a_server_that_never_answers_is_not_reported_as_safe(connect_returning):
    """This used to answer "Server didn't respond to the client hello. Probably
    safe" with heartbleed False, which the UI drew as a green "Safe" tile."""
    connect_returning(FakeSocket())

    result = heartbleed.check_heartbleed("example.test", 443)

    assert result["heartbleed"] is None
    assert result["success"] is False


def test_a_server_that_hangs_up_before_the_handshake_is_not_reported_as_safe(connect_returning):
    connect_returning(
        # A server hello, and then nothing: no certificate, no server hello done,
        # so no heartbeat was ever sent.
        FakeSocket(record(22, b"\x02" + b"\x00" * 10))
    )

    result = heartbleed.check_heartbleed("example.test", 443)

    assert result["heartbleed"] is None
    assert result["success"] is False


def test_a_completed_handshake_with_no_heartbeat_reply_is_a_genuine_negative(connect_returning):
    """The point is not to replace every negative with "unknown": a server that
    completed the handshake and ignored the heartbeat really is patched."""
    connect_returning(
        FakeSocket(
            record(22, b"\x02" + b"\x00" * 10),   # server hello
            record(22, b"\x0e\x00\x00\x00"),      # server hello done
            record(24, b"\x01\x00"),              # a heartbeat with no leak in it
        )
    )

    result = heartbleed.check_heartbleed("example.test", 443)

    assert result["heartbleed"] is False
    assert result["success"] is True


def test_a_leaking_heartbeat_is_reported(connect_returning):
    connect_returning(
        FakeSocket(
            record(22, b"\x02" + b"\x00" * 10),
            record(22, b"\x0e\x00\x00\x00"),
            record(24, b"\x01" + b"leaked memory"),
        )
    )

    assert heartbleed.check_heartbleed("example.test", 443)["heartbleed"] is True


def test_an_unreachable_host_is_not_reported_as_safe(connect_returning):
    connect_returning(None)

    result = heartbleed.check_heartbleed("example.test", 443)

    assert result["heartbleed"] is None
    assert result["success"] is False
