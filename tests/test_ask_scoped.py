"""Scoped Ask: zero out-of-scope excerpts through one function, and evidence-based abstention."""
# pylint: disable=missing-function-docstring,unused-argument  # `world` is a fixture used for its rows
import json

import pytest
from stubs.concept_embedder import ConceptEmbedder
from test_access import QUERY, scopes, world_fixture  # noqa: F401  # pylint: disable=unused-import  # the `world` fixture
from test_ask import Gen, route

from pith import access, cli
from pith.access import Scope
from pith.retrieval import ask as ask_mod
from pith.retrieval.ask import ABSTAIN_MESSAGE, ask, retrieve

OFF_TOPIC = (" zebra quartz harbour violin glacier lantern meadow compass velvet orchard marble"
             " falcon thistle cobalt rigging saffron")
OLD_KEYS = {"question", "mode", "retrieved", "interpretation", "citations", "invalid_citations",
            "deep_links", "generated_by", "retrieval_mode", "warnings", "egress", "message"}


@pytest.mark.parametrize("name", ["shelf", "group", "topic", "ids"])
def test_scoped_ask_shows_and_sends_only_in_scope_excerpts(svc, world, use_embedder, name):
    for hybrid in (True, False):
        g = Gen("Rivals settle into a standoff [1].")
        route(svc, g)
        use_embedder(svc, ConceptEmbedder() if hybrid else None)
        a = ask(svc, QUERY, scope=scopes(world)[name])
        assert a.retrieved and {e.item_id for e in a.retrieved} <= world["rivals_set"]
        assert a.retrieval_mode == ("hybrid" if hybrid else "fts")
        assert "changing its price" not in g.prompts[-1][-1]["content"].split("</excerpts>")[0]


def test_kind_and_since_scopes_restrict_excerpts(svc, world, use_embedder):
    route(svc)
    use_embedder(svc, None)
    only_notes = ask(svc, QUERY, scope=Scope(kind="note"))
    assert only_notes.retrieved and {e.kind for e in only_notes.retrieved} <= {"note", "summary"}
    assert not ask(svc, QUERY, scope=Scope(since="2999-01-01")).retrieved
    segments_only = Scope(kind="segment", item_ids=tuple(world["rivals"]))
    assert not ask(svc, QUERY, scope=segments_only).retrieved
    assert ask(svc, QUERY, scope=Scope(since="1970-01-01")).retrieved


def test_unscoped_ask_still_reaches_the_best_match_and_keeps_its_shape(svc, world):
    route(svc, Gen("x [1]"))
    a = ask(svc, QUERY)
    assert a.retrieved[0].item_id in world["nash"]
    assert OLD_KEYS <= set(a.to_dict()) and a.abstained is False


def test_scope_from_validates_and_empty_means_unscoped():
    assert access.scope_from(None) is None and access.scope_from({}) is None
    assert access.scope_from({"shelves": [], "group": ""}) is None
    assert access.scope_from({"shelves": ["a"], "group": "g"}) == Scope(shelves=("a",), group="g")
    for bad in ("x", {"shelves": "a"}, {"item_ids": [1]}, {"topic": 3}):
        with pytest.raises(ValueError):
            access.scope_from(bad)


def test_unknown_scope_is_a_key_error_not_an_empty_answer(svc, world):
    with pytest.raises(KeyError):
        retrieve(svc, QUERY, scope=Scope(group="nope"))


def test_http_ask_scope_matches_the_access_layer_and_rejects_bad_scopes(svc, client, world,
                                                                        use_embedder):
    route(svc)
    use_embedder(svc, ConceptEmbedder())
    for name, scope in {"ids": {"item_ids": world["rivals"]}, "group": {"group": "g1"},
                        "shelf": {"shelves": [world["shelf"]]}}.items():
        st, body, _ = client.req("POST", "/api/ask", {"q": QUERY, "scope": scope})
        assert st == 200 and OLD_KEYS <= set(body)
        assert {e["item_id"] for e in body["retrieved"]} == {
            h.item_id for h in access.search(svc, QUERY, scopes(world)[name]).hits}
    assert client.req("POST", "/api/ask", {"q": QUERY, "scope": {"group": "nope"}})[0] == 404
    assert client.req("POST", "/api/ask", {"q": QUERY, "scope": {"shelves": "x"}})[0] == 400
    _, plain, _ = client.req("POST", "/api/ask", {"q": QUERY})
    assert plain["retrieved"][0]["note_id"] in world["nash"]


