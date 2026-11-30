"""The whole loop over real HTTP: model down -> item saved flagged -> model back -> heal -> real note."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from pith import run_all
from pith.config import load_config
from pith.domain.models import Status
from pith.pipeline import heal
from pith.services import build
from pith.providers.heuristic import HeuristicBackend
from pith.providers.registry import Registry, _build

TEXT = ("Weekly infra sync. We reviewed connection limits on the primary database. Dana noted that "
        "pgbouncer pools connections and cut idle sessions from 400 to 60 in the staging test. "
        "The team agreed to roll pgbouncer out to production on 12 March. ") * 2
REPLY = {"context": "Infra sync on pooling.", "entities": ["pgbouncer"], "gaps": [], "units": [
    {"type": "fact", "text": "pgbouncer pools connections and cut idle sessions from 400 to 60"}]}


class FakeOllama:
    """OpenAI-wire server on loopback. `up=False` answers 503 to everything, like a model that is
    loading or a proxy with nothing behind it; `models` is what /v1/models lists."""

    def __init__(self):
        self.up, self.models, self.chats = False, ["gemma4:e4b"], 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def _send(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                if outer.up:
                    self._send(200, {"data": [{"id": m} for m in outer.models]})
                else:
                    self._send(503, {})

            def do_POST(self):  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if not outer.up or "gemma4:e4b" not in outer.models:  # a model that is not pulled 404s
                    return self._send(503 if not outer.up else 404, {})
                outer.chats += 1
                return self._send(200, {"model": "gemma4:e4b", "choices": [
                    {"message": {"content": json.dumps(REPLY)}}]})

            def log_message(self, *a):
                pass
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"


@pytest.fixture(name="ollama")
def ollama_fixture():
    o = FakeOllama()
    yield o
    o.srv.shutdown()
    o.srv.server_close()


def wire(svc, ollama):
    h = HeuristicBackend()
    h.type = "heuristic"
    m = _build("local", {"type": "openai_compat", "base_url": ollama.url, "model": "gemma4:e4b"})
    svc.registry = Registry({"local": m, "h": h}, {}, {"distill": ["local"]}, False)


def note_by(svc, iid):
    return svc.conn.execute("SELECT extracted_by FROM knowledge_items WHERE source_id=? AND"
                            " deleted_at IS NULL LIMIT 1", (svc.inbox.get(iid)["source_id"],)).fetchone()[0]


def test_down_then_back_the_item_ends_up_with_a_real_model_note(svc, drain, ollama):
    wire(svc, ollama)
    iid = svc.inbox.submit(adapter="cli", text=TEXT, user_context="saved for the pgbouncer tool").id
    drain(svc)  # the model is down
    row = svc.inbox.get(iid)
    assert row["status"] == "processed" and row["model_state"] == "pending"
    assert "503" in row["model_note"] and note_by(svc, iid).startswith("heuristic")
    assert heal.heal(svc) == 0  # still down: nothing is requeued, nothing is lost

    ollama.up = True  # Ollama came back; heal asks for a fresh answer, not a cached "down"
    assert heal.heal(svc) == 1
    drain(svc)
    row = svc.inbox.get(iid)
    assert (row["status"], row["model_state"], row["model_note"]) == ("processed", None, None)
    assert note_by(svc, iid) == "local:gemma4:e4b" and ollama.chats >= 1
    stages = [r[0] for r in svc.conn.execute("SELECT stage FROM processing_events WHERE inbox_id=?"
                                             " ORDER BY id", (iid,))]
    assert "model" in stages and "heal" in stages  # the log tells the story: fell back, then healed
    assert heal.heal(svc) == 0  # nothing left to heal


def test_server_up_but_model_not_pulled_keeps_the_item_waiting(svc, drain, ollama):
    wire(svc, ollama)
    ollama.up, ollama.models = True, ["llama3"]
    iid = svc.inbox.submit(adapter="cli", text=TEXT).id
    drain(svc)
    assert svc.inbox.get(iid)["model_state"] == "pending"
    assert "not available" in svc.inbox.get(iid)["model_note"]
    assert heal.heal(svc) == 0  # healing does not spin while the model is still missing
    ollama.models = ["gemma4:e4b"]  # `ollama pull` finished
    assert heal.heal(svc) == 1


def test_the_watch_thread_requeues_when_the_model_returns(tmp_path, ollama, monkeypatch):
    """The thread `pith run` starts: its own services built from config.toml, a tick, no help from us."""
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text(
        f'[backends.local]\ntype = "openai_compat"\nbase_url = "{ollama.url}"\nmodel = "gemma4:e4b"\n')
    cfg = load_config(env={"PITH_HOME": str(home)})
    svc = build(cfg)
    iid = svc.inbox.submit(adapter="cli", text=TEXT).id
    svc.inbox.set_status(iid, Status.PROCESSED)
    svc.conn.execute("UPDATE inbox_items SET model_state='pending' WHERE id=?", (iid,))
    monkeypatch.setattr(run_all, "HEAL_SECONDS", 0.05)
    stop = threading.Event()
    t = threading.Thread(target=run_all._model_watch, args=(cfg, stop, [], []))  # pylint: disable=protected-access
    t.start()
    try:
        time.sleep(0.4)  # several ticks with the model down
        assert svc.inbox.get(iid)["status"] == "processed"
        ollama.up = True
        deadline = time.time() + 5
        while svc.inbox.get(iid)["status"] == "processed" and time.time() < deadline:
            time.sleep(0.05)
        assert svc.inbox.get(iid)["status"] == "pending"  # requeued by the thread
    finally:
        stop.set()
        t.join(5)
    assert not t.is_alive()


def test_a_backlog_is_healed_in_small_batches(svc, drain, ollama):
    wire(svc, ollama)
    ids = [svc.inbox.submit(adapter="cli", text=f"{TEXT} Item {i} unique marker {i}.").id for i in range(5)]
    drain(svc)
    assert all(svc.inbox.get(i)["model_state"] == "pending" for i in ids)
    ollama.up = True
    assert heal.heal(svc) == heal.BATCH  # not all five at once: a model just back is not swamped
    drain(svc)
    assert heal.heal(svc) == 2
    drain(svc)
    assert all(svc.inbox.get(i)["model_state"] is None for i in ids)
