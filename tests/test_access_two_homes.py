"""Tenant isolation: access functions and the scoped search route, given the Services of one home,
never return data of another home, even when ids, titles, shelves, groups, topics and blobs
collide."""
import json

import pytest

from two_homes import QUERY, SHARED_BLOB, source_of

from pith import access
from pith.access import Scope
from pith.retrieval import vectors
from pith.retrieval.search import search_ex


def other(home):
    """The marker of the home that must not appear."""
    return "bravo" if home.marker == "alpha" else "alpha"


def clean(home, value):
    """The result mentions nothing of the other home."""
    text = value if isinstance(value, str) else json.dumps(value, default=repr)
    assert other(home) not in text.lower()


def own_scopes(home):
    """Scopes that match items of this home only, plus no scope."""
    return {"shelf": Scope(shelves=(home.shelf,)), "group": Scope(group="g1"),
            "topic": Scope(topic="pricing"), "ids": Scope(item_ids=tuple(home.items[:1])),
            "none": None}


@pytest.fixture(name="pair", params=["a_first", "b_first"])
def pair_fixture(homes, request):
    """(home to read, the other home); both directions."""
    a, b = homes
    return (a, b) if request.param == "a_first" else (b, a)


def test_homes_really_collide(homes):
    """The fixture really collides: same ids and title, different text and blobs."""
    a, b = homes
    assert a.items == b.items[:4] and len(b.items) == 6
    ra, rb = (h.svc.conn.execute("SELECT title, body FROM knowledge_items WHERE id=?",
                                 (h.items[0],)).fetchone() for h in homes)
    assert ra["title"] == rb["title"] and ra["body"] != rb["body"]
    sid = source_of(a, a.items[0])
    assert sid == source_of(b, b.items[0])
    assert a.shared_blob == b.shared_blob and a.blob != b.blob


@pytest.mark.parametrize("name", ["shelf", "group", "topic", "ids", "none"])
@pytest.mark.parametrize("hybrid", [True, False])
def test_search_stays_in_the_home(pair, name, hybrid):
    """Scoped and unscoped search, with and without vectors, shows only this home."""
    home, _ = pair
    if not hybrid:
        home.svc.registry.first = lambda task: None
    res = access.search(home.svc, QUERY, own_scopes(home)[name])
    assert res.hits and res.mode == ("hybrid" if hybrid else "fts")
    clean(home, [repr(h) for h in res.hits])
    clean(home, res.warnings)
    assert {h.item_id for h in res.hits if h.item_id} <= set(home.items)


def test_foreign_item_ids_return_nothing(homes):
    """Item ids that exist only in the other home match nothing."""
    a, b = homes
    only_b = tuple(set(b.items) - set(a.items))
    assert only_b
    for scope in (Scope(item_ids=only_b), Scope(item_ids=only_b, shelves=("econ",)),
                  Scope(item_ids=("x",) + only_b)):
        res = access.search(a.svc, QUERY, scope)
        assert not res.hits and access.members(a.svc, scope) == []
    mixed = access.search(a.svc, QUERY, Scope(item_ids=only_b + (a.items[0],)))
    assert {h.item_id for h in mixed.hits} <= {a.items[0]}
    clean(a, [repr(h) for h in mixed.hits])


def test_unknown_shelf_and_group_raise_and_do_not_fall_back(homes):
    """A shelf or group of the other home is unknown here and raises."""
    a, b = homes
    b.svc.conn.execute("INSERT INTO desk_groups(id,title,position) VALUES ('bravo-g','B only',1)")
    b.svc.conn.execute("INSERT INTO shelves(id,name,created_at) VALUES ('bravo-s','B shelf',?)",
                       ("2026-01-01T00:00:00Z",))
    b.svc.conn.commit()
    for scope in (Scope(group="bravo-g"), Scope(shelves=("bravo-s",)), Scope(group="nope"),
                  Scope(shelves=("nope",))):
        with pytest.raises(KeyError):
            access.search(a.svc, QUERY, scope)
        with pytest.raises(KeyError):
            access.members(a.svc, scope)


def test_members_only_own_items(pair):
    """members lists this home's items only."""
    home, _ = pair
    for scope in own_scopes(home).values():
        got = {m["id"] for m in access.members(home.svc, scope)}
        assert got and got <= set(home.items)
        clean(home, access.members(home.svc, scope))
    assert {m["id"] for m in access.members(home.svc)} == set(home.items)


def test_reads_stay_in_the_home(homes):
    """Reads return this home's text; ids of the other home are unknown."""
    a, b = homes
    only_b = (set(b.items) - set(a.items)).pop()
    note = access.read_note(a.svc, a.items[0])
    assert note["id"] == a.items[0] and "alphaonly" in json.dumps(note, default=repr)
    clean(a, note)
    clean(a, access.related(a.svc, a.items[0]))
    clean(a, access.read_source(a.svc, a.items[0]))
    assert "alphaonly" in json.dumps(access.read_source(a.svc, a.items[0]))
    for call in (access.read_note, access.related, access.read_source):
        with pytest.raises(KeyError):
            call(a.svc, only_b)
    with pytest.raises(KeyError):
        access.read_source(a.svc, source_of(b, only_b))


