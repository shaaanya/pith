"""A channel saved while `pith run` is up starts, reloads and stops without a restart."""
import threading
import time

import pytest

from pith import adapters, run_all, settings
from pith.adapters.base import ChannelState
from pith.config import load_config
from pith.services import build


class Fake:  # pylint: disable=too-few-public-methods
    """A channel that records which instance polled, and can be held inside poll()."""

    name = "fake"
    interval = 0.02

    def __init__(self, log, section):
        if section.get("broken"):
            raise ValueError("broken section")
        self.log, self.tag = log, section.get("tag")

    def poll(self):
        """One pass, blocked while the log's `release` is clear."""
        log = self.log
        with log.lock:
            log.active += 1
            log.most = max(log.most, log.active)
        log.release.wait(10)
        with log.lock:
            log.active -= 1
            log.polls.append((self.tag, threading.current_thread()))
        return 0


class Log:  # pylint: disable=too-few-public-methods
    """What the fake channels did."""

    def __init__(self):
        self.lock, self.release = threading.Lock(), threading.Event()
        self.release.set()
        self.active, self.most, self.polls = 0, 0, []


def until(check):
    """Wait for `check()` to become true."""
    end = time.monotonic() + 15
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


@pytest.fixture(name="running")
def _running(tmp_path, monkeypatch):
    """A live run with a dashboard and a registered, not yet configured, fake channel."""
    log, servers, ready, stop, err = Log(), [], threading.Event(), threading.Event(), []
    monkeypatch.setitem(adapters.CHANNELS, "fake", lambda svc, sec: Fake(log, sec))
    make = run_all._make_dashboard  # pylint: disable=protected-access
    monkeypatch.setattr(run_all, "_make_dashboard",
                        lambda *a: servers.append(make(*a)) or servers[-1])
    config = tmp_path / "c.toml"
    config.write_text("")
    cfg = load_config(config, env={"PITH_HOME": str(tmp_path / "home")})

    def go():
        try:
            run_all.run(cfg, port=0, stop=stop, on_ready=lambda _: ready.set())
        except BaseException as e:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            err.append(e)
            ready.set()
    thread = threading.Thread(target=go)
    thread.start()
    assert ready.wait(15) and not err

    def save(**values):
        servers[0].apply_config(settings.write_channel(cfg, "fake", values))

    assert servers[0].runs_channels is True  # what the dashboard's channel status reports
    yield log, save, cfg
    log.release.set()
    began = time.monotonic()
    stop.set()
    thread.join(20)
    assert not thread.is_alive() and not err
    assert time.monotonic() - began < 10
    assert not [t for t in threading.enumerate() if t.name.startswith("channel:")]


def test_saving_starts_reloads_and_stops_a_channel_in_one_thread(running):
    """The whole life of one channel, with a long poll in flight during the reload."""
    log, save, _ = running
    save(enabled=True, tag="one")
    until(lambda: log.polls)

    log.release.clear()
    until(lambda: log.active == 1)  # a long poll is in flight
    save(enabled=True, tag="two")
    time.sleep(0.2)
    assert log.active == 1
    log.release.set()
    until(lambda: log.polls[-1][0] == "two")
    assert log.most == 1 and len({t for _, t in log.polls}) == 1

    save(enabled=False)
    until(lambda: log.active == 0)
    time.sleep(0.2)
    count = len(log.polls)
    time.sleep(0.2)
    assert len(log.polls) == count

    save(enabled=True, tag="three")
    until(lambda: log.polls[-1][0] == "three")
    assert len({t for _, t in log.polls}) == 1


def test_shutdown_waits_for_the_poll_in_flight(running):
    """The fixture's teardown asserts the run stops cleanly."""
    log, save, _ = running
    save(enabled=True)
    log.release.clear()
    until(lambda: log.active == 1)
    threading.Timer(0.3, log.release.set).start()  # the fixture stops the run meanwhile


def test_a_save_that_cannot_be_built_is_recorded_and_the_next_one_recovers(running):
    """A bad section saved while running never takes the run down."""
    log, save, cfg = running
    save(enabled=True, broken=True)
    svc = build(cfg)
    try:
        state = ChannelState(svc.conn, "fake")
        until(lambda: "broken section" in (state.get("last_error") or ""))
    finally:
        svc.conn.close()
    save(enabled=True, broken=False, tag="fixed")
    until(lambda: log.polls and log.polls[-1][0] == "fixed")