def test_http_stream_ask_scoped_and_unknown_group_is_404(svc, client, world):
    route(svc)
    hdr = {"Accept": "application/x-ndjson"}
    assert client.req("POST", "/api/ask", {"q": QUERY, "scope": {"group": "nope"}}, hdr)[0] == 404
    _, raw, _ = client.req("POST", "/api/ask", {"q": QUERY, "scope": {"group": "g1"}}, hdr)
    first = json.loads(raw.decode().splitlines()[0])
    assert first["type"] == "retrieved"
    assert {e["item_id"] for e in first["retrieved"]} <= world["rivals_set"]


def test_cli_ask_flags_return_the_same_hits_as_the_access_layer(svc, world, capsys):
    home = ["--home", str(svc.cfg.home)]
    for flags, name in ((["--group", "g1"], "group"), (["--shelf", world["shelf"]], "shelf"),
                        (["--ids", ",".join(world["rivals"])], "ids")):
        cli.main([*home, "ask", "--json", "--retrieval-only", *flags, *QUERY.split()])
        got = {e["item_id"] for e in json.loads(capsys.readouterr().out)["retrieved"]}
        assert got == {h.item_id for h in access.search(svc, QUERY, scopes(world)[name]).hits}
    with pytest.raises(SystemExit, match="unknown shelf or group"):
        cli.main([*home, "ask", "--group", "nope", "x"])


def test_abstains_when_excerpts_cover_none_of_the_question(svc, world, use_embedder):
    g = Gen("Rivals [1].")
    route(svc, g)
    use_embedder(svc, None)
    a = ask(svc, "oligopoly" + OFF_TOPIC)
    assert a.abstained and a.mode == "retrieval-only" and a.retrieved
    assert a.message == ABSTAIN_MESSAGE
    assert a.support is not None and a.support < ask_mod.ABSTAIN_COVERAGE and not g.prompts
    assert not ask(svc, "oligopoly equilibrium").abstained


def test_abstention_threshold_is_what_decides(svc, world, monkeypatch, use_embedder):
    route(svc, Gen("Rivals [1]."))
    use_embedder(svc, None)
    assert not ask(svc, "oligopoly pricing zebra").abstained
    monkeypatch.setattr(ask_mod, "ABSTAIN_COVERAGE", 0.9)
    assert ask(svc, "oligopoly pricing zebra").abstained


def test_no_abstention_when_the_hit_was_found_by_meaning(svc, world, use_embedder):
    g = Gen("Firms settle into an equilibrium [1].")
    route(svc, g)
    use_embedder(svc, ConceptEmbedder())
    a = ask(svc, "payoff game theory")
    assert a.retrieval_mode == "hybrid" and a.support == 0.0
    assert a.abstained is False and a.mode == "answer" and g.prompts


def test_scoped_abstention_keeps_scope_and_calm_message(svc, world, use_embedder):
    route(svc, Gen("x [1]"))
    use_embedder(svc, None)
    a = ask(svc, "rivals" + OFF_TOPIC, scope=Scope(item_ids=tuple(world["rivals"])))
    assert a.abstained and {e.item_id for e in a.retrieved} <= world["rivals_set"]


def test_cli_prints_the_check_this_notes_for_unverified_sentences(svc, world, use_embedder,
                                                                  monkeypatch, capsys):
    route(svc, Gen("Rivals watching each other's pricing sometimes settle into a strategic "
                   "standoff [1]. Prices rose 99 percent [1]. Nobody cited this sentence."))
    use_embedder(svc, None)
    monkeypatch.setattr(cli, "_services", lambda a: svc)
    cli.main(["--home", str(svc.cfg.home), "ask", "--group", "g1", *QUERY.split()])
    lines = capsys.readouterr().out.splitlines()
    assert "  (check this against [1]: Prices rose 99 percent.)" in lines
    assert "  (check this: no source is cited: Nobody cited this sentence.)" in lines
    assert not any("Rivals watching" in x for x in lines if x.startswith("  ("))
