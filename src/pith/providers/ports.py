"""Provider ports: the only provider surface domain/pipeline/retrieval code may import."""
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pith import procs


@dataclass(frozen=True)
class Capabilities:  # pylint: disable=too-many-instance-attributes  # one flag per capability
    """What a backend can do."""

    text: bool = False
    json_mode: bool = False
    vision: bool = False
    embeddings: bool = False
    rerank: bool = False
    transcribe: bool = False
    ocr: bool = False
    context_window: int = 8192


@dataclass(frozen=True)
class Usage:
    """Token counts a provider reported; a field is None when the response did not carry it."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None


def _count(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def usage_from(input_tokens, output_tokens, reasoning_tokens=None) -> Usage | None:
    """A Usage from raw response values; None when none of them is a usable count."""
    u = Usage(_count(input_tokens), _count(output_tokens), _count(reasoning_tokens))
    return u if u != Usage() else None


class Described(str):
    """An image description: the text, plus the usage the provider reported (None when unknown)."""

    usage: Usage | None

    def __new__(cls, text: str, usage: Usage | None = None):
        obj = super().__new__(cls, text)
        obj.usage = usage
        return obj


@dataclass
class GenResult:
    """Text generation output."""

    text: str
    model: str
    backend: str
    usage: Usage | None = None


@dataclass
class EmbedResult:
    """Embedding output with the model id that produced it."""

    model_id: str
    vectors: list[list[float]]
    usage: Usage | None = None


@dataclass
class TimedText:
    """A transcript segment with start/end seconds."""

    start: float
    end: float
    text: str


class Backend(Protocol):  # pylint: disable=too-few-public-methods  # marker protocol: attributes only
    """Common attributes of every backend."""

    name: str
    locality: Literal["local", "remote"]
    capabilities: Capabilities


class TextGenerator(Backend, Protocol):  # pylint: disable=too-few-public-methods  # one-method port
    """Chat/completion port."""

    def generate(self, messages: list[dict], *, json_schema: dict | None = None,
                 max_tokens: int | None = None) -> GenResult:
        """Generate a reply to the chat messages (JSON-only when a schema is given)."""


class Embedder(Backend, Protocol):  # pylint: disable=too-few-public-methods  # one-method port
    """Embedding port."""

    def embed(self, texts: list[str]) -> EmbedResult:
        """Embed each text; the result names the model."""


class Reranker(Backend, Protocol):  # pylint: disable=too-few-public-methods  # one-method port
    """Reranking port."""

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        """Relevance score of each doc for the query."""


class Transcriber(Backend, Protocol):  # pylint: disable=too-few-public-methods  # one-method port
    """Speech-to-text port."""

    def transcribe(self, path: Path, language: str | None = None) -> list[TimedText]:
        """Timed transcript of an audio file."""


class VisionDescriber(Backend, Protocol):  # pylint: disable=too-few-public-methods  # one-method port
    """Image description port."""

    def describe(self, images: list[Path], prompt: str, *, max_tokens: int | None = None) -> str:
        """Describe the images following the prompt, bounding the reply when max_tokens is set.
        A backend that knows its token usage returns a `Described`; callers use it as a str."""


class OCR(Backend, Protocol):  # pylint: disable=too-few-public-methods  # one-method port
    """Text-from-image port."""

    def read(self, image: Path) -> str:
        """Text found in the image."""


class CapabilityError(Exception):
    """Backend does not support the requested operation."""


class RemoteBlocked(Exception):
    """Remote backend used while [privacy] allow_remote is false."""


class ProviderError(Exception):
    """Backend call failed (HTTP error, timeout, bad output, non-zero exit)."""


class RateLimited(ProviderError):
    """The provider answered HTTP 429; retry later (`retry_after` seconds when it said how long)."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def rate_limited(name: str, headers, detail: str) -> RateLimited:
    """The RateLimited for a 429 reply, reading a numeric Retry-After header when present."""
    try:
        after = float((headers or {}).get("Retry-After"))
    except (TypeError, ValueError):
        after = None
    if after is not None and after < 0:
        after = None
    return RateLimited(f"{name}: HTTP 429 {detail}", after)


def run_cli(name: str, argv: list[str], timeout: float, stdin: str | None = None,
            keep: tuple[str, ...] = ()):
    """Run a local command to completion in a minimal environment (plus the `keep` variables);
    ProviderError on spawn failure, timeout or bad exit."""
    try:
        p = procs.run(argv, timeout=timeout, stdin=stdin, keep=keep)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ProviderError(f"{name}: {e}") from e
    if p.truncated:
        raise ProviderError(f"{name}: output too large")
    if p.returncode != 0:
        raise ProviderError(f"{name}: exit {p.returncode}: {p.stderr.strip()[:300]}")
    return p


def flatten_messages(messages: list[dict]) -> str:
    """Chat messages as one `role: content` text block."""
    return "\n\n".join(f"{m['role']}: {m['content']}" for m in messages)


def schema_instruction(json_schema: dict) -> str:
    """Prompt text asking for JSON-only output conforming to the schema."""
    return ("Respond with ONLY a JSON object that conforms to this JSON schema, no prose:\n"
            + json.dumps(json_schema))
