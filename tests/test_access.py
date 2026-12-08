"""Knowledge-access layer: scope resolution, scoped search, source reads and deterministic compare."""
import pytest
from stubs.concept_embedder import ConceptEmbedder

from pith import access
from pith.access import Scope
from pith.pipeline import runner
from pith.retrieval.search import search_ex
from pith.store import shelves

NASH = "Firms in an oligopoly reach a Nash equilibrium when no firm gains by changing its price alone."
RIVALS = "Rivals watching each other's pricing sometimes settle into a strategic standoff."
BREAD = "Sourdough bread needs a patient starter and a long fermentation."
QUERY = "Nash equilibrium oligopoly pricing"


def put(svc, text):
    """Process one text and return the ids of every knowledge item made from it."""
    runner.process(svc, svc.inbox.submit(adapter="t", text=text).id)
    src = svc.conn.execute("SELECT id FROM sources ORDER BY fetched_at DESC, rowid DESC").fetchone()["id"]
    return [r["id"] for r in svc.conn.execute(
        "SELECT id FROM knowledge_items WHERE source_id=? AND deleted_at IS NULL", (src,))]


@pytest.fixture(name="world")
def world_fixture(svc, use_embedder):
    """Three sources: the best match (out of scope), a weaker one, and an unrelated one."""
    use_embedder(svc, ConceptEmbedder())
    w = {"nash": put(svc, NASH), "rivals": put(svc, RIVALS), "bread": put(svc, BREAD)}
    shelf = shelves.create_shelf(svc.conn, "Econ", "market theory")["id"]
    svc.conn.execute("INSERT INTO desk_groups(id,title,position) VALUES ('g1','Mine',0)")
    svc.conn.execute("INSERT INTO topics(id,name) VALUES ('t1','pricing')")
    for pos, i in enumerate(w["rivals"]):
        svc.conn.execute("UPDATE knowledge_items SET shelf_id=? WHERE id=?", (shelf, i))
        svc.conn.execute("INSERT INTO desk_group_items VALUES ('g1',?,?)", (i, pos))
        svc.conn.execute("INSERT INTO item_topics VALUES (?, 't1')", (i,))
    svc.conn.commit()
    return {**w, "shelf": shelf, "rivals_set": set(w["rivals"])}


def scopes(w):
    return {"shelf": Scope(shelves=(w["shelf"],)), "group": Scope(group="g1"),
            "topic": Scope(topic="pricing"), "ids": Scope(item_ids=tuple(w["rivals"]))}


def test_corpus_has_the_out_of_scope_item_as_best_match(svc, world):
    res = search_ex(svc, QUERY)
    items = [h for h in res.hits if h.item_id]
    assert res.mode == "hybrid" and items[0].item_id in world["nash"]
    assert res.hits[0].matched_by == ("keyword", "meaning")


@pytest.mark.parametrize("name", ["shelf", "group", "topic", "ids"])
def test_scoped_search_returns_only_in_scope_items(svc, world, name):
    for mode_embedder in (True, False):
        if not mode_embedder:
            svc.registry.first = lambda task: None
        res = access.search(svc, QUERY, scopes(world)[name])
        hits = res.hits
        assert res.mode == ("hybrid" if mode_embedder else "fts")
        assert hits and {h.item_id for h in hits} <= world["rivals_set"]


@pytest.mark.parametrize("name", ["shelf", "group", "topic", "ids"])
def test_scope_resolves_to_its_members(svc, world, name):
    assert {m["id"] for m in access.members(svc, scopes(world)[name])} == world["rivals_set"]


def test_empty_and_combined_scopes(svc, world):
    assert access.search(svc, QUERY, Scope(item_ids=())).hits == []
    both = Scope(shelves=(world["shelf"],), item_ids=tuple(world["nash"]))
    assert access.search(svc, QUERY, both).hits == [] and access.members(svc, both) == []
    assert set(world["nash"] + world["rivals"] + world["bread"]) <= {m["id"] for m in access.members(svc)}


def test_unknown_group_and_shelf_raise_keyerror(svc, world):
    with pytest.raises(KeyError):
        access.search(svc, QUERY, Scope(group="nope"))
    with pytest.raises(KeyError):
        access.members(svc, Scope(shelves=("nope",)))


