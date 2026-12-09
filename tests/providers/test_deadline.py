"""One total deadline per backend call: a slow trickle cannot outlive `timeout`."""
# pylint: disable=missing-function-docstring  # test names say what they check
import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.request

import pytest

from pith.providers import deadline
from pith.providers.openai_compat import OpenAICompatBackend
from pith.providers.ports import ProviderError

MSG = [{"role": "user", "content": "hi"}]
BODY = json.dumps({"model": "m", "choices": [{"message": {"content": "hello"}}]}).encode()
HEAD = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n"
        % len(BODY))


def _read_request(conn) -> None:
    """Read one request completely, so closing afterwards never resets the client."""
    data = b""
    while b"\r\n\r\n" not in data:
        data += conn.recv(65536)
    head, _, rest = data.partition(b"\r\n\r\n")
    lines = head.lower().split(b"\r\n")
    length = int(next(ln.split(b":")[1] for ln in lines if ln.startswith(b"content-length")))
    while len(rest) < length:
        rest += conn.recv(65536)


class Trickle:  # pylint: disable=too-few-public-methods  # a test server
    """A loopback server that answers one request, sending `mode` bytes slowly."""

    def __init__(self, mode: str, gap: float) -> None:
        self.mode, self.gap = mode, gap
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/v1"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        _read_request(conn)
        wire = HEAD + BODY
        try:
            if self.mode == "fast":
                conn.sendall(wire)
            elif self.mode == "silent":
                time.sleep(30)
            else:
                start = 0 if self.mode == "headers" else len(HEAD)
                conn.sendall(wire[:start])
                for i in range(start, len(wire)):
                    conn.sendall(wire[i:i + 1])
                    time.sleep(self.gap)
        except OSError:
            pass
        finally:
            conn.close()

    def close(self) -> None:
        self.sock.close()


@pytest.fixture(name="serve")
def serve_fixture():
    made = []

    def make(mode: str, gap: float = 0.25) -> Trickle:
        made.append(Trickle(mode, gap))
        return made[-1]

    yield make
    for t in made:
        t.close()


def _timed(fn):
    start = time.monotonic()
    try:
        fn()
    except ProviderError as exc:
        return time.monotonic() - start, str(exc)
    raise AssertionError("the call returned")


@pytest.mark.parametrize("mode", ["body", "headers", "silent"])
def test_a_trickling_or_silent_reply_ends_at_the_deadline(serve, mode):
    """The reply would need many seconds; the call ends at the one-second deadline."""
    backend = OpenAICompatBackend("oa", serve(mode).url, "m", timeout=1)
    took, why = _timed(lambda: backend.generate(MSG))
    assert 0.9 <= took < 2.5
    assert "oa:" in why and ("within 1 s" in why or "timed out" in why)


def test_a_reply_inside_the_deadline_is_returned_whole(serve):
    backend = OpenAICompatBackend("oa", serve("fast").url, "m", timeout=1)
    assert backend.generate(MSG).text == "hello"


def test_a_slow_but_finishing_reply_is_cut_even_though_every_read_is_quick(serve):
    """Each read arrives well inside `timeout`, which `urllib` alone would accept."""
    slow = serve("body", gap=0.2)
    assert len(BODY) * 0.2 > 3
    backend = OpenAICompatBackend("oa", slow.url, "m", timeout=2)
    took, _ = _timed(lambda: backend.generate(MSG))
    assert took < 3.5


def test_the_deadline_timer_is_gone_after_a_call(serve):
    before = threading.active_count()
    OpenAICompatBackend("oa", serve("fast").url, "m", timeout=30).generate(MSG)
    time.sleep(0.2)
    assert threading.active_count() <= before + 1  # the server's own handler thread may linger


def test_fetch_returns_the_body_and_a_refused_connection_is_an_oserror(serve):
    req = urllib.request.Request(serve("fast").url + "/x", data=b"{}", method="POST")
    assert json.loads(deadline.fetch(req, True, 5))["model"] == "m"
    refused = urllib.request.Request("http://127.0.0.1:9/x", data=b"{}", method="POST")
    with pytest.raises(OSError):
        deadline.fetch(refused, True, 2)


def test_connecting_stops_when_the_deadline_has_passed(serve):
    sockets = deadline._Sockets(0)  # pylint: disable=protected-access
    host, port = serve("fast").url.split("//")[1].split("/")[0].split(":")
    with pytest.raises(TimeoutError):
        deadline._dial(sockets, (host, int(port)), 5)  # pylint: disable=protected-access


def test_a_tls_reply_is_read_and_a_tls_trickle_is_cut(tmp_path, monkeypatch):
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl is not installed")
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(cert, key)
    client_ctx = ssl.create_default_context(cafile=str(cert))
    monkeypatch.setattr(ssl, "_create_default_https_context", lambda: client_ctx)
    raw = socket.socket()
    raw.bind(("127.0.0.1", 0))
    raw.listen(4)

    def serve(gap: float) -> None:
        conn, _ = raw.accept()
        with server_ctx.wrap_socket(conn, server_side=True) as tls:
            _read_request(tls)
            try:
                for i in range(len(HEAD + BODY)):
                    tls.sendall((HEAD + BODY)[i:i + 1])
                    time.sleep(gap)
            except OSError:
                pass

    url = f"https://127.0.0.1:{raw.getsockname()[1]}/v1"
    for gap, expect in ((0, "hello"), (0.2, None)):
        threading.Thread(target=serve, args=(gap,), daemon=True).start()
        backend = OpenAICompatBackend("oa", url, "m", timeout=1, locality="remote")
        if expect:
            assert backend.generate(MSG).text == expect
        else:
            took, _ = _timed(lambda b=backend: b.generate(MSG))
            assert took < 2.5
    raw.close()
