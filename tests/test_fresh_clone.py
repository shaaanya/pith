"""A bare checkout works alone: CLI round trip and dashboard under a scrubbed environment, no hosted traces."""
import http.server
import json
import os
import re
import socket
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ("<html><head><title>Okapi facts</title></head><body><article><h1>Okapi facts</h1>"
        + "".join(f"<p>The okapi is a forest mammal of the Congo with zebra-like stripes on its legs, "
                  f"fact number {i}: okapis browse leaves, buds and fruit in dense rainforest.</p>"
                  for i in range(12))
        + "</article></body></html>").encode()
BANNED = ("pith-cloud", "pith_cloud", "accounts.db")


def _scrubbed(home):
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "VIRTUAL_ENV", "LANG", "SYSTEMROOT")}
    return {**keep, "PITH_HOME": str(home), "HOME": str(home) + "-userhome"}


def _pith(env, *args):
    return subprocess.run([sys.executable, "-m", "pith.cli", *args], env=env,
                          capture_output=True, text=True, timeout=90, check=False)


def _page_server():
    class H(http.server.BaseHTTPRequestHandler):
        """Serves the one page for any path."""

        def do_GET(self):  # pylint: disable=invalid-name
            """Answer every GET with the page."""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, *_):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_fresh_home_round_trip_and_dashboard(tmp_path):
    """init, submit (text and loopback URL), worker, search, dashboard `/` and capabilities, scrubbed env."""
    env = _scrubbed(tmp_path / "h")
    site = _page_server()
    try:
        assert _pith(env, "init").returncode == 0
        assert _pith(env, "submit", "Quokkas are small marsupials from Australia.").returncode == 0
        url = f"http://127.0.0.1:{site.server_address[1]}/okapi"
        assert _pith(env, "submit", url).returncode == 0
        assert _pith(env, "worker", "--once").returncode == 0
    finally:
        site.shutdown()
        site.server_close()
    assert "Quokkas" in _pith(env, "search", "quokkas").stdout
    assert "okapi" in _pith(env, "search", "okapi").stdout.lower()

    port = _free_port()
    cmd = [sys.executable, "-m", "pith.cli", "dashboard", "--port", str(port)]
    with subprocess.Popen(cmd, env={**env, "PYTHONUNBUFFERED": "1"},
                          stdout=subprocess.PIPE, text=True) as proc:
        try:
            token = re.search(r"token=(\S+)", proc.stdout.readline()).group(1)
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(base + "/?token=" + token, timeout=15) as r:
                assert r.status == 200 and b"<html" in r.read().lower()
            req = urllib.request.Request(base + "/api/capabilities",
                                         headers={"Authorization": "Bearer " + token})
            with urllib.request.urlopen(req, timeout=15) as r:
                caps = json.loads(r.read())
            assert caps["hosted"] is False and caps["demo"] is False
        finally:
            proc.terminate()


def test_tree_has_no_hosted_traces():
    """Source, docs, tests and frontend sources never name the hosted repo or its account store."""
    ls = ["git", "-C", str(ROOT), "ls-files", "src", "docs", "tests", "frontend/src"]
    files = subprocess.run(ls, capture_output=True, text=True, check=True).stdout.split()
    hits = []
    for rel in files:
        if rel == "tests/test_fresh_clone.py":
            continue
        try:
            text = (ROOT / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        hits += [rel for b in BANNED if b in text]
    assert not hits, hits
