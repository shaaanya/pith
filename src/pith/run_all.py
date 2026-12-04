"""`pith run`: dashboard + worker loop + one thread per enabled channel in one process, clean shutdown.

One `run` per home: <home>/run.lock is held with flock (released by the OS if we die, so no
stale-lock or PID-reuse races); metadata also identifies cooperative stop requests. Each thread owns
its SQLite connection. A settings save in the dashboard starts, reloads or stops channels without a
restart. A thread that crashes prints its traceback to stderr and stops the whole
run (RunError), so the dashboard never keeps serving a dead worker. Not included: http ingest
(use `pith serve-http`)."""
from __future__ import annotations

import sys
import threading
import traceback
from pathlib import Path

from pith.adapters import build_channel, enabled_channels
from pith.adapters.base import ChannelState, run_channel
from pith.dashboard.server import make_server
from pith.pipeline import runner
from pith.pipeline.heal import heal
from pith.services import build
from pith.run_control import POLL_SECONDS, RunError, RunLock as _Lock
from pith.worker import Worker

JOIN_SECONDS = 30
HEAL_SECONDS = 30  # how often items saved without the model are checked for a re-run


class _Threads:
    """Named worker threads that stop the whole run if any of them dies."""

    def __init__(self, stop: threading.Event):
        self.stop = stop
        self.items: list[tuple[threading.Thread, list]] = []  # (thread, [its connections])
        self.crashed: list[str] = []

    def add(self, name, fn) -> threading.Thread:
        """A thread running `fn(conns)`; a crash prints the traceback and sets `stop`."""
        conns: list = []

        def target():
            try:
                fn(conns)
            # a dead thread must take the whole run down, loudly
            except BaseException:  # noqa: BLE001  # pylint: disable=broad-exception-caught
                traceback.print_exc()
                self.crashed.append(name)
                self.stop.set()
        t = threading.Thread(target=target, name=name)
        self.items.append((t, conns))
        return t

    def join_all(self) -> None:
        """Join every started thread, then close the connections of those that stopped."""
        for t, conns in self.items:
            if not t.is_alive() and not t.ident:
                continue
            t.join(JOIN_SECONDS)
            if t.is_alive():
                print(f"warning: thread {t.name} did not stop within {JOIN_SECONDS}s; "
                      "waiting for active work to finish", file=sys.stderr)
                # Keep run.lock until shutdown is real. `pith stop` can time out
                # without falsely reporting success or admitting a second worker.
                t.join()
            for c in conns:
                c.close()


def _worker(cfg, stop, conns, live) -> None:
    """Thread body: process jobs with its own connection until `stop`. Its Services is added to
    `live` so a settings save can swap the registry."""
    s = build(cfg)
    live.append(s)
    conns.append(s.conn)
    Worker(s.conn, s.inbox, s.queue, lambda i: runner.process(s, i),
           worker_id="run").run_forever(0.5, stop)


def _model_watch(cfg, stop, conns, live) -> None:
    """Thread body: every HEAL_SECONDS re-run items that were saved while the model was away, once
    it can answer. Its Services is in `live`, so a settings save swaps its registry too."""
    s = build(cfg)
    live.append(s)
    conns.append(s.conn)
    while not stop.wait(HEAL_SECONDS):
        heal(s)


def _delivery_worker(cfg, stop, conns) -> None:
    """Thread body: the connector lane, with its own connection, so a slow plugin never delays notes."""
    from pith.connectors.deliver import DeliveryWorker  # pylint: disable=import-outside-toplevel
    s = build(cfg)
    conns.append(s.conn)
    DeliveryWorker(s.conn, s.inbox, s.queue, s.inbox.router,
                   worker_id="run-connectors").run_forever(0.5, stop)


