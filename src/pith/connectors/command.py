"""Command transport: run the user's program, envelope on stdin, never through a shell.

Config keys: `command` (argv list; `{text}`, `{url}`, `{id}` are replaced inside each argument),
`timeout` (seconds). Exit 0 is ok. stdout may be one JSON object
`{"v":1,"status":"ok|failed","detail":"..","data":{..}}` that overrides status, detail and data.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile

from pith.config import ConfigError

from .ports import Delivery, Envelope

_DETAIL = 500  # characters of plugin output kept as the reason
_READ = 1_000_000  # bytes read back from each stream, however much the program wrote


def _tail_line(raw: bytes) -> str:
    lines = raw.decode("utf-8", "replace").strip().splitlines()
    return lines[-1].strip() if lines else ""


class CommandTransport:
    """Runs `argv` as a child process in its own process group."""

    def __init__(self, argv: list[str], timeout: int):
        self.argv, self.timeout = argv, timeout

    @classmethod
    def from_spec(cls, spec: dict) -> CommandTransport:
        """Build from a connector table; `command` must be a non-empty list of strings."""
        argv = spec.get("command")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise ConfigError(f"connector {spec.get('name')}: command must be a list of strings")
        return cls(list(argv), int(spec.get("timeout", 900)))

    def _argv(self, env: Envelope) -> list[str]:
        subs = {"{text}": env.text or "", "{url}": env.url or "", "{id}": env.delivery_id}
        out = []
        for arg in self.argv:
            for key, val in subs.items():
                arg = arg.replace(key, val)
            out.append(arg)
        return out

    def deliver(self, env: Envelope) -> Delivery:
        """Run the program; every ordinary failure is a `failed` Delivery, never an exception."""
        environ = {**os.environ, "PITH_DELIVERY_ID": env.delivery_id, "PITH_CONNECTOR": env.connector}
        # ponytail: output goes to temp files (read back capped), so a runaway program is bounded
        # by disk only; add an RLIMIT_FSIZE wrapper if that ever matters
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                proc = subprocess.Popen(  # pylint: disable=consider-using-with  # killed on timeout
                    self._argv(env), stdin=subprocess.PIPE, stdout=out, stderr=err, env=environ,
                    start_new_session=True)
            except OSError as e:
                return Delivery("failed", f"cannot run {self.argv[0]}: {e}"[:_DETAIL])
            try:
                proc.communicate(env.to_json().encode(), timeout=self.timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                return Delivery("failed", f"timed out after {self.timeout}s")
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
            out.seek(0)
            stdout = out.read(_READ)
            err.seek(0, os.SEEK_END)
            err.seek(max(0, err.tell() - 4096))
            stderr = err.read()
        return self._result(proc.returncode, stdout, stderr)

    @staticmethod
    def _result(code: int, stdout: bytes, stderr: bytes) -> Delivery:
        text = stdout.decode("utf-8", "replace").strip()
        if text.startswith("{"):
            try:
                body = json.loads(text)
            except ValueError:
                body = None
            if (isinstance(body, dict) and body.get("status") in ("ok", "failed")
                    and (code == 0 or body["status"] == "failed")):  # JSON cannot hide a bad exit
                data = body.get("data") if isinstance(body.get("data"), dict) else None
                return Delivery(body["status"], str(body.get("detail", ""))[:_DETAIL], data)
        if code != 0:
            return Delivery("failed", f"exit {code}: {_tail_line(stderr)}"[:_DETAIL])
        return Delivery("ok", text[:_DETAIL])