def test_overlapping_source_id_reads_own_text(homes):
    """The same source id reads each home's own segments."""
    a, b = homes
    sid = source_of(a, a.items[0])
    assert b.svc.conn.execute("SELECT 1 FROM sources WHERE id=?", (sid,)).fetchone()
    clean(a, access.read_source(a.svc, sid))
    clean(b, access.read_source(b.svc, sid))
    assert "bravoonly" in json.dumps(access.read_source(b.svc, sid))


def test_lists_show_only_own_names(homes):
    """Shelves, groups and topics list only this home's names."""
    a, _ = homes
    for listing in (access.list_shelves, access.list_groups, access.list_topics):
        clean(a, listing(a.svc))
    assert "alpha-topic" in json.dumps(access.list_topics(a.svc))
    assert {s["id"] for s in access.list_shelves(a.svc)} >= {"econ", "empty"}


def test_compare_stays_in_the_home(homes):
    """compare uses this home's text and rejects ids of the other home."""
    a, b = homes
    only_b = (set(b.items) - set(a.items)).pop()
    out = access.compare(a.svc, a.items)
    clean(a, out)
    assert [i["id"] for i in out["items"]] == a.items
    with pytest.raises(KeyError):
        access.compare(a.svc, [a.items[0], only_b])


def test_vector_candidates_are_masked_to_the_home(homes):
    """The vector mask never admits an owner id of the other home."""
    a, b = homes
    qv = a.svc.registry.first("embed").embed([QUERY]).vectors[0]
    model = a.svc.registry.first("embed").model_id
    only_b = set(b.items) - set(a.items)
    assert vectors.cosine_topk(a.svc.conn, model, qv, 50, "item", only=only_b) == []
    assert vectors.cosine_topk(a.svc.conn, model, qv, 50, "item", only=set()) == []
    ranked = vectors.cosine_topk(a.svc.conn, model, qv, 50, "item", only=set(b.items))
    assert {i for i, _ in ranked} == set(a.items)
    assert {i for i, _ in vectors.cosine_topk(a.svc.conn, model, qv, 50, "item")} == set(a.items)
    res = search_ex(a.svc, QUERY, item_ids=frozenset(only_b))
    assert not res.hits


class Tripwire:  # pylint: disable=too-few-public-methods
    """Remote embedder and reranker stand-in that counts every call."""

    locality, name, model_id = "remote", "tripwire", "m"

    def __init__(self):
        self.calls = []

    def embed(self, texts):
        """Record the call and fail."""
        self.calls.append(texts)
        raise RuntimeError("tripwire")

    rerank = embed


def test_empty_scope_is_nothing_and_makes_no_call(homes):
    """An empty id set returns nothing and calls no embedder or reranker."""
    a, b = homes
    wire = Tripwire()
    a.svc.registry.first = lambda task: wire
    only_b = tuple(set(b.items) - set(a.items))
    for scope in (Scope(item_ids=()), Scope(shelves=("empty",)),
                  Scope(shelves=("econ",), item_ids=()), Scope(group="g1", item_ids=only_b)):
        res = access.search(a.svc, QUERY, scope)
        assert not res.hits and not res.egress and not res.warnings
        assert access.members(a.svc, scope) == []
    assert not wire.calls
    res = access.search(a.svc, QUERY, Scope(item_ids=tuple(a.items)))  # the guard is real
    assert wire.calls and res.egress == ["tripwire"]


def test_route_search_stays_in_the_home(homes, serve):
    """The scoped /api/search route stays in the served home."""
    a, b = homes
    client = serve(a.svc)
    only_b = ",".join(set(b.items) - set(a.items))
    for params in ("", "&shelf=econ", "&group=g1", f"&ids={','.join(a.items)}", "&topic=pricing"):
        status, body, _ = client.req("GET", f"/api/search?q=Nash+equilibrium+pricing{params}")
        assert status == 200 and body["hits"]
        clean(a, body)
    for params in (f"&ids={only_b}", "&ids=,", "&shelf=empty"):
        _, body, _ = client.req("GET", f"/api/search?q=Nash+equilibrium+pricing{params}")
        assert body["hits"] == [] and body["egress"] == []
    status, _, _ = client.req("GET", "/api/search?q=x&group=nope")
    assert status == 404


def test_route_blobs_and_items_stay_in_the_home(homes, serve):
    """Blob and item routes serve only the served home's data."""
    a, b = homes
    client = serve(a.svc)
    assert client.req("GET", f"/api/blob/{a.blob}")[0] == 200
    assert client.req("GET", f"/api/blob/{b.blob}")[0] == 404
    status, body, _ = client.req("GET", f"/api/blob/{a.shared_blob}")
    assert status == 200 and body == SHARED_BLOB
    only_b = (set(b.items) - set(a.items)).pop()
    assert client.req("GET", f"/api/items/{only_b}")[0] == 404
    status, body, _ = client.req("GET", f"/api/items/{a.items[0]}")
    assert status == 200
    clean(a, body)
