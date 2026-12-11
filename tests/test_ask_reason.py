"""Ask reports why no answer was written, where each sentence sits, where a passage came from,
and keeps the question out of the server's logs."""
# pylint: disable=missing-function-docstring
from types import SimpleNamespace

from test_ask import Gen, route
from test_ask import loaded_fixture  # noqa: F401  # pylint: disable=unused-import  # the `loaded` fixture
from test_dashboard import NOTE, client_fixture, srv_fixture  # noqa: F401  # pylint: disable=unused-import

from pith.providers.ports import ProviderError
from pith.retrieval import ask as ask_mod
from pith.retrieval.ask import answer, ask, retrieve
from pith.retrieval.faithful import check


def reason(svc, *gens, allow_remote=False, q="oligopoly equilibrium", stop=None):
    route(svc, *gens, allow_remote=allow_remote)
    return answer(svc, retrieve(svc, q), stop=stop).reason


def test_every_missing_answer_has_one_reason(loaded):
    assert ask(loaded, "zzzqqq").reason == "no_results"
    assert reason(loaded) == "no_model"
    assert reason(loaded, Gen("x [1]", "cloud", locality="remote")) == "remote_blocked"
    assert reason(loaded, Gen(ProviderError("down"))) == "model_failed"
    assert reason(loaded, Gen("Ungrounded.")) == "ungrounded"
    assert reason(loaded, Gen("I cannot answer from the saved excerpts.")) == "declined"
    assert reason(loaded, Gen("Works [1]."), stop=lambda: True) == "stopped"
    assert reason(loaded, Gen("Works [1].")) is None
    assert reason(loaded, Gen("Works [1]."), allow_remote=True) is None


def test_an_abstention_names_itself(loaded, monkeypatch, use_embedder):
    use_embedder(loaded, None)
    monkeypatch.setattr(ask_mod, "ABSTAIN_COVERAGE", 0.9)
    route(loaded, Gen("Works [1]."))
    a = ask(loaded, "oligopoly pricing zebra")
    assert a.abstained and a.reason == "abstained" and a.mode == "retrieval-only"


def test_a_later_backend_clears_an_earlier_failure(loaded):
    route(loaded, Gen(ProviderError("down"), "a"), Gen("Works [1].", "b"))
    a = ask(loaded, "oligopoly")
    assert a.mode == "answer" and a.reason is None


def test_sentence_offsets_slice_the_exact_answer_text():
    ex = [SimpleNamespace(n=1, text="Cats sleep a lot. Dogs bark often. Birds sing at dawn.")]
    text = "Cats sleep a lot [1].  Dogs bark often [1].\nBirds sing at dawn [1]."
    got = check(text, ex)
    assert [text[v["start"]:v["end"]] for v in got] == [
        "Cats sleep a lot [1].", "Dogs bark often [1].", "Birds sing at dawn [1]."]


def test_passages_carry_how_they_were_made(loaded):
    kinds = {"vid": "video", "img": "image"}
    def hit(loc, src, item=None):
        return SimpleNamespace(item_id=item, locator=loc, source_id=src)

    got = [ask_mod._origin(h, kinds) for h in (  # pylint: disable=protected-access
        hit("t=3", "vid"), hit("vision", "img"), hit("ocr", "img"), hit("page=2", "x"),
        hit("description", "x"), hit("t=3", "vid", item="n1"))]
    assert [g[0] for g in got] == ["asr", "vision_description", "ocr", "source_text",
                                   "author_caption", None]
    assert got[1][1] == "an AI description of the image or frame"
    a = ask(loaded, "oligopoly equilibrium")
    assert {e.origin for e in a.retrieved} <= {None, "source_text"}


def test_the_question_never_reaches_the_server_log(client, svc, capfd):
    route(svc, Gen("Works [1]."))
    client.req("POST", "/api/inbox", {"text": NOTE})
    needle = "zanzibarmoonrock"
    client.req("POST", "/api/ask", {"q": f"{needle} oligopoly"})
    client.req("GET", f"/api/search?q={needle}")
    client.req("POST", "/api/ask", {"q": f"{needle} streamed"},
               headers={"Accept": "application/x-ndjson"})
    seen = capfd.readouterr()
    assert needle not in seen.out + seen.err
