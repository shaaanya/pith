"""Connectors through the real entry points: `pith run`, `pith worker --once`, `pith inbox`."""
import json
import os
import subprocess
import sys

from pith.config import load_config
from test_run import call, start, wait_for


def _home(tmp_path, out):
    home = tmp_path / "home"
    home.mkdir()
    code = "import sys; open(sys.argv[1], 'w').write(sys.argv[2])"
    (home / "config.toml").write_text(
        '[[connector]]\nname = "job"\nmatch = { prefix = "job:" }\nattempts = 1\n'
        f'command = [{json.dumps(sys.executable)}, "-c", {json.dumps(code)}, {json.dumps(str(out))}, "{{text}}"]\n',
        encoding="utf-8")
    return home


def pith(home, *args):
    """Run the CLI against `home` (HOME isolated so the real ~/Pith is never touched)."""
    env = {**os.environ, "PITH_HOME": str(home), "HOME": str(home) + "-userhome"}
    return subprocess.run([sys.executable, "-m", "pith.cli", *args], env=env, capture_output=True,
                          text=True, timeout=60, check=False)


def test_cli_submit_worker_once_inbox_and_retry(tmp_path):
    out = tmp_path / "got.txt"
    home = _home(tmp_path, out)
    assert pith(home, "submit", "job: https://x.test/jobs/1").returncode == 0
    assert pith(home, "worker", "--once").returncode == 0
    assert out.read_text() == "https://x.test/jobs/1"
    listing = pith(home, "inbox").stdout
    assert "routed:job:done" in listing and "processed" not in listing
    out.unlink()
    iid = listing.split()[0]
    assert pith(home, "retry", iid).returncode == 0
    assert pith(home, "worker", "--once").returncode == 0
    assert out.read_text() == "https://x.test/jobs/1"


def test_cli_inbox_shows_the_reason_when_a_delivery_failed(tmp_path):
    home = _home(tmp_path, tmp_path / "x")
    cfg = (home / "config.toml").read_text().replace(
        'command = [', 'command = ["/no/such/program"] # ', 1)
    (home / "config.toml").write_text(cfg, encoding="utf-8")
    pith(home, "submit", "job: https://x.test/jobs/1")
    pith(home, "worker", "--once")
    listing = pith(home, "inbox").stdout
    assert "routed:job:failed" in listing and "no/such/program" in listing


def test_pith_run_delivers_in_its_own_lane(tmp_path):
    out = tmp_path / "got.txt"
    cfg = load_config(env={"PITH_HOME": str(_home(tmp_path, out))})
    stop, t, info, err = start(cfg)
    try:
        r = call(info, "POST", "/api/inbox", {"text": "job: https://x.test/jobs/2"})
        wait_for(out.exists)
        assert out.read_text() == "https://x.test/jobs/2"
        assert call(info, "GET", f"/api/inbox/{r['id']}")["status"] == "routed"
    finally:
        stop.set()
        t.join(30)
    assert not t.is_alive() and not err
