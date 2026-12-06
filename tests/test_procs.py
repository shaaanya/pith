"""procs.run: minimal environment, output cap, group kill."""
import os
import subprocess
import sys
import time

import pytest

from pith import procs
from pith.connectors.command import CommandTransport
from pith.connectors.ports import Envelope
from pith.providers.cli_backend import CliBackend

PY = sys.executable
ENV = {"v": 1, "event": "saved", "delivery_id": "D1", "connector": "c", "adapter": "a", "platform": None,
       "kind": "link", "text": "t", "url": None, "user_context": None, "file": None, "submitted_at": "x"}
DUMP = "import os,json; print(json.dumps(sorted(os.environ)))"


@pytest.fixture(autouse=True)
def secrets(monkeypatch):
    for k in ("OPENAI_API_KEY", "PITH_TOKEN", "AWS_SECRET_ACCESS_KEY", "MY_API_KEY", "KEEP_ME"):
        monkeypatch.setenv(k, "s3cret")


def test_child_sees_no_secrets_and_a_temp_home():
    r = procs.run([PY, "-c", DUMP + "; print(os.environ['HOME'], os.getcwd())"], timeout=10)
    names = r.stdout.splitlines()[0]
    for bad in ("API_KEY", "PITH_", "AWS_"):
        assert bad not in names
    home, cwd = r.stdout.splitlines()[1].split()
    assert os.path.realpath(home) == os.path.realpath(cwd) and home != os.environ.get("HOME") and not os.path.exists(home)


def test_named_variables_are_kept():
    r = procs.run([PY, "-c", "import os; print(os.environ.get('KEEP_ME'), os.environ.get('MY_API_KEY'))"],
                  timeout=10, keep=("KEEP_ME",))
    assert r.stdout.split() == ["s3cret", "None"]


def test_output_flood_is_cut_and_the_child_killed():
    t = time.time()
    r = procs.run([PY, "-c", "import sys\nwhile True: sys.stdout.write('x'*65536)"], timeout=30,
                  max_output=100_000)
    assert r.truncated and len(r.stdout) == 100_000 and time.time() - t < 10


def test_stderr_flood_is_cut_too():
    r = procs.run([PY, "-c", "import sys\nwhile True: sys.stderr.write('x'*65536)"], timeout=30,
                  max_output=1000)
    assert r.truncated and len(r.stderr) == 1000


def test_timeout_kills_grandchildren(tmp_path):
    mark = tmp_path / "alive"
    code = ("import subprocess,sys,time\n"
            f"subprocess.Popen([sys.executable,'-c',\"import time;time.sleep(1.5);open({str(mark)!r},'w')\"])\n"
            "time.sleep(60)")
    with pytest.raises(subprocess.TimeoutExpired):
        procs.run([PY, "-c", code], timeout=0.5)
    time.sleep(2.5)
    assert not mark.exists()


def test_stdin_is_delivered_and_missing_program_raises():
    assert procs.run([PY, "-c", "import sys; print(sys.stdin.read().upper())"], timeout=10,
                     stdin="abc").stdout.strip() == "ABC"
    with pytest.raises(OSError):
        procs.run(["/no/such/program-xyz"], timeout=5)


def test_connector_gets_only_its_named_env():
    def deliver(env):
        t = CommandTransport([PY, "-c", DUMP], 10, env)
        return t.deliver(Envelope(**ENV)).detail

    assert "KEEP_ME" not in deliver(()) and "KEEP_ME" in deliver(("KEEP_ME",))
    assert "PITH_DELIVERY_ID" in deliver(()) and "OPENAI_API_KEY" not in deliver(())


def test_connector_output_flood_fails_the_delivery():
    d = CommandTransport([PY, "-c", "import sys\nwhile True: sys.stdout.write('x'*65536)"], 30).deliver(
        Envelope(**ENV))
    assert d.status == "failed" and "too large" in d.detail


def test_cli_backend_keeps_login_variables_and_named_env(monkeypatch):
    monkeypatch.setenv("HOME", "/home/someone")
    b = CliBackend.from_spec("c", {"command": [PY, "-c", "import os; print(os.environ['HOME'], "
                                               "os.environ.get('KEEP_ME'), os.environ.get('OPENAI_API_KEY'))"],
                                   "env": ["KEEP_ME"]})
    assert b.generate([{"role": "user", "content": "hi"}]).text == "/home/someone s3cret None"
    with pytest.raises(ValueError):
        CliBackend.from_spec("c", {"command": ["x"], "env": [1]})
