"""Job max runtime and the no-heuristic-fallback switch."""
# pylint: disable=missing-function-docstring,missing-class-docstring,too-few-public-methods
import json
import threading
import time

import pytest

from pith.config import ConfigError, load_config
from pith.pipeline import runner
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, GenResult, RateLimited
from pith.providers.registry import Registry
from pith.services import build
from pith.worker import Worker


def _cfg(tmp_path, **limits):
    cfg = load_config(env={"PITH_HOME": str(tmp_path)})
    cfg.max_runtime, cfg.lease_seconds = limits.get("max_runtime", 0), 3
    return cfg


def _lease(conn):
    return conn.execute("SELECT lease_expires_at FROM jobs").fetchone()[0]


def _hung_run(svc, hold):
    svc.inbox.submit(adapter="t", text="hello there")
    w = Worker(svc.conn, svc.inbox, svc.queue, lambda i: (hold.wait(5), runner.Processed())[1])
    w.heartbeat_seconds, w.max_runtime = 0.1, 0.3
    seen = []
    w.watchdog = seen.append
    t = threading.Thread(target=w.run_once)
    t.start()
    return w, t, seen


def test_lease_not_extended_after_max_runtime_and_job_requeued_once(tmp_path):
    svc = build(_cfg(tmp_path, max_runtime=1))
    hold = threading.Event()
    w, t, seen = _hung_run(svc, hold)
    while not seen:
        time.sleep(0.05)
    mid = _lease(svc.conn)
    time.sleep(1.5)  # lease stamps have 1s resolution: any further heartbeat would move it
    assert w.max_runtime == 0.3 and len(seen) == 1 and _lease(svc.conn) == mid
    svc.conn.execute("UPDATE jobs SET lease_expires_at='2000-01-01T00:00:00Z'")
    assert svc.queue.reclaim_expired() == 1 and svc.queue.reclaim_expired() == 0
    assert svc.conn.execute("SELECT state FROM jobs").fetchone()[0] == "pending"
    stages = [r[0] for r in svc.conn.execute("SELECT stage FROM processing_events")]
    assert stages.count("timed_out") == 1 and stages.count("lease_expired") == 1
    hold.set()
    t.join()


def test_max_runtime_off_keeps_extending(tmp_path):
    svc = build(_cfg(tmp_path))
    svc.inbox.submit(adapter="t", text="x")
    hold, first = threading.Event(), []

    def slow(_):
        first.append(_lease(svc.conn))
        time.sleep(0.8)
        hold.set()
        return runner.Processed()

    w = Worker(svc.conn, svc.inbox, svc.queue, slow)
    w.heartbeat_seconds = 0.1
    w.run_once()
    assert w.max_runtime == 0 and hold.is_set()
    stage = "SELECT 1 FROM processing_events WHERE stage='timed_out'"
    assert not svc.conn.execute(stage).fetchone()


class Limited:
    locality, type, name = "local", "fake", "lim"
    capabilities = Capabilities(text=True, context_window=8192)

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        raise RateLimited("slow down", retry_after=5)


class Good(Limited):
    def generate(self, messages, *, json_schema=None, max_tokens=None):
        return GenResult(json.dumps({"summary": "ok", "insights": []}), "m", "lim")


def _use(svc, backend, fallback):
    h = HeuristicBackend()
    h.type = "heuristic"
    svc.registry = Registry({"lim": backend, "heuristic": h}, {}, {"distill": ["lim"]}, False)
    svc.cfg.heuristic_fallback = fallback


TEXT = ("Rust ownership prevents data races at compile time. Borrowing lets code read without "
        "owning.\n\nLifetimes describe how long references stay valid in a program.")


def _run_once(svc):
    svc.inbox.submit(adapter="t", text=TEXT)
    Worker(svc.conn, svc.inbox, svc.queue, lambda i: runner.process(svc, i)).run_once()
    return svc.conn.execute("SELECT status, error FROM inbox_items").fetchone()


def _notes(svc):
    return svc.conn.execute("SELECT count(*) FROM knowledge_items").fetchone()[0]


def test_rate_limit_without_fallback_writes_no_note_and_retries(tmp_path):
    svc = build(_cfg(tmp_path))
    _use(svc, Limited(), fallback=False)
    row = _run_once(svc)
    assert row["status"] == "pending" and row["error"].startswith("waiting for AI")
    assert _notes(svc) == 0
    job = svc.conn.execute("SELECT state, attempts, run_after FROM jobs").fetchone()
    assert job["state"] == "pending" and job["run_after"]
    _use(svc, Good(), fallback=False)
    svc.conn.execute("UPDATE jobs SET run_after=NULL")
    Worker(svc.conn, svc.inbox, svc.queue, lambda i: runner.process(svc, i)).run_once()
    assert svc.conn.execute("SELECT status FROM inbox_items").fetchone()[0] == "processed"
    assert _notes(svc) == 1


def test_without_fallback_attempts_are_bounded(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.max_attempts = 2
    svc = build(cfg)
    _use(svc, Limited(), fallback=False)
    svc.inbox.submit(adapter="t", text=TEXT)
    w = Worker(svc.conn, svc.inbox, svc.queue, lambda i: runner.process(svc, i))
    for _ in range(2):
        svc.conn.execute("UPDATE jobs SET run_after=NULL")
        w.run_once()
    assert svc.conn.execute("SELECT status FROM inbox_items").fetchone()[0] == "failed"
    assert _notes(svc) == 0


def test_default_still_falls_back_to_heuristic(tmp_path):
    svc = build(_cfg(tmp_path))
    _use(svc, Limited(), fallback=True)
    assert _run_once(svc)["status"] == "processed"
    assert _notes(svc) > 0


def _load(tmp_path, body):
    f = tmp_path / "c.toml"
    f.write_text(body)
    return load_config(f, env={"PITH_HOME": str(tmp_path / "h")})


def test_config_switches(tmp_path):
    cfg = _load(tmp_path, "[models]\nheuristic_fallback = false\n[limits]\nmax_runtime = 600\n")
    assert cfg.heuristic_fallback is False and cfg.max_runtime == 600
    d = _load(tmp_path, "")
    assert d.heuristic_fallback is True and d.max_runtime == 0
    with pytest.raises(ConfigError):
        _load(tmp_path, '[models]\nheuristic_fallback = "no"\n')
