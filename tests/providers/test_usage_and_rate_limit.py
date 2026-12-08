"""Token usage parsing and typed 429 errors, against a loopback server."""
# pylint: disable=missing-function-docstring,missing-class-docstring,too-few-public-methods,unused-argument
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pith.providers.anthropic import AnthropicBackend
from pith.providers.openai_compat import OpenAICompatBackend
from pith.providers.ports import Capabilities, ProviderError, RateLimited, Usage

MSGS = [{"role": "user", "content": "hi"}]


class _Server:
    """Loopback server answering every POST with a canned (status, headers, body)."""

    def __init__(self, status=200, body=None, headers=None):
        outer = self
        self.seen = []

        class H(BaseHTTPRequestHandler):  # pylint: disable=missing-class-docstring
            def log_message(self, *a):  # pylint: disable=arguments-differ
                pass

            def do_POST(self):  # pylint: disable=invalid-name
                outer.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                raw = json.dumps(body or {}).encode()
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def __enter__(self):
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.srv.shutdown()
        self.srv.server_close()


def _chat(usage=None, text="ok"):
    out = {"model": "m", "choices": [{"message": {"content": text}}]}
    if usage is not None:
        out["usage"] = usage
    return out


def _openai(url):
    return OpenAICompatBackend.from_spec("o", {"base_url": url, "model": "m", "embed_model": "e"})


def test_openai_usage_with_reasoning_tokens():
    u = {"prompt_tokens": 11, "completion_tokens": 7,
         "completion_tokens_details": {"reasoning_tokens": 3}}
    with _Server(body=_chat(u)) as s:
        assert _openai(s.url).generate(MSGS).usage == Usage(11, 7, 3)


def test_openai_missing_or_odd_usage_is_none_or_partial():
    with _Server(body=_chat()) as s:
        assert _openai(s.url).generate(MSGS).usage is None
    with _Server(body=_chat({"prompt_tokens": "x", "completion_tokens": 5})) as s:
        assert _openai(s.url).generate(MSGS).usage == Usage(None, 5, None)
    with _Server(body=_chat("garbage")) as s:
        assert _openai(s.url).generate(MSGS).usage is None


def test_openai_embedding_usage():
    body = {"data": [{"index": 0, "embedding": [0.1]}], "usage": {"prompt_tokens": 4}}
    with _Server(body=body) as s:
        res = _openai(s.url).embed(["a"])
    assert res.usage == Usage(4, None, None)


def test_openai_max_tokens_sent_for_generate_and_describe(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    spec = {"base_url": "", "model": "m", "capabilities": ["vision"]}
    b = OpenAICompatBackend.from_spec("o", spec)
    with _Server(body=_chat()) as s:
        b.base_url = s.url
        b.generate(MSGS, max_tokens=50)
        b.describe([img], "p", max_tokens=60)
        assert [r.get("max_tokens") for r in s.seen] == [50, 60]


def test_openai_describe_reports_usage_and_stays_a_str(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    spec = {"base_url": "", "model": "m", "capabilities": ["vision"]}
    b = OpenAICompatBackend.from_spec("o", spec)
    with _Server(body=_chat({"prompt_tokens": 258, "completion_tokens": 4}, "a cat")) as s:
        b.base_url = s.url
        got = b.describe([img], "p")
    assert got == "a cat" and isinstance(got, str) and json.dumps(got) == '"a cat"'
    assert got.usage == Usage(258, 4, None)
    with _Server(body=_chat(text="a cat")) as s:
        b.base_url = s.url
        assert b.describe([img], "p").usage is None


_DATE = "Wed, 21 Oct 2026 07:28:00 GMT"


@pytest.mark.parametrize("headers,after", [({"Retry-After": "7"}, 7.0), ({}, None),
                                           ({"Retry-After": _DATE}, None)])
def test_openai_429_is_rate_limited(headers, after):
    with _Server(status=429, body={"error": "slow down"}, headers=headers) as s:
        with pytest.raises(RateLimited) as e:
            _openai(s.url).generate(MSGS)
    assert e.value.retry_after == after
    assert isinstance(e.value, ProviderError)


def test_other_http_errors_stay_plain_provider_errors():
    with _Server(status=500, body={}) as s:
        with pytest.raises(ProviderError) as e:
            _openai(s.url).generate(MSGS)
    assert not isinstance(e.value, RateLimited)


def test_ollama_native_usage_and_429():
    b = OpenAICompatBackend.from_spec("o", {"base_url": "", "model": "m", "think": False})
    with _Server(body={"message": {"content": "hi"}, "prompt_eval_count": 9, "eval_count": 2}) as s:
        b.base_url = s.url
        assert b.generate(MSGS).usage == Usage(9, 2, None)
    with _Server(status=429, headers={"Retry-After": "2"}) as s:
        b.base_url = s.url
        with pytest.raises(RateLimited):
            b.generate(MSGS)


def _anthropic(url):
    return AnthropicBackend("a", "m", "PITH_TEST_KEY", base_url=url)


def test_anthropic_usage_and_429(monkeypatch):
    monkeypatch.setenv("PITH_TEST_KEY", "k")
    ok = {"model": "m", "content": [{"type": "text", "text": "hi"}],
          "usage": {"input_tokens": 5, "output_tokens": 6}}
    with _Server(body=ok) as s:
        assert _anthropic(s.url).generate(MSGS).usage == Usage(5, 6, None)
    with _Server(body={k: v for k, v in ok.items() if k != "usage"}) as s:
        assert _anthropic(s.url).generate(MSGS).usage is None
    limited = {"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}}
    with _Server(status=429, body=limited, headers={"Retry-After": "30"}) as s:
        with pytest.raises(RateLimited) as e:
            _anthropic(s.url).generate(MSGS)
    assert e.value.retry_after == 30.0
    with _Server(status=429, body=limited) as s:
        with pytest.raises(RateLimited) as e:
            _anthropic(s.url).generate(MSGS)
    assert e.value.retry_after is None


def test_distill_chain_moves_past_rate_limited_backend():
    from pith.pipeline import distill  # pylint: disable=import-outside-toplevel
    from pith.providers.ports import GenResult  # pylint: disable=import-outside-toplevel

    class Limited:
        name, type, calls, capabilities = "lim", "x", 0, Capabilities()

        def generate(self, messages, **kw):
            Limited.calls += 1
            assert kw["max_tokens"] == distill.REPLY_TOKENS
            raise RateLimited("lim: HTTP 429", 1.0)

    class Good:
        name, type, calls, capabilities = "good", "x", 0, Capabilities()

        def generate(self, messages, **kw):
            Good.calls += 1
            return GenResult(json.dumps({"summary": "s"}), "m", "good")

    class Reg:
        @staticmethod
        def chain(_task):
            return [Limited(), Good()]

    try:
        distill.distill(Reg(), [], profile="generic", title="t", user_context="")
    except ProviderError:
        pass  # whether the reply satisfies the profile does not matter here
    assert (Limited.calls, Good.calls) == (1, 1)
