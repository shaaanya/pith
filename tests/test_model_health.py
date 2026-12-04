"""The notes model is down or unusable: the item is saved, flagged with the reason, and re-run later."""
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from pith import settings
from pith.domain.models import Status
from pith.pipeline import heal, runner
from pith.providers import health
from pith.providers.health import Health, probe
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, GenResult, ProviderError
from pith.providers.registry import Registry, _build
from pith.store.db import _migrations, _split, connect, migrate

TEXT = ("Weekly infra sync. We reviewed connection limits on the primary database. Dana noted that "
        "pgbouncer pools connections and cut idle sessions from 400 to 60 in the staging test. "
        "The team agreed to roll pgbouncer out to production on 12 March. ") * 2
REPLY = {"context": "Infra sync on pooling.", "entities": [], "gaps": [], "units": [
    {"type": "fact", "text": "pgbouncer pools connections and cut idle sessions from 400 to 60"}]}


class Stub:
    """A loopback server answering GET /v1/models with a fixed status and body."""

    def __init__(self, status=200, models=("gemma4:e4b",)):
        body = json.dumps({"data": [{"id": m} for m in models]}).encode()

        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body if status == 200 else b"")

            def log_message(self, *a):
                pass
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def backend(url):
    return _build("local", {"type": "openai_compat", "base_url": url, "model": "gemma4:e4b"})


@pytest.fixture(name="stub")
def stub_fixture():
    made = []

    def go(**kw):
        made.append(Stub(**kw))
        return made[-1]
    yield go
    for s in made:
        s.close()


def test_probe_ok_when_the_server_lists_the_model(stub):
    assert probe(backend(stub().url)).ok


def test_probe_down_when_the_server_is_up_but_the_model_is_not_pulled(stub):
    h = probe(backend(stub(models=("llama3",)).url))
    assert not h.ok and "gemma4:e4b" in h.detail and "not available" in h.detail


def test_probe_down_when_nothing_listens():
    s = Stub()
    s.close()  # the port is now closed: connection refused, like a stopped Ollama
    h = probe(backend(s.url))
    assert not h.ok and "unreachable" in h.detail


def test_probe_rejected_key_is_down_but_a_404_models_route_is_still_up(stub):
    assert "rejected" in probe(backend(stub(status=401).url)).detail
    assert probe(backend(stub(status=404).url)).ok  # a server without /models is not a dead server


def test_registry_model_health_is_none_without_a_model_and_cached_with_one(stub):
    h = HeuristicBackend()
    h.type = "heuristic"
    assert Registry({"h": h}, {}, {"distill": ["h"]}, False).model_health() is None
    s = stub()
    reg = Registry({"m": backend(s.url), "h": h}, {}, {"distill": ["m"]}, False)
    assert reg.model_health().ok
    s.close()
    assert reg.model_health().ok  # cached: no probe inside the ttl
    assert not reg.model_health(fresh=True).ok


class Down:
    locality, type, name = "local", "fake", "f"
    capabilities = Capabilities(text=True, context_window=8192)

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        raise ProviderError("local: <urlopen error [Errno 61] Connection refused>")


class Up(Down):
    def generate(self, messages, *, json_schema=None, max_tokens=None):
        return GenResult(json.dumps(REPLY), "m", "f")


def use(svc, model, health=None):
    h = HeuristicBackend()
    h.type = "heuristic"
    chain = {"distill": ["f"]} if model else {"distill": ["h"]}
    svc.registry = Registry({"f": model, "h": h} if model else {"h": h}, {}, chain, False)
    if health is not None:  # a fake backend has no HTTP endpoint to probe
        svc.registry.model_health = lambda **_: health


def flag_of(svc, iid):
    r = svc.inbox.get(iid)
    return r["model_state"], r["model_note"], r["model_tries"]


def submit(svc, text=TEXT):
    return svc.inbox.submit(adapter="cli", text=text, user_context="saved for the pgbouncer tool").id


def test_unreachable_model_saves_the_note_and_flags_it_pending(svc):
    use(svc, Down(), Health(False, "local: unreachable (Connection refused)"))
    iid = submit(svc)
    runner.process(svc, iid)
    state, note, tries = flag_of(svc, iid)
    assert state == "pending" and "Connection refused" in note and tries == 0
    assert svc.inbox.get(iid)["source_id"]  # the content is saved and searchable all the same


def test_model_up_but_unusable_is_failed_and_counts_a_try(svc):
    use(svc, Down(), Health(True, "local: ok"))
    iid = submit(svc)
    runner.process(svc, iid)
    assert flag_of(svc, iid)[0::2] == ("failed", 1)
    runner.process(svc, iid)
    assert flag_of(svc, iid)[2] == 2


