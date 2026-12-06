"""Command transport: run the user's program, envelope on stdin, never through a shell.

Config keys: `command` (argv list; `{text}`, `{url}`, `{id}` are replaced inside each argument),
`timeout` (seconds), `env` (names of environment variables the program may see; it otherwise gets only
PATH, LANG and a temporary HOME). Exit 0 is ok. stdout may be one JSON object
`{"v":1,"status":"ok|failed","detail":"..","data":{..}}` that overrides status, detail and data.
"""
from __future__ import annotations

import json
import subprocess

from pith import procs
from pith.config import ConfigError

from .ports import Delivery, Envelope

_DETAIL = 500  # characters of plugin output kept as the reason
_READ = 1_000_000  # bytes read back from stdout
_MAX_OUTPUT = 8_000_000  # a program that writes more than this per stream is killed


def _tail_line(raw: bytes) -> str:
    lines = raw.decode("utf-8", "replace").strip().splitlines()
    return lines[-1].strip() if lines else ""


class CommandTransport:
    """Runs `argv` as a child process in its own process group."""

    def __init__(self, argv: list[str], timeout: int, env: tuple[str, ...] = ()):
        self.argv, self.timeout, self.env = argv, timeout, tuple(env)

    @classmethod
    def from_spec(cls, spec: dict) -> CommandTransport:
        """Build from a connector table; `command` must be a non-empty list of strings."""
        argv = spec.get("command")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise ConfigError(f"connector {spec.get('name')}: command must be a list of strings")
        env = spec.get("env", [])
        if not isinstance(env, list) or not all(isinstance(n, str) for n in env):
            raise ConfigError(f"connector {spec.get('name')}: env must be a list of variable names")
        return cls(list(argv), int(spec.get("timeout", 900)), tuple(env))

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
        extra = {"PITH_DELIVERY_ID": env.delivery_id, "PITH_CONNECTOR": env.connector}
        try:
            r = procs.run(self._argv(env), timeout=self.timeout, stdin=env.to_json(), keep=self.env,
                          extra=extra, max_output=_MAX_OUTPUT, text=False)
        except OSError as e:
            return Delivery("failed", f"cannot run {self.argv[0]}: {e}"[:_DETAIL])
        except subprocess.TimeoutExpired:
            return Delivery("failed", f"timed out after {self.timeout}s")
        if r.truncated:
            return Delivery("failed", "output too large")
        return self._result(r.returncode, r.stdout[:_READ], r.stderr[-4096:])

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
