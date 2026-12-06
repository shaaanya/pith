"""The dashboard route table: unique ids, and the local server serves exactly what it lists."""
import re
import threading

import pytest
from test_dashboard import Client

from pith.dashboard.routes import ROUTES
from pith.dashboard.server import make_server


@pytest.fixture(name="client")
def client_fixture(svc):
    """A token client on an ephemeral dashboard server."""
    s = make_server(svc, port=0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield Client(s, token=s.token)
    s.shutdown()
    s.server_close()


def _sample(pattern: str) -> str:
    """A concrete path that matches the route pattern."""
    return re.sub(r"\((?:[^()]*\|)?([^()|]*)\)", lambda m: "x" if "[" in m[0] else m[1], pattern)


def test_ids_are_unique_and_stable_shaped():
    """Ids are unique and dotted lowercase."""
    ids = [r.id for r in ROUTES]
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r"[a-z_]+\.[a-z_]+", i) for i in ids)


def test_methods_are_known_and_patterns_compile():
    """Methods are known and patterns compile."""
    for r in ROUTES:
        assert r.method in {"GET", "POST", "PATCH", "DELETE"}
        re.compile(r.pattern)


def test_every_listed_route_is_served_and_unlisted_ones_are_not(client):
    """Listed routes never 405; unlisted ones 404/405."""
    for r in ROUTES:
        path = _sample(r.pattern)
        assert re.fullmatch(r.pattern, path), (r.id, path)
        status, _, _ = client.req(r.method, path, body={} if r.method != "GET" else None)
        assert status != 405, (r.id, status)
    listed = {(r.method, _sample(r.pattern)) for r in ROUTES}
    for method in ("GET", "POST", "PATCH", "DELETE"):
        for path in ("/api/desk", "/api/inbox", "/api/shelves", "/api/config", "/api/channels",
                     "/api/models", "/api/ask", "/api/nothing-here"):
            status, _, _ = client.req(method, path, body={} if method != "GET" else None)
            if (method, path) not in listed:
                assert status in (404, 405), (method, path, status)