def test_a_real_model_note_clears_the_flag(svc):
    use(svc, Down(), Health(False, "down"))
    iid = submit(svc)
    runner.process(svc, iid)
    assert flag_of(svc, iid)[0] == "pending"
    use(svc, Up())
    runner.process(svc, iid)
    assert flag_of(svc, iid) == (None, None, 0)


def test_no_model_configured_and_verbatim_notes_are_never_flagged(svc):
    use(svc, None)
    iid = submit(svc)
    runner.process(svc, iid)
    assert flag_of(svc, iid)[0] is None  # the fallback is the answer when no model is configured
    use(svc, Down(), Health(False, "down"))
    short = submit(svc, "buy milk and bread")  # a short note is kept as written, no model involved
    runner.process(svc, short)
    assert flag_of(svc, short)[0] is None


def flagged_item(svc, state="pending", tries=0):
    use(svc, Down(), Health(False, "down"))
    iid = submit(svc)
    runner.process(svc, iid)
    svc.inbox.set_status(iid, Status.PROCESSED)  # the worker does this after a Processed outcome
    svc.conn.execute("UPDATE inbox_items SET model_state=?, model_tries=? WHERE id=?",
                     (state, tries, iid))
    return iid


def job_state(svc, iid):
    r = svc.conn.execute("SELECT state FROM jobs WHERE inbox_id=? ORDER BY rowid DESC", (iid,)).fetchone()
    return r and r["state"]


def test_heal_requeues_when_the_model_is_back_and_not_before(svc):
    iid = flagged_item(svc)
    svc.registry.model_health = lambda **_: Health(False, "down")
    assert heal.heal(svc) == 0 and svc.inbox.get(iid)["status"] == "processed"
    svc.registry.model_health = lambda **_: Health(True, "ok")
    assert heal.heal(svc) == 1
    assert svc.inbox.get(iid)["status"] == "pending" and job_state(svc, iid) == "pending"
    assert heal.heal(svc) == 0  # already queued: not queued twice


def test_heal_stops_after_max_tries_but_the_flag_stays(svc):
    iid = flagged_item(svc, "failed", heal.MAX_TRIES)
    svc.registry.model_health = lambda **_: Health(True, "ok")
    assert heal.heal(svc) == 0 and flag_of(svc, iid)[0] == "failed"


def test_heal_clears_flags_when_no_model_is_configured_any_more(svc):
    iid = flagged_item(svc)
    svc.registry.model_health = lambda **_: None
    assert heal.heal(svc) == 0 and flag_of(svc, iid) == (None, None, 0)


def test_heal_never_raises(svc):
    flagged_item(svc)

    def boom(**_):
        raise RuntimeError("probe exploded")
    svc.registry.model_health = boom
    assert heal.heal(svc) == 0


def test_migration_011_flags_items_already_saved_by_a_fallback(tmp_path):
    conn = connect(tmp_path / "a.db")
    for v, sql in _migrations():
        if v <= 10:
            for stmt in _split(sql):
                conn.execute(stmt)
    conn.execute("PRAGMA user_version=10")
    now = "2026-11-30T00:00:00Z"
    for i, by in (("A", "heuristic:heuristic"), ("B", "local:gemma4:e4b"), ("C", "links:regex")):
        conn.execute("INSERT INTO sources(id) VALUES (?)", (f"S{i}",))
        conn.execute("INSERT INTO inbox_items(id, adapter, submitted_at, status, updated_at, source_id)"
                     " VALUES (?,?,?,?,?,?)", (f"I{i}", "cli", now, "processed", now, f"S{i}"))
        conn.execute("INSERT INTO knowledge_items(id, kind, provenance, source_id, extracted_by,"
                     " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                     (f"K{i}", "note", "stated", f"S{i}", by, now, now))
    migrate(conn)
    got = {r["id"]: r["model_state"] for r in conn.execute("SELECT id, model_state FROM inbox_items")}
    assert got == {"IA": "pending", "IB": None, "IC": "pending"}


@pytest.mark.parametrize("listed, ok, hint", [("pith-claude\n", True, "ok"), ("other\n", False, "sbx create")])
def test_sandboxed_command_needs_its_sandbox(monkeypatch, listed, ok, hint):
    """A subscription backend is only ready when its sandbox exists; nothing is sent to the model."""
    monkeypatch.setattr(health.shutil, "which", lambda exe: f"/bin/{exe}")
    monkeypatch.setattr(health.subprocess, "run",
                        lambda argv, **_: subprocess.CompletedProcess(argv, 0, listed, ""))
    spec = settings.sub_spec("claude", "m")
    got = probe(_build("sub", spec))
    assert got.ok is ok and hint in got.detail
