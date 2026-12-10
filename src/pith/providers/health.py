"""Can a backend answer right now? One free request that carries no user content.

openai_compat (Ollama, llama.cpp, LM Studio, vLLM, hosted): GET {base_url}/models. When the server
lists its models, the configured one must be among them ("server up, model not pulled" is down).
anthropic: GET {base_url}/v1/models (free; needs the key). Command backends: the binary is on PATH,
and for `sbx exec` commands the named sandbox exists.
Nothing is generated, so no tokens are spent and no saved text leaves the machine. Never raises."""
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .locality import opener


@dataclass(frozen=True)
class Health:
    """`ok`: the backend can serve; `detail`: one short line the user can act on."""
    ok: bool
    detail: str


def _get(url, headers, local, timeout):
    req = urllib.request.Request(url, headers=headers)
    with opener(local).open(req, timeout=timeout) as r:
        return r.status, r.read(1_000_000)


def _models(body) -> list[str] | None:
    """Model ids from an OpenAI-style /models reply, or None when it is not that shape."""
    try:
        return [str(m["id"]) for m in json.loads(body)["data"]]
    except (ValueError, KeyError, TypeError):
        return None


def _listed(model, ids) -> bool:
    return model in ids or f"{model}:latest" in ids


def _http(b, url, headers, timeout) -> tuple[Health | None, bytes]:
    """GET `url`. (a failing Health, b"") on any problem; (None, body) when the server answered."""
    try:
        _, body = _get(url, headers, b.locality == "local", timeout)
        return None, body
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return Health(False, f"{b.name}: the server rejected the key (HTTP {e.code})"), b""
        if 300 <= e.code < 400 or e.code >= 500:
            return Health(False, f"{b.name}: the server answered HTTP {e.code}"), b""
        return None, b""  # 404 and friends: a server that does not list models is still up
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
        return Health(False, f"{b.name}: unreachable ({getattr(e, 'reason', e)})"), b""


def _openai(b, timeout) -> Health:
    key = os.environ.get(b.api_key_env) if getattr(b, "api_key_env", None) else None
    bad, body = _http(b, b.base_url + "/models", {"Authorization": f"Bearer {key}"} if key else {},
                      timeout)
    if bad:
        return bad
    ids = _models(body)
    if ids and not _listed(b.model, ids):
        return Health(False, f"{b.name}: the server is up but model {b.model!r} is not available "
                             "(not pulled?)")
    return Health(True, f"{b.name}: ok")


def _anthropic(b, timeout) -> Health:
    key = os.environ.get(b.api_key_env)
    if not key:
        return Health(False, f"{b.name}: env var {b.api_key_env} is not set")
    bad, _ = _http(b, b.base_url + "/v1/models",
                   {"x-api-key": key, "anthropic-version": b.anthropic_version}, timeout)
    return bad or Health(True, f"{b.name}: ok")


def sandbox_problem(command, timeout: float = 3.0) -> str | None:
    """For an `sbx exec` command, why its sandbox cannot be used; None when it exists or the
    command is not sandboxed. Lists sandboxes only: nothing is started or sent."""
    if list(command[:2]) != ["sbx", "exec"]:
        return None
    name = next((a for a in command[2:] if not a.startswith("-")), "")
    try:
        p = subprocess.run(["sbx", "ls", "--quiet"], capture_output=True, text=True,
                           timeout=timeout, check=True)
    except (OSError, subprocess.SubprocessError):
        return "could not list sandboxes (is `sbx` running and signed in?)"
    if name in p.stdout.split():
        return None
    return f"sandbox {name!r} does not exist; create it with `sbx create --name {name} <agent>`"


def probe(b, timeout: float = 3.0) -> Health:
    """Health of one backend. Never raises: a probe that breaks is reported as down."""
    try:
        kind = getattr(b, "type", "")
        if kind == "openai_compat":
            return _openai(b, timeout)
        if kind == "anthropic":
            return _anthropic(b, timeout)
        exe = (getattr(b, "command", None) or [None])[0] if kind == "cli" else getattr(b, "binary", None)
        if kind == "transcribe_cpp" and not Path(b.model_path).is_file():
            return Health(False, f"{b.name}: model file {b.model_path!r} not found")
        if kind in ("cli", "tesseract") and exe and not shutil.which(exe):
            return Health(False, f"{b.name}: {exe!r} is not installed")
        if kind == "cli" and (why := sandbox_problem(getattr(b, "command", []), timeout)):
            return Health(False, f"{b.name}: {why}")
        return Health(True, f"{b.name}: ok")
    except Exception as e:  # pylint: disable=broad-exception-caught  # noqa: BLE001 - a probe never aborts the caller
        return Health(False, f"{b.name}: probe failed ({type(e).__name__}: {e})")
