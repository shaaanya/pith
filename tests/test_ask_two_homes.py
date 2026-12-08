"""Tenant isolation for scoped Ask: with the Services of one home, retrieval, the generator prompt,
the streamed lines, the citation check and the abstention path never show text of another home,
even when ids, titles, shelves, groups and topics collide."""
import json

import pytest
from stubs.concept_embedder import ConceptEmbedder
from test_ask import Gen, route
from test_ask_scoped import OFF_TOPIC
from test_access_two_homes import clean, other
from two_homes import QUERY, source_of  # noqa: F401  # pylint: disable=unused-import

from pith import access, cli
from pith.access import Scope
from pith.retrieval import ask as ask_mod
from pith.retrieval.ask import ask, retrieve

NDJSON = {"Accept": "application/x-ndjson"}


def ready(home, use_embedder, reply="Firms reach a Nash equilibrium [1].", hybrid=True):
    """Route the home's answer task to a scripted generator and set its embedder; -> generator."""
    gen = Gen(reply)
    route(home.svc, gen)
    use_embedder(home.svc, ConceptEmbedder() if hybrid else None)
    return gen


def only_in(homes, pick):
    """Item ids that exist in the other home only (B has the extras)."""
    a, b = homes
    return tuple(sorted(set(b.items) - set(a.items))) if pick == "b_only" else tuple(a.items)


@pytest.fixture(name="pair", params=["a_first", "b_first"])
def pair_fixture(homes, request):
    """(home to ask, the other home); both directions."""
    a, b = homes
    return (a, b) if request.param == "a_first" else (b, a)


def scopes(home):
    """Scopes that match this home's items only, plus no scope."""
    return {"shelf": Scope(shelves=(home.shelf,)), "group": Scope(group="g1"),
            "topic": Scope(topic="pricing"), "ids": Scope(item_ids=tuple(home.items)),
            "none": None}


@pytest.mark.parametrize("name", ["shelf", "group", "topic", "ids", "none"])
@pytest.mark.parametrize("hybrid", [True, False])
def test_ask_retrieves_cites_and_prompts_only_its_home(pair, use_embedder, name, hybrid):
    """Excerpts, the generator prompt, the answer and its check carry only this home's text."""
    home, _ = pair
    gen = ready(home, use_embedder, hybrid=hybrid)
    a = ask(home.svc, QUERY, scope=scopes(home)[name])
    assert a.retrieved and a.mode == "answer" and gen.prompts
    assert a.retrieval_mode == ("hybrid" if hybrid else "fts")
    clean(home, a.to_dict())
    clean(home, gen.prompts)
    assert {e.item_id for e in a.retrieved if e.item_id} <= set(home.items)


def test_foreign_item_ids_retrieve_nothing_and_call_no_model(homes, use_embedder):
    """A scope naming only items of the other home yields no excerpts, no prompt, no egress."""
    a, _ = homes
    gen = ready(a, use_embedder)
    for ids in (only_in(homes, "b_only"), ("nope",), ()):
        ans = ask(a.svc, QUERY, scope=Scope(item_ids=ids))
        assert not ans.retrieved and ans.mode == "retrieval-only" and not ans.egress
        assert ans.message == "no matching excerpts found" and not ans.abstained
    assert not gen.prompts
    mixed = ask(a.svc, QUERY, scope=Scope(item_ids=(*only_in(homes, "b_only"), a.items[0])))
    assert {e.item_id for e in mixed.retrieved} == {a.items[0]}
    clean(a, mixed.to_dict())


def test_overlapping_ids_read_the_asked_home(homes, use_embedder):
    """The same item ids asked in each home return that home's own text."""
    a, b = homes
    for home in (a, b):
        ready(home, use_embedder)
        ans = ask(home.svc, QUERY, scope=Scope(item_ids=tuple(a.items)))
        assert ans.retrieved and f"code {home.marker}only" in ans.retrieved[0].text
        clean(home, ans.to_dict())


def test_empty_scope_makes_no_embed_or_answer_call(homes):
    """An empty id set stops before the embedder and the generator, even when both are remote."""
    a, _ = homes
    calls = []

    class Wire:  # pylint: disable=too-few-public-methods
        """Remote backend that counts any use."""

        locality, name, model_id, type = "remote", "wire", "m", "fake"

        def __getattr__(self, name):
            calls.append(name)
            raise AssertionError(name)

    a.svc.registry.first = lambda task: Wire()
    a.svc.registry.generators = lambda task: [Wire()]
    ans = ask(a.svc, QUERY, scope=Scope(item_ids=()))
    assert not calls and not ans.retrieved and not ans.egress and not ans.warnings


class Spy:  # pylint: disable=too-few-public-methods
    """Records what the citation check is given."""

    def __init__(self, real):
        self.real, self.seen = real, []

    def __call__(self, text, excerpts):
        self.seen.append([e.text for e in excerpts])
        return self.real(text, excerpts)


def test_citation_check_validates_only_against_in_scope_text(homes, use_embedder, monkeypatch):
    """A claim true only in the other home is unverified; an out-of-range marker is invalid."""
    a, b = homes
    spy = Spy(ask_mod.faithful.check)
    monkeypatch.setattr(ask_mod.faithful, "check", spy)
    reply = ('The note says "code bravoonly" [1]. The note says "code alphaonly" [1]. '
             "A third note agrees [6].")
    ready(a, use_embedder, reply=reply)
    assert len(b.items) >= 6 > len(a.items)
    ans = ask(a.svc, QUERY, scope=Scope(item_ids=tuple(b.items)))
    by_text = {v["text"]: v for v in ans.verification}
    assert by_text['The note says "code bravoonly".']["status"] == "unverified"
    bad = by_text['The note says "code bravoonly".']
    assert any("quotation not found" in r for r in bad["reasons"])
    assert by_text['The note says "code alphaonly".']["status"] == "mechanically matched"
    assert 6 in ans.invalid_citations and 6 not in ans.citations
    assert spy.seen and all(other(a) not in t.lower() for texts in spy.seen for t in texts)


