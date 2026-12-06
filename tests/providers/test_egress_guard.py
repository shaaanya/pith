"""A call guard sees every public method of a remote backend and can refuse it."""
import pytest

from pith.providers import egress


class Fake:
    name, locality = "r", "remote"

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        return "g"

    def embed(self, texts):
        return "e"

    def rerank(self, query, docs):
        return "rr"

    def describe(self, images, prompt, *, max_tokens=None):
        return "d"

    def transcribe(self, path, language=None):
        return "t"

    def read(self, image):
        return "o"


ARGS = {"generate": ([{"role": "user", "content": "x"}],), "embed": (["x"],),
        "rerank": ("q", ["d"]), "describe": ([], "p"), "transcribe": ("f",), "read": ("f",)}


@pytest.fixture(autouse=True)
def _no_guard():
    yield
    egress.install_guard(None)


def test_guard_sees_every_port_method_and_can_refuse():
    b = egress.wrap_remote(Fake())
    seen = []

    def guard(backend, method, call, args, kwargs):
        seen.append(method)
        if method == "read":
            raise RuntimeError("refused")
        return call()

    egress.install_guard(guard)
    for m in egress.METHODS:
        if m == "read":
            with pytest.raises(RuntimeError):
                getattr(b, m)(*ARGS[m])
        else:
            assert getattr(b, m)(*ARGS[m]) is not None
    assert sorted(seen) == sorted(egress.METHODS)


def test_no_guard_calls_through():
    b = egress.wrap_remote(Fake())
    assert b.embed(["x"]) == "e"