def test_http_route_returns_same_hits_as_access(svc, client, world):
    for name, params in {"shelf": f"shelf={world['shelf']}", "group": "group=g1",
                         "ids": f"ids={','.join(world['rivals'])}"}.items():
        _, body, _ = client.req("GET", f"/api/search?q=Nash+equilibrium+pricing&{params}")
        want = {h.item_id for h in access.search(svc, "Nash equilibrium pricing", scopes(world)[name]).hits}
        assert {h["item_id"] for h in body["hits"]} == want <= world["rivals_set"]
    status, _, _ = client.req("GET", "/api/search?q=x&group=nope")
    assert status == 404


def test_unscoped_http_search_is_unchanged(svc, client, world):
    _, body, _ = client.req("GET", "/api/search?q=Nash+equilibrium+pricing")
    assert [h for h in body["hits"] if h["item_id"]][0]["item_id"] in world["nash"]
    assert set(body) == {"mode", "warnings", "egress", "hits"}


def test_reads_return_existing_shapes(svc, world):
    assert access.read_note(svc, world["nash"][0])["id"] == world["nash"][0]
    assert isinstance(access.related(svc, world["nash"][0]), list)
    assert [s["id"] for s in access.list_shelves(svc)].count(world["shelf"]) == 1
    assert access.list_groups(svc)[0]["id"] == "g1"
    assert access.list_topics(svc)[0]["name"] == "pricing"
    with pytest.raises(KeyError):
        access.read_note(svc, "missing")


def test_read_source_spans(svc, world):
    sid = svc.conn.execute("SELECT source_id FROM knowledge_items WHERE id=?",
                           (world["nash"][0],)).fetchone()["source_id"]
    full = access.read_source(svc, sid)
    assert full["segments"] and access.read_source(svc, world["nash"][0])["segments"] == full["segments"]
    assert access.read_source(svc, sid, (0, 1))["segments"] == full["segments"][:1]
    with pytest.raises(ValueError):
        access.read_source(svc, sid, (3, 3))
    with pytest.raises(KeyError):
        access.read_source(svc, "missing")


class NoBackend:
    """Registry stand-in that fails on any use."""

    def __getattr__(self, name):
        raise AssertionError(f"compare touched registry.{name}")


def test_compare_flags_numeric_disagreement_without_a_backend(svc):
    a = put(svc, "Acme revenue grew 12 percent in 2023 across the retail segment.")[0]
    b = put(svc, "Acme revenue grew 15 percent in 2023 across the retail segment.")[0]
    svc.registry = NoBackend()
    out = access.compare(svc, [a, b])
    d = out["pairs"][0]["differs"]
    assert d and d[0]["numbers_only_a"] == ["12"] and d[0]["numbers_only_b"] == ["15"]
    assert d[0]["dates_only_a"] == [] and d[0]["dates_only_b"] == []


def test_compare_reports_date_difference(svc):
    a = put(svc, "The Orion launch happened on 2023-03-04 from the coastal site.")[0]
    b = put(svc, "The Orion launch happened on March 9, 2023 from the coastal site.")[0]
    d = access.compare(svc, [a, b])["pairs"][0]["differs"]
    assert d and d[0]["dates_only_a"] == ["2023-03-04"] and d[0]["dates_only_b"] == ["2023-03-09"]


def test_compare_restatement_and_unrelated_pair_are_not_flagged(svc):
    a = put(svc, "Acme revenue grew 12 percent in 2023 across the retail segment.")[0]
    b = put(svc, "Across the retail segment, Acme revenue grew 12 percent in 2023.")[0]
    c = put(svc, "Sourdough starters need feeding every 12 hours in warm kitchens.")[0]
    out = access.compare(svc, [a, b, c])
    assert out["pairs"][0]["aligned"] and out["pairs"][0]["differs"] == []
    assert out["pairs"][1]["differs"] == [] and out["pairs"][2]["differs"] == []


def test_compare_validates_ids(svc):
    with pytest.raises(ValueError):
        access.compare(svc, ["a"])
    with pytest.raises(KeyError):
        access.compare(svc, ["a", "b"])
