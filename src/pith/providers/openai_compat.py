"""OpenAI-wire backend (Ollama, llama.cpp server, LM Studio, vLLM, hosted OpenAI-style) via urllib.

Spec keys: type = "openai_compat"; base_url (required, e.g. http://localhost:11434/v1);
model (required); api_key_env (env var NAME holding the key, optional); locality
("local"|"remote"; default: local for a loopback host, remote for any other host);
embed_model (enables embeddings); timeout (seconds, default 120); capabilities (list of extra
Capabilities field names: json_mode, transcribe, vision, rerank, embeddings; "text" is always on;
"ocr" is rejected, there is no OpenAI-wire OCR call); transcribe_model, vision_model,
rerank_model (each defaults to model); context_window.
json_mode declared -> response_format json_schema; otherwise the schema is put in the prompt.
vision -> describe() sends the images as base64 `image_url` parts of a chat message;
rerank -> rerank() POSTs {model, query, documents} to /rerank (Jina/Cohere-style, served by
llama.cpp and vLLM) and reads results[].relevance_score.
/audio/transcriptions and /rerank are UNVERIFIED against a real server (only the in-process stubs).
Vision describe is verified against Ollama (gemma4:e4b, spec capabilities = ["vision"]).
"""
import base64
import json
import mimetypes
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from .locality import opener, resolve
from .ports import (
    Capabilities,
    CapabilityError,
    Described,
    EmbedResult,
    GenResult,
    ProviderError,
    TimedText,
    rate_limited,
    schema_instruction,
    usage_from,
)


