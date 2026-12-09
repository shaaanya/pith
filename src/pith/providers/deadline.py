"""One HTTP exchange under a single total deadline.

`urllib`'s `timeout=` limits each socket operation, so a server that sends one byte just inside
it can keep a call open for as long as it likes, and a host with several addresses is tried once
per address. `fetch` bounds connecting by the time left and ends the rest of the exchange by
shutting the socket down at the deadline. Name resolution and the TLS handshake are limited only
by the per-operation timeout.
"""
import http.client
import socket
import threading
import time
import urllib.request
from functools import partial

from .locality import _NoRedirect


class _Sockets:
    """The sockets of one exchange, so a timer can end them."""

    def __init__(self, timeout: float) -> None:
        self.deadline = time.monotonic() + timeout
        self.live: list[socket.socket] = []
        self.expired = False
        self._lock = threading.Lock()

    def add(self, sock: socket.socket) -> None:
        """Track a connected socket; one that connects after the deadline is ended at once."""
        with self._lock:
            self.live.append(sock)
            late = self.expired
        if late:
            _shutdown(sock)

    def expire(self) -> None:
        """Mark the deadline as passed and end every tracked socket."""
        with self._lock:
            self.expired = True
            live = list(self.live)
        for sock in live:
            _shutdown(sock)


def _shutdown(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _dial(sockets: _Sockets, address, timeout, _source=None) -> socket.socket:
    """Connect to the first address that answers, each attempt limited by the time left."""
    host, port = address
    failure: OSError = OSError(f"no address for {host}")
    for family, kind, proto, _, target in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        left = sockets.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("connecting took the whole deadline")
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(min(timeout, left))
            sock.connect(target)
            sock.settimeout(timeout)
            return sock
        except OSError as exc:
            sock.close()
            failure = exc
    raise failure


class _Plain(http.client.HTTPConnection):
    def __init__(self, sockets: _Sockets, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._sockets = sockets
        self._create_connection = partial(_dial, sockets)

    def connect(self) -> None:
        """Connect (through a proxy tunnel if one is set), then track the socket."""
        super().connect()
        self._sockets.add(self.sock)


class _Secure(http.client.HTTPSConnection):
    def __init__(self, sockets: _Sockets, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._sockets = sockets
        self._create_connection = partial(_dial, sockets)

    def connect(self) -> None:
        """Connect and handshake, then track the socket."""
        super().connect()
        self._sockets.add(self.sock)


class _HTTP(urllib.request.HTTPHandler):
    def __init__(self, sockets: _Sockets) -> None:
        super().__init__()
        self._sockets = sockets

    def http_open(self, req):
        """Open with a connection that reports its socket."""
        return self.do_open(partial(_Plain, self._sockets), req)


class _HTTPS(urllib.request.HTTPSHandler):
    def __init__(self, sockets: _Sockets) -> None:
        super().__init__()
        self._sockets = sockets

    def https_open(self, req):
        """Open with a connection that reports its socket."""
        return self.do_open(partial(_Secure, self._sockets), req, context=self._context)


def fetch(req: urllib.request.Request, local: bool, timeout: float) -> bytes:
    """The body of the reply to `req`, or TimeoutError once `timeout` seconds have passed in all.

    Redirects are refused and a local call ignores HTTP_PROXY, as in `locality.opener`.
    HTTPError and URLError propagate as `urllib` raises them.
    """
    sockets = _Sockets(timeout)
    handlers = [_NoRedirect, _HTTP(sockets), _HTTPS(sockets)]
    if local:
        handlers.append(urllib.request.ProxyHandler({}))
    timer = threading.Timer(timeout, sockets.expire)
    timer.daemon = True
    timer.start()
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=timeout) as reply:
            return reply.read()
    except (OSError, http.client.HTTPException) as exc:
        if sockets.expired:
            raise TimeoutError(f"no complete reply within {timeout:g} s") from exc
        raise
    finally:
        timer.cancel()
