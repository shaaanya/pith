"""Connection layer for `web.fetch`: redirect, peer and DNS-pinning checks on every request."""

from __future__ import annotations

import http.client
import socket
import urllib.error
import urllib.request
from urllib.parse import urlparse

from pith import netguard


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to http(s) targets the trust boundary allows, checked on every hop."""

    def __init__(self, policy):
        self.policy = policy

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments  # urllib's signature
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlparse(newurl).scheme not in ("http", "https"):
            raise urllib.error.URLError(f"refusing redirect to non-http(s) scheme: {newurl}")
        if self.policy.pinned:
            self.policy.addresses(netguard.url_host(newurl))
        else:
            if self.policy.allow_private and not netguard.private_target(newurl):
                self.policy.allow_private = False  # a public hop ends private access
            netguard.check_url(newurl, allow_private=self.policy.allow_private)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _proxied(req) -> bool:
    """True when a proxy carries the request (https goes through a CONNECT tunnel host)."""
    return req.has_proxy() or bool(req._tunnel_host)  # pylint: disable=protected-access


class Policy:  # pylint: disable=too-few-public-methods  # shared mutable state
    """Whether private addresses are still allowed (only while every hop so far was private).

    A pinned policy resolves each host once, requires every address to be public and hands the
    same answer to the redirect check and the connection, so rebinding cannot swap it in between.
    """

    def __init__(self, allow_private: bool, pinned: bool = False):
        self.allow_private = allow_private
        self.pinned = pinned
        self.expired = False
        self._pins: dict[str, list[str]] = {}
        self._socks: list[socket.socket] = []

    def track(self, sock: socket.socket) -> None:
        """Remember a connection so `abort` can stop it."""
        self._socks.append(sock)
        if self.expired:
            self.abort()

    def abort(self) -> None:
        """The fetch ran out of time: shut every connection so a blocked read returns now."""
        self.expired = True
        for sock in self._socks:
            try:
                socket.socket.shutdown(sock, socket.SHUT_RDWR)
            except OSError:
                pass

    def addresses(self, host: str) -> list[str]:
        """The validated public addresses pinned for host (resolved on first use)."""
        key = host.lower()
        if key not in self._pins:
            self._pins[key] = netguard.public_addresses(host)
        return self._pins[key]


def dial(address: str, port: int, timeout) -> socket.socket:
    """Open a TCP connection to one address; tests replace this to reach a loopback server."""
    return socket.create_connection((address, port), timeout)


def _dial_pinned(conn, policy) -> socket.socket:
    """Connect to the first pinned address that answers."""
    err: OSError | None = None
    for address in policy.addresses(conn.host):
        try:
            return dial(address, conn.port, conn.timeout)
        except OSError as e:
            err = e
    raise err or OSError(f"no address for {conn.host!r}")


def _peer_checked(base, policy, proxied: bool):
    """A connection class that vets the address it really connected to (DNS rebinding).

    ponytail: the TCP/TLS handshake happens before the check (no request is sent). Behind a
    proxy the peer is the proxy, so the peer check is skipped and rebinding is the proxy's
    concern; the pre-connect host check on the target and every hop still applies.
    """
    class Conn(base):  # pylint: disable=too-few-public-methods  # extends an http.client class
        """Refuses to send a request over a connection to a non-public peer."""

        def connect(self):
            """Connect, then refuse a non-public peer before anything is sent."""
            if policy.pinned:
                self.sock = _dial_pinned(self, policy)  # pylint: disable=W0201
                netguard.check_peer(self.sock.getpeername()[0], allow_private=False)
                policy.track(self.sock)
                if hasattr(self, "_context"):  # https: original host name for SNI and checks
                    self.sock = self._context.wrap_socket(  # pylint: disable=protected-access,W0201
                        self.sock, server_hostname=self.host, do_handshake_on_connect=False)
                    policy.track(self.sock)  # before the handshake: a slow one is cut too
                    self.sock.do_handshake()
                return
            super().connect()
            policy.track(self.sock)
            if proxied:
                return
            try:
                netguard.check_peer(self.sock.getpeername()[0], allow_private=policy.allow_private)
            except netguard.BlockedURL:
                self.close()
                raise

    return Conn


def opener(policy):
    """An urllib opener that applies the policy to redirects, peers and (pinned) connections."""
    class Http(urllib.request.HTTPHandler):
        """HTTP over peer-checked connections."""

        def http_open(self, req):
            """Open over a connection that vets its peer."""
            conn = _peer_checked(http.client.HTTPConnection, policy, _proxied(req))
            return self.do_open(conn, req)

    class Https(urllib.request.HTTPSHandler):
        """HTTPS over peer-checked connections."""

        def https_open(self, req):
            """Open over a connection that vets its peer."""
            conn = _peer_checked(http.client.HTTPSConnection, policy, _proxied(req))
            return self.do_open(conn, req, context=self._context)  # pylint: disable=protected-access

    handlers = [_Redirects(policy), Http, Https]
    if policy.pinned:
        handlers.append(urllib.request.ProxyHandler({}))  # environment proxies are ignored
    return urllib.request.build_opener(*handlers)
