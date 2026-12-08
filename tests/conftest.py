"""Shared fixtures: a throwaway service, a queue drain and an embedder router."""
import threading

import pytest
from stubs.hash_embedder import HashEmbedder

from test_dashboard import Client
from two_homes import make_two_homes

from pith.config import load_config
from pith.dashboard.server import make_server
from pith.pipeline import runner
from pith.services import build
from pith.worker import Worker


@pytest.fixture(name="svc")
def svc_fixture(tmp_path):
    """Services over a fresh home under tmp_path."""
    return build(load_config(env={"PITH_HOME": str(tmp_path / "home")}))


@pytest.fixture
def drain():
    """Callable that runs the worker over a service until its queue is empty."""
    def go(service):
        w = Worker(service.conn, service.inbox, service.queue,
                   lambda i: runner.process(service, i))
        while w.run_once():
            pass
    return go


@pytest.fixture
def use_embedder(monkeypatch):
    """Callable routing registry.first('embed') to a HashEmbedder (or None to remove it)."""
    originals = {}

    def go(service, embedder="default"):
        emb = HashEmbedder() if embedder == "default" else embedder
        registry = service.registry
        # first call per registry wins (the real `first`); keeping the registry alive pins its id
        _, orig = originals.setdefault(id(registry), (registry, registry.first))
        monkeypatch.setattr(registry, "first", lambda task: emb if task == "embed" else orig(task))
        return emb
    return go


@pytest.fixture(name="client")
def client_fixture(svc):
    """A token client on an ephemeral dashboard server."""
    s = make_server(svc, port=0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield Client(s, token=s.token)
    s.shutdown()
    s.server_close()


@pytest.fixture(name="homes")
def homes_fixture(tmp_path, use_embedder, monkeypatch):  # pylint: disable=redefined-outer-name
    """Two colliding homes (see two_homes.py): (a, b)."""
    return make_two_homes(tmp_path, use_embedder, monkeypatch)


@pytest.fixture
def serve():
    """Callable starting a token client on an ephemeral dashboard server for a service."""
    servers = []

    def go(service):
        s = make_server(service, port=0)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return Client(s, token=s.token)
    yield go
    for s in servers:
        s.shutdown()
        s.server_close()


@pytest.fixture(autouse=True)
def fake_ytdlp_env(monkeypatch):
    """The fake yt-dlp is steered by FAKE_YTDLP_* variables, which media tools no longer inherit."""
    from pith.pipeline.extractors import media  # pylint: disable=import-outside-toplevel
    names = ("FAKE_YTDLP_INFO", "FAKE_YTDLP_LOG", "FAKE_YTDLP_MODE", "FAKE_YTDLP_SUBS", "FAKE_YTDLP_VIDEO")
    monkeypatch.setattr(media, "_KEEP", media._KEEP + names)  # pylint: disable=protected-access