class _Channels:
    """One thread per channel that was ever enabled in this run; the same thread serves every
    reload, so a channel never polls twice at once."""

    def __init__(self, cfg, stop: threading.Event, threads: _Threads):
        self.cfg, self.stop, self.threads = cfg, stop, threads
        self.changed: dict[str, threading.Event] = {}
        self.lock = threading.Lock()  # saves arrive on dashboard request threads

    def apply(self, *, at_start: bool = False) -> None:
        """Make the config live: signal running channels and start newly enabled ones. Every
        channel reloads, because a new secret leaves its config table unchanged."""
        with self.lock:
            if self.stop.is_set():
                return
            for event in self.changed.values():
                event.set()
            for name in enabled_channels(self.cfg):
                if name in self.changed:
                    continue
                event = self.changed[name] = threading.Event()
                self.threads.add(
                    f"channel:{name}",
                    lambda conns, n=name, e=event: self._serve(conns, n, e, at_start)).start()

    def _serve(self, conns, name, changed, at_start) -> None:
        """Thread body: run channel `name` with its own connection until `stop`. Setting
        `changed` (a settings save, or shutdown) lets the current poll end, then the channel is
        rebuilt from the config, or idles while disabled. A channel that cannot be built crashes
        the run only when started with it; after a save the error is recorded for the next one."""
        s = build(self.cfg)
        conns.append(s.conn)
        while True:
            changed.clear()
            if self.stop.is_set():
                return
            if name in enabled_channels(self.cfg):
                state = ChannelState(s.conn, name)
                try:
                    channel = build_channel(name, s)
                except (TypeError, ValueError) as e:
                    if at_start:
                        raise
                    state.set("last_error", f"{type(e).__name__}: {e}"[:500])
                else:
                    run_channel(channel, state, changed)
            changed.wait()
            at_start = False

    def close(self) -> None:
        """Wake every channel so it sees `stop`, which must be set; none starts after this."""
        with self.lock:
            for event in self.changed.values():
                event.set()


def _make_dashboard(svc, port: int):
    """Bind the dashboard server; RunError if the port is unavailable."""
    try:
        return make_server(svc, port=port)
    except OSError as e:
        raise RunError(f"port {port} in use or unavailable: {e}") from e


def run(cfg, port: int = 8777, *,  # pylint: disable=too-many-arguments  # public signature
        dashboard: bool = True, watch: bool = True,
        stop: threading.Event | None = None, on_ready=None) -> None:
    """Run dashboard, worker and watcher until `stop`; RunError if one of them crashes."""
    stop = stop or threading.Event()
    lock = _Lock(Path(cfg.home))
    threads = _Threads(stop)
    channels = _Channels(cfg, stop, threads)
    server = None
    serve_started = False
    main_svc = None
    try:
        main_svc = build(cfg)
        info: dict[str, object] = {"port": None, "token": None, "url": None}
        if dashboard:
            server = _make_dashboard(main_svc, port)
            info["port"], info["token"] = server.server_address[1], server.token
            info["url"] = f"http://127.0.0.1:{info['port']}/?token={server.token}"
        live: list = []
        if server:  # a settings save swaps the model registry of the worker too, no restart
            server.listeners.append(lambda reg: [setattr(x, "registry", reg) for x in list(live)])
            if watch:
                server.runs_channels = True
                server.listeners.append(lambda _: channels.apply())
        starts = [threads.add("worker", lambda conns: _worker(cfg, stop, conns, live)),
                  threads.add("model-watch", lambda conns: _model_watch(cfg, stop, conns, live))]
        if cfg.connectors:
            starts.append(threads.add("connectors", lambda conns: _delivery_worker(cfg, stop, conns)))
        if server:
            starts.append(threads.add("dashboard", lambda conns: server.serve_forever()))
        for t in starts:
            t.start()
            if t.name == "dashboard":
                serve_started = True
        if watch:
            channels.apply(at_start=True)
        if on_ready:
            on_ready(info)
        while not stop.wait(POLL_SECONDS):
            if lock.stop_requested():
                stop.set()
    finally:
        stop.set()
        channels.close()
        if server is not None:
            if serve_started:
                server.shutdown()
            server.server_close()
        threads.join_all()
        if main_svc is not None:
            main_svc.conn.close()
        lock.release()
    if threads.crashed:
        raise RunError(
            f"{', '.join(threads.crashed)} thread crashed (see traceback above); shutting down")
