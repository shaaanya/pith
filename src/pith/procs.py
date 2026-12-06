"""Run a child process with a minimal environment and bounded output.

The child gets `PATH`, `LANG`, a throwaway `HOME` and cwd, and only the variables the caller names. It
runs in its own process group, which is killed when output passes the cap, on timeout, and at the end,
so no grandchild outlives the call.
"""
from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
from dataclasses import dataclass

DEFAULT_MAX_OUTPUT = 16 * 1024 * 1024  # bytes kept per stream


@dataclass
class ProcResult:
    """Outcome of `run`: exit code, captured streams (cut at the cap) and whether either was cut."""

    returncode: int
    stdout: str | bytes
    stderr: str | bytes
    truncated: bool = False


def _kill(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _read(stream, cap: int, out: list, over: threading.Event, stop) -> None:
    """Collect up to `cap` bytes; flag and stop the child when more arrives, then keep draining."""
    kept = 0
    while chunk := stream.read(65536):
        room = cap - kept
        if room > 0:
            out.append(chunk[:room])
            kept += min(room, len(chunk))
        if len(chunk) > room and not over.is_set():
            over.set()
            stop()


def _feed(stream, data: bytes) -> None:
    try:
        stream.write(data)
    except OSError:
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _environ(keep: tuple[str, ...], extra: dict[str, str] | None, home: str) -> dict[str, str]:
    env = {"PATH": os.environ.get("PATH", os.defpath),
           "LANG": os.environ.get("LANG", "C.UTF-8"), "HOME": home}
    env.update({k: os.environ[k] for k in keep if k in os.environ})
    env.update(extra or {})
    return env


# pylint: disable-next=too-many-arguments,too-many-locals
def run(argv: list[str], *, timeout: float, stdin: str | bytes | None = None,
        keep: tuple[str, ...] = (), extra: dict[str, str] | None = None,
        max_output: int = DEFAULT_MAX_OUTPUT, text: bool = True) -> ProcResult:
    """Run argv (never a shell) and return its result.

    keep: names of variables copied from this process's environment (a name set here wins over the
    temp HOME). extra: variables set explicitly. Output beyond `max_output` per stream kills the group
    and sets `truncated`. Raises OSError when the program cannot start and subprocess.TimeoutExpired
    after killing the group on timeout."""
    data = stdin.encode() if isinstance(stdin, str) else stdin
    with tempfile.TemporaryDirectory(prefix="pith-proc-") as tmp:
        # pylint: disable-next=consider-using-with  # the group is killed in the finally below
        p = subprocess.Popen(
            argv, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False, cwd=tmp,
            env=_environ(keep, extra, tmp), start_new_session=True)
        over, bufs = threading.Event(), ([], [])

        def stop():
            _kill(p.pid)

        threads = [threading.Thread(target=_read, args=(s, max_output, b, over, stop), daemon=True)
                   for s, b in zip((p.stdout, p.stderr), bufs)]
        if data is not None:
            threads.append(threading.Thread(target=_feed, args=(p.stdin, data), daemon=True))
        for t in threads:
            t.start()
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(p.pid)
            p.wait()
            raise
        finally:
            _kill(p.pid)
            for t in threads:
                t.join(timeout=5)
            p.stdout.close()
            p.stderr.close()
    out, err = (b"".join(b) for b in bufs)
    if text:
        out, err = out.decode(errors="replace"), err.decode(errors="replace")
    return ProcResult(p.returncode, out, err, over.is_set())