_MAGIC = ((b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"), (b"\x89PNG", "image/png"))


def _sniff_mime(data: bytes) -> str:
    """Image type from the leading bytes, for files stored without a suffix (content-addressed blobs)."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return next((mime for magic, mime in _MAGIC if data.startswith(magic)), "image/png")


class OpenAICompatBackend:  # pylint: disable=too-many-instance-attributes  # plain spec values
    """Chat, embeddings and transcription over an OpenAI-style HTTP API."""

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments  # mirrors spec keys
    def __init__(self, name, base_url, model, api_key_env=None, locality="local",
                 embed_model=None, timeout=120, capabilities: Capabilities | None = None,
                 transcribe_model=None):
        self.name, self.base_url, self.model = name, base_url.rstrip("/"), model
        self.api_key_env, self.locality, self.embed_model = api_key_env, locality, embed_model
        self.timeout, self.transcribe_model = timeout, transcribe_model or model
        self.vision_model = self.rerank_model = model
        self.think = self.num_ctx = None  # Ollama-native chat options, see generate()
        self.temperature = None  # None: the server's default sampling; from_spec defaults to 0
        base = capabilities or Capabilities()
        self.capabilities = Capabilities(**{**base.__dict__, "text": True,
                                            "embeddings": base.embeddings or bool(embed_model)})

    @classmethod
    def from_spec(cls, name, spec):
        """Build from a config spec (see module docstring)."""
        caps = {c: True for c in spec.get("capabilities", [])}
        if "context_window" in spec:
            caps["context_window"] = spec["context_window"]
        if caps.get("ocr"):
            raise ValueError("capability 'ocr' is not implemented by openai_compat "
                             "(use a tesseract backend, or declare 'vision' to describe images)")
        if caps.get("embeddings") and not spec.get("embed_model"):
            raise ValueError("capability 'embeddings' needs embed_model")
        b = cls(name, spec["base_url"], spec["model"], spec.get("api_key_env"),
                resolve(spec, spec["base_url"]), spec.get("embed_model"),
                spec.get("timeout", 120), Capabilities(**caps), spec.get("transcribe_model"))
        b.vision_model = spec.get("vision_model") or b.model
        b.rerank_model = spec.get("rerank_model") or b.model
        b.think, b.num_ctx = spec.get("think"), spec.get("num_ctx")
        # Extraction wants repeatable output: at 0 the 14-case note eval had no blocking cases in 3 runs
        # (default sampling: 0-3 per run). Set `temperature` in the backend table to override.
        b.temperature = float(spec.get("temperature", 0.0))
        return b

    def _headers(self):
        h = {}
        if self.api_key_env:
            key = os.environ.get(self.api_key_env)
            if not key:
                raise ProviderError(f"{self.name}: env var {self.api_key_env} is not set")
            h["Authorization"] = f"Bearer {key}"
        return h

    def _call(self, path, body: bytes, content_type="application/json"):
        req = urllib.request.Request(self.base_url + path, data=body, method="POST",
                                     headers={"Content-Type": content_type, **self._headers()})
        try:
            with opener(self.locality == "local").open(req, timeout=self.timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise self._http_error(e) from e
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
            raise ProviderError(f"{self.name}: {e}") from e

    def _http_error(self, e: urllib.error.HTTPError) -> ProviderError:
        """RateLimited for HTTP 429, otherwise a ProviderError carrying the status and a body excerpt."""
        detail = repr(e.read()[:200])
        if e.code == 429:
            return rate_limited(self.name, e.headers, detail)
        return ProviderError(f"{self.name}: HTTP {e.code} {detail}")

    @staticmethod
    def _usage(data):
        """Usage from an OpenAI-style `usage` object (prompt/completion tokens), else None."""
        u = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(u, dict):
            return None
        details = u.get("completion_tokens_details")
        reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
        return usage_from(u.get("prompt_tokens", u.get("input_tokens")),
                          u.get("completion_tokens", u.get("output_tokens")), reasoning)

    def _content(self, data) -> str:
        """The reply text; a refusal (content null), a parts list or a missing field is an error."""
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"{self.name}: malformed response") from e
        if not isinstance(text, str):
            raise ProviderError(f"{self.name}: reply has no text content")
        return text

    def generate(self, messages, *, json_schema=None, max_tokens=None) -> GenResult:
        """Chat completion; a JSON schema goes in response_format or into the prompt."""
        if self.think is not None or self.num_ctx:
            return self._generate_ollama(messages, json_schema, max_tokens)
        body = {"model": self.model, "messages": list(messages)}
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if max_tokens:
            body["max_tokens"] = max_tokens
        if json_schema is not None:
            if self.capabilities.json_mode:
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": "output", "schema": json_schema, "strict": True}}
            else:
                body["messages"] = [
                    *messages, {"role": "user", "content": schema_instruction(json_schema)}]
        data = self._call("/chat/completions", json.dumps(body).encode())
        return GenResult(self._content(data), data.get("model", self.model), self.name,
                         self._usage(data))

    def _generate_ollama(self, messages, json_schema, max_tokens) -> GenResult:
        """Ollama's native /api/chat, used when the spec sets `think` and/or `num_ctx`.

        Measured on gemma4:e4b: /v1 ignores `think` (thinking models burn 70-115 s on reasoning
        tokens) while /api/chat with think=false answered the same prompt in 9 s; /v1 also keeps
        Ollama's default 4096-token context, `num_ctx` raises it. `format` (structured output) is
        501 on some runners, so the schema always goes in the prompt."""
        msgs = list(messages)
        if json_schema is not None:
            msgs.append({"role": "user", "content": schema_instruction(json_schema)})
        opts = {k: v for k, v in (("num_ctx", self.num_ctx), ("num_predict", max_tokens)) if v}
        if self.temperature is not None:  # 0 is a real setting, so it cannot go through the filter above
            opts["temperature"] = self.temperature
        body = {"model": self.model, "messages": msgs, "stream": False, "options": opts}
        if self.think is not None:
            body["think"] = bool(self.think)
        root = self.base_url.removesuffix("/v1")
        req = urllib.request.Request(root + "/api/chat", data=json.dumps(body).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        try:
            with opener(self.locality == "local").open(req, timeout=self.timeout) as r:
                data = json.loads(r.read())
            text = data["message"]["content"]
        except urllib.error.HTTPError as e:
            raise self._http_error(e) from e
        except (urllib.error.URLError, OSError, TimeoutError, ValueError, KeyError, TypeError) as e:
            raise ProviderError(f"{self.name}: {e}") from e
        usage = usage_from(data.get("prompt_eval_count"), data.get("eval_count"))
        return GenResult(text, data.get("model", self.model), self.name, usage)

    def embed(self, texts) -> EmbedResult:
        """Embed texts with embed_model."""
        if not self.embed_model:
            raise CapabilityError(f"{self.name}: no embed_model configured")
        data = self._call("/embeddings",
                          json.dumps({"model": self.embed_model, "input": texts}).encode())
        try:
            vecs = [d["embedding"] for d in sorted(data["data"], key=lambda d: d.get("index", 0))]
        except (KeyError, TypeError, AttributeError) as e:
            raise ProviderError(f"{self.name}: malformed response") from e
        if not all(isinstance(v, list) for v in vecs):
            raise ProviderError(f"{self.name}: malformed response (embedding is not a list)")
        return EmbedResult(f"{self.name}:{self.embed_model}", vecs, self._usage(data))

    def transcribe(self, path: Path, language=None) -> list[TimedText]:
        """Timed transcript through /audio/transcriptions (UNVERIFIED against a real server)."""
        if not self.capabilities.transcribe:
            raise CapabilityError(f"{self.name}: transcribe not declared")
        b = uuid.uuid4().hex
        fields = {"model": self.transcribe_model, "response_format": "verbose_json"}
        if language:
            fields["language"] = language
        parts = b"".join(
            f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            for k, v in fields.items())
        parts += (f'--{b}\r\nContent-Disposition: form-data; name="file"; '
                  f'filename="{Path(path).name}"\r\n'
                  "Content-Type: application/octet-stream\r\n\r\n").encode()
        parts += Path(path).read_bytes() + f"\r\n--{b}--\r\n".encode()
        data = self._call("/audio/transcriptions", parts, f"multipart/form-data; boundary={b}")
        segs = data.get("segments") or [{"start": 0.0, "end": 0.0, "text": data.get("text", "")}]
        return [TimedText(float(s["start"]), float(s["end"]), s["text"].strip()) for s in segs]

    def describe(self, images: list[Path], prompt: str, *,
                 max_tokens: int | None = None) -> Described:
        """Describe images through a chat message with `image_url` parts (UNVERIFIED live)."""
        if not self.capabilities.vision:
            raise CapabilityError(f"{self.name}: vision not declared")
        parts = [{"type": "text", "text": prompt}]
        for img in images:
            data = Path(img).read_bytes()
            mime = mimetypes.guess_type(str(img))[0] or _sniff_mime(data)
            b64 = base64.b64encode(data).decode()
            parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
        body = {"model": self.vision_model, "messages": [{"role": "user", "content": parts}]}
        if max_tokens:
            body["max_tokens"] = max_tokens
        data = self._call("/chat/completions", json.dumps(body).encode())
        return Described(self._content(data), self._usage(data))

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        """Relevance scores in `docs` order from a Jina-style /rerank endpoint (UNVERIFIED live)."""
        if not self.capabilities.rerank:
            raise CapabilityError(f"{self.name}: rerank not declared")
        body = {"model": self.rerank_model, "query": query, "documents": docs}
        data = self._call("/rerank", json.dumps(body).encode())
        try:
            scores = [0.0] * len(docs)
            for res in data["results"]:
                if not 0 <= (i := int(res["index"])) < len(docs):
                    raise IndexError(i)
                scores[i] = float(res["relevance_score"])
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise ProviderError(f"{self.name}: malformed response") from e
        return scores
