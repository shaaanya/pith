"""Ask over NDJSON: sources first, then the answer; errors as a last line; a gone client."""
import http.client
import json
import socket
import threading

import pytest
from test_ask import Gen, route
from test_dashboard import NOTE, Client, drain

from pith.adapters.http_ingest import load_token
from pith.dashboard import stream
from pith.dashboard.server import make_server
from pith.retrieval import ask as ask_mod

ND = {"Accept": "application/x-ndjson"}


@pytest.fixture(name="client")
def client_fixture(svc):
    """An authenticated client for a dashboard holding one processed note."""
    s = make_server(svc, port=0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    c = Client(s, load_token(svc.cfg))
    c.req("POST", "/api/inbox", {"text": NOTE})
    drain(svc)
    yield c
    s.shutdown()
    s.server_close()


def _open(client, q="Where do quokkas live?"):
    """POST /api/ask asking for NDJSON; returns the open response."""
    c = http.client.HTTPConnection("127.0.0.1", client.port, timeout=10)
    c.request("POST", "/api/ask", body=json.dumps({"q": q}).encode(),
              headers={"Host": f"127.0.0.1:{client.port}", "X-Token": client.token,
                       "Content-Type": "application/json", **ND})
    return c.getresponse()


def _lines(r):
    return [json.loads(x) for x in r.read().splitlines() if x.strip()]


class Held(Gen):  # pylint: disable=too-few-public-methods  # a generator that waits to be released
    """Answers only once `go` is set, so the test can read the sources line first."""

    def __init__(self, reply):
        super().__init__(reply)
        self.go = threading.Event()

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        assert self.go.wait(10)
        return super().generate(messages, json_schema=json_schema, max_tokens=max_tokens)


def test_ndjson_sends_sources_before_the_answer(client, svc):
    """The retrieved line arrives while the model is still writing; the answer line follows."""
    g = Held("They live on Rottnest Island [1].")
    route(svc, g)
    r = _open(client)
    assert r.status == 200 and r.getheader("Content-Type") == "application/x-ndjson"
    assert r.getheader("Content-Length") is None and r.getheader("Connection") == "close"
    assert r.getheader("X-Content-Type-Options") == "nosniff"
    first = json.loads(r.fp.readline())
    assert first["type"] == "retrieved" and first["retrieved"] and not g.prompts
    assert first["mode"] == "retrieval-only" and first["interpretation"] is None
    g.go.set()
    rest = _lines(r)
    assert [x["type"] for x in rest] == ["answer"]
    assert rest[0]["mode"] == "answer" and rest[0]["citations"] == [1]
    assert rest[0]["retrieved"] == first["retrieved"]


def test_ndjson_without_a_model_is_retrieval_only(client, svc):
    """No answer backend: two lines, and the answer line keeps the excerpts only."""
    route(svc)
    out = _lines(_open(client))
    assert [x["type"] for x in out] == ["retrieved", "answer"]
    assert out[1]["mode"] == "retrieval-only" and "No model is set up" in out[1]["message"]
    assert out[1]["retrieved"][0]["note_id"]


def test_ndjson_error_after_headers_is_a_last_line(client, svc, monkeypatch):
    """A failure once the stream started becomes an error line, never a traceback."""
    route(svc, Gen("x [1]."))

    def boom(*_a, **_k):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(ask_mod, "answer", boom)
    r = _open(client)
    raw = r.read()
    out = [json.loads(x) for x in raw.splitlines()]
    assert r.status == 200 and [x["type"] for x in out] == ["retrieved", "error"]
    assert out[1]["message"] and b"secret detail" not in raw and b"Traceback" not in raw


def test_ndjson_bad_question_is_still_a_plain_400(client):
    """Validation runs before any header: an empty question is a JSON 400."""
    st, body, _ = client.req("POST", "/api/ask", {"q": " "}, headers=ND)
    assert st == 400 and "q must be" in body["error"]


def test_plain_json_stays_the_default(client):
    """Without the Accept header the endpoint answers with one JSON object, as before."""
    st, body, r = client.req("POST", "/api/ask", {"q": "Where do quokkas live?"})
    assert st == 200 and r.getheader("Content-Type") == "application/json" and body["retrieved"]


def test_gone_spots_a_closed_peer():
    """An open idle socket is still there; once the peer closes, it reads as gone."""
    a, b = socket.socketpair()
    try:
        assert not stream._gone(a)  # pylint: disable=protected-access
        b.close()
        assert stream._gone(a)  # pylint: disable=protected-access
    finally:
        a.close()