def test_a_citation_only_the_other_home_could_back_discards_the_answer(homes, use_embedder):
    """With only out-of-range markers no answer survives and no excerpt of the other home shows."""
    a, _ = homes
    ready(a, use_embedder, reply="Rivals settle on code bravosecret [5].")
    ans = ask(a.svc, QUERY, scope=Scope(group="g1"))
    assert ans.mode == "retrieval-only" and ans.invalid_citations == [5] and not ans.verification
    clean(a, ans.to_dict())


def test_abstention_does_not_leak_out_of_scope_excerpts(pair, use_embedder):
    """An abstained answer returns only in-scope excerpts and never calls the generator."""
    home, _ = pair
    gen = ready(home, use_embedder, hybrid=False)
    for scope in (Scope(item_ids=tuple(home.items)), Scope(group="g1"), None):
        ans = ask(home.svc, "oligopoly" + OFF_TOPIC, scope=scope)
        assert ans.abstained and ans.retrieved and ans.message == ask_mod.ABSTAIN_MESSAGE
        clean(home, ans.to_dict())
    assert not gen.prompts


def test_unknown_or_foreign_shelf_and_group_raise(homes, use_embedder):
    """A shelf or group that exists only in the other home is unknown, not an empty answer."""
    a, b = homes
    b.svc.conn.execute("INSERT INTO desk_groups(id,title,position) VALUES ('bravo-g','B only',1)")
    b.svc.conn.commit()
    ready(a, use_embedder)
    for scope in (Scope(group="bravo-g"), Scope(shelves=("bravo-s",))):
        with pytest.raises(KeyError):
            retrieve(a.svc, QUERY, scope=scope)


def test_scope_from_foreign_ids_stays_in_the_home(homes, use_embedder):
    """A request-shaped scope naming the other home's ids retrieves nothing in this home."""
    a, _ = homes
    ready(a, use_embedder)
    foreign = list(only_in(homes, "b_only"))
    scope = access.scope_from({"item_ids": foreign, "shelves": [a.shelf], "topic": "pricing"})
    assert scope == Scope(shelves=(a.shelf,), topic="pricing", item_ids=tuple(foreign))
    assert not ask(a.svc, QUERY, scope=scope).retrieved
    assert access.scope_from({"item_ids": foreign}) == Scope(item_ids=tuple(foreign))
    assert not ask(a.svc, QUERY, scope=access.scope_from({"item_ids": foreign})).retrieved


def test_route_ask_plain_and_stream_stay_in_the_home(homes, serve, use_embedder):
    """The JSON route and the NDJSON stream carry only the served home's text."""
    a, _ = homes
    ready(a, use_embedder)
    client = serve(a.svc)
    foreign = list(only_in(homes, "b_only"))
    for scope in (None, {"group": "g1"}, {"shelves": [a.shelf]}, {"item_ids": list(a.items)}):
        body = {"q": QUERY} if scope is None else {"q": QUERY, "scope": scope}
        status, plain, _ = client.req("POST", "/api/ask", body)
        assert status == 200 and plain["retrieved"]
        clean(a, plain)
        _, raw, _ = client.req("POST", "/api/ask", body, NDJSON)
        lines = [json.loads(x) for x in raw.decode().splitlines()]
        assert [x["type"] for x in lines] == ["retrieved", "answer"]
        clean(a, raw.decode())
    for hdr in (None, NDJSON):
        status, raw, _ = client.req("POST", "/api/ask",
                                    {"q": QUERY, "scope": {"item_ids": foreign}}, hdr)
        assert status == 200
        text = raw.decode() if isinstance(raw, bytes) else json.dumps(raw)
        clean(a, text)
        assert '"retrieved": []' in text.replace('":[', '": [') or '"retrieved":[]' in text
        unknown = {"q": QUERY, "scope": {"group": "bravo-g"}}
        assert client.req("POST", "/api/ask", unknown, hdr)[0] == 404


def test_cli_ask_stays_in_the_home(homes, capsys):
    """`pith ask` over one home, JSON and plain output, never prints the other home's text."""
    a, b = homes
    home = ["--home", str(a.svc.cfg.home)]
    foreign = ",".join(only_in(homes, "b_only"))
    for flags in ([], ["--ids", ",".join(a.items)], ["--group", "g1"], ["--ids", foreign]):
        for fmt in (["--json"], []):
            cli.main([*home, "ask", "--retrieval-only", *fmt, *flags, *QUERY.split()])
            out = capsys.readouterr()
            clean(a, out.out + out.err)
    cli.main([*home, "ask", "--json", "--retrieval-only", "--ids", foreign, *QUERY.split()])
    assert not json.loads(capsys.readouterr().out)["retrieved"]
    own = ",".join(a.items)
    cli.main([*home, "ask", "--json", "--retrieval-only", "--ids", own, *QUERY.split()])
    assert {e["item_id"] for e in json.loads(capsys.readouterr().out)["retrieved"]} <= set(a.items)
    assert b.items  # the other home exists and is untouched
