"""CommandTransport: runs a user's program with the envelope; never through a shell."""
import json
import sys
import time

from pith.connectors.command import CommandTransport
from pith.connectors.ports import Envelope


def env(text="https://x.test/1", url="https://x.test/1", delivery_id="D1", **kw):
    """An envelope with sensible defaults."""
    base = dict(v=1, event="submitted", delivery_id=delivery_id, connector="job", adapter="telegram",
                platform=None, kind="url", text=text, url=url, user_context=None, file=None,
                submitted_at="2026-11-25T10:00:00Z")
    return Envelope(**{**base, **kw})


def run(code, *args, timeout=20, e=None):
    """Deliver an envelope to `python -c code args...`."""
    return CommandTransport([sys.executable, "-c", code, *args], timeout).deliver(e or env())


def test_exit_zero_is_ok():
    assert run("pass").status == "ok"


def test_nonzero_exit_is_failed_with_code_and_last_stderr_line():
    d = run("import sys; sys.stderr.write('first\\nboom happened\\n'); sys.exit(3)")
    assert d.status == "failed"
    assert "3" in d.detail and "boom happened" in d.detail and "first" not in d.detail


def test_envelope_arrives_on_stdin_as_json():
    d = run("import sys; print(sys.stdin.read())")
    assert json.loads(d.detail)["delivery_id"] == "D1"


def test_env_vars_are_set():
    d = run("import os; print(os.environ['PITH_DELIVERY_ID'], os.environ['PITH_CONNECTOR'])")
    assert d.detail == "D1 job"


def test_placeholders_are_replaced_per_argument():
    d = run("import sys; print('|'.join(sys.argv[1:]))", "t={text}", "u={url}", "i={id}")
    assert d.detail == "t=https://x.test/1|u=https://x.test/1|i=D1"


def test_shell_metacharacters_stay_literal(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = run("import sys; print(sys.argv[1])", "{text}", e=env(text="a; touch PWNED $(id) `id`"))
    assert d.detail == "a; touch PWNED $(id) `id`"
    assert not (tmp_path / "PWNED").exists()


def test_literal_braces_survive():
    d = run("import sys; print(sys.argv[1])", '{"k": 1}')
    assert d.detail == '{"k": 1}'


def test_json_stdout_overrides_status_and_detail_and_keeps_data():
    d = run("print('{\"v\":1,\"status\":\"failed\",\"detail\":\"no\",\"data\":{\"a\":1}}')")
    assert (d.status, d.detail, d.data) == ("failed", "no", {"a": 1})


def test_non_json_stdout_is_detail_capped_at_500():
    d = run("print('x' * 2000)")
    assert d.status == "ok" and len(d.detail) == 500


def test_command_not_found_is_failed_not_raised():
    d = CommandTransport(["/no/such/program-xyz"], 5).deliver(env())
    assert d.status == "failed" and "program-xyz" in d.detail


def test_child_that_never_reads_stdin_is_ok():
    assert run("pass", e=env(text="x" * 2_000_000)).status == "ok"


def test_timeout_kills_the_whole_process_group(tmp_path):
    marker = tmp_path / "late"
    code = ("import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', "
            f"\"import time; time.sleep(3); open({str(marker)!r}, 'w').write('x')\"]); "
            "time.sleep(60)")
    t0 = time.monotonic()
    d = run(code, timeout=1)
    assert d.status == "failed" and "timed out" in d.detail
    assert time.monotonic() - t0 < 10
    time.sleep(3.5)
    assert not marker.exists()


def test_huge_stdout_is_capped():
    d = run("import sys; sys.stdout.write('y' * 5_000_000)")
    assert d.status == "ok" and len(d.detail) <= 500


def test_json_ok_cannot_hide_a_nonzero_exit():
    d = run("import sys; print('{\"v\":1,\"status\":\"ok\"}'); sys.exit(2)")
    assert d.status == "failed" and "2" in d.detail
