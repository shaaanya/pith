"""A whole fetch has a deadline: a server that trickles bytes cannot hold it past FETCH_DEADLINE."""
import ipaddress
import socket
import threading
import time

import pytest

from pith import netguard
from pith.pipeline.extractors import web

HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 1000\r\n\r\n"


def _trickle(prefix: bytes) -> socket.socket:
    """A loopback server that sends `prefix` then one more byte every 0.2 s."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()

    def serve():
        conn, _ = srv.accept()
        with conn:
            conn.recv(4096)
            try:
                conn.sendall(prefix)
                for _ in range(200):
                    conn.sendall(b"a")
                    time.sleep(0.2)
            except OSError:
                return

    threading.Thread(target=serve, daemon=True).start()
    return srv


@pytest.mark.parametrize("public_only", [True, False])
@pytest.mark.parametrize("prefix", [HEAD, b"HTTP/1.1 200 OK\r\nX-Slow: "], ids=["body", "headers"])
def test_trickling_server_is_cut_at_the_deadline(prefix, public_only, monkeypatch):
    """Headers or body sent a byte at a time end in TimeoutError at the deadline."""
    loopback, real = ipaddress.ip_address("127.0.0.1"), netguard.is_public
    monkeypatch.setattr(netguard, "is_public", lambda ip: ip == loopback or real(ip))
    monkeypatch.setattr(web, "FETCH_TIMEOUT", 1)
    monkeypatch.setattr(web, "FETCH_DEADLINE", 1.5)
    srv = _trickle(prefix)
    started = time.monotonic()
    with srv, pytest.raises(TimeoutError):
        web.fetch(f"http://127.0.0.1:{srv.getsockname()[1]}/", max_bytes=10_000,
                  public_only=public_only)
    assert time.monotonic() - started < 4


def test_a_quick_fetch_is_untouched_by_the_deadline(monkeypatch):
    """A normal response inside the deadline is returned whole."""
    monkeypatch.setattr(web, "FETCH_DEADLINE", 1.5)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()

    def serve():
        conn, _ = srv.accept()
        with conn:
            conn.recv(4096)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
                         b"Content-Length: 2\r\n\r\nok")

    threading.Thread(target=serve, daemon=True).start()
    with srv:
        res = web.fetch(f"http://127.0.0.1:{srv.getsockname()[1]}/", max_bytes=100)
    assert res.body == b"ok"


def test_a_trickled_tls_handshake_is_cut_at_the_deadline(monkeypatch):
    """A pinned https fetch whose server dribbles its handshake ends at the deadline too."""
    loopback, real = ipaddress.ip_address("127.0.0.1"), netguard.is_public
    monkeypatch.setattr(netguard, "is_public", lambda ip: ip == loopback or real(ip))
    monkeypatch.setattr(web, "FETCH_TIMEOUT", 5)
    monkeypatch.setattr(web, "FETCH_DEADLINE", 1.5)
    srv = _trickle(b"\x16\x03\x03\x40\x00")
    started = time.monotonic()
    with srv, pytest.raises(TimeoutError):
        web.fetch(f"https://127.0.0.1:{srv.getsockname()[1]}/", max_bytes=10_000, public_only=True)
    assert time.monotonic() - started < 4
