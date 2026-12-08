"""`pith mcp` as a real subprocess: the shared in-use lock, its release, and concurrent writers."""
import json
import os
import signal
import subprocess
import sys
import threading

import pytest
from test_access import NASH, QUERY, RIVALS, put

from pith import backup, cli

pytest.importorskip("mcp")


class Mcp:
    """A running `pith mcp` speaking newline-delimited JSON-RPC over its stdio."""

    def __init__(self, home):
        env = {**os.environ, "PITH_HOME": str(home), "HOME": str(home.parent)}
        self.p = subprocess.Popen([sys.executable, "-m", "pith.cli", "mcp"], env=env, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE)
        self.n = 0
        self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "t", "version": "0"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def call(self, method, params):
        self.n += 1
        self._send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while True:
            line = self.p.stdout.readline()
            assert line, f"server exited: {self.p.stderr.read()}"
            msg = json.loads(line)
            if msg.get("id") == self.n:
                return msg

    def search(self):
        res = self.call("tools/call", {"name": "search", "arguments": {"query": QUERY}})
        assert "error" not in res and not res["result"].get("isError"), res
        return json.loads(res["result"]["content"][0]["text"])["hits"]

    def stop(self, how=None):
        if how == "eof":
            self.p.stdin.close()
        elif how:
            self.p.send_signal(how)
        self.p.wait(timeout=20)
        for f in (self.p.stdin, self.p.stdout, self.p.stderr):
            f.close()


@pytest.fixture(name="archive")
def archive_fixture(svc, tmp_path):
    put(svc, NASH)
    return backup.backup(svc.cfg, tmp_path / "bk")


def restore(svc, archive):
    cli.main(["restore", str(archive), "--home", str(svc.cfg.home), "--force"])


def test_restore_refuses_while_mcp_runs(svc, archive):
    m = Mcp(svc.cfg.home)
    try:
        with pytest.raises(SystemExit, match="is using"):
            restore(svc, archive)
    finally:
        m.stop("eof")


@pytest.mark.parametrize("how", [signal.SIGTERM, signal.SIGKILL, "eof"])
def test_lock_is_released_when_mcp_ends(svc, archive, how):
    m = Mcp(svc.cfg.home)
    with pytest.raises(SystemExit, match="is using"):
        restore(svc, archive)
    m.stop(how)
    restore(svc, archive)


def test_crash_releases_the_lock(svc, archive):
    m = Mcp(svc.cfg.home)
    m.p.send_signal(signal.SIGSEGV)
    m.stop()
    restore(svc, archive)


def test_writer_runs_while_mcp_reads(svc):
    put(svc, RIVALS)
    m = Mcp(svc.cfg.home)
    errors, done = [], threading.Event()

    def write():
        try:
            for i in range(8):
                put(svc, f"{NASH} Variant {i} of an oligopoly pricing note.")
        except Exception as e:  # pylint: disable=broad-except
            errors.append(e)
        finally:
            done.set()

    t = threading.Thread(target=write)
    t.start()
    try:
        counts = []
        while not done.is_set():
            counts.append(len(m.search()))
        counts.append(len(m.search()))
    finally:
        t.join()
        m.stop("eof")
    assert not errors and counts[-1] >= counts[0] >= 1
    assert counts == sorted(counts)
