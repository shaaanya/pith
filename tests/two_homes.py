"""Two separate homes (own database and blob store) built to collide: the same item, source,
shelf, group and topic ids, the same titles and one shared blob, but different text. Each home
carries a marker word, so a leak shows as the other home's marker in any result."""
from types import SimpleNamespace

from stubs.concept_embedder import ConceptEmbedder
from test_access import put

from pith.config import load_config
from pith.services import build
from pith.store import knowledge, shelves

QUERY = "Nash equilibrium oligopoly pricing"
SHARED_BLOB = b"the same bytes in both homes"
BODY = ("Firms in an oligopoly reach a Nash equilibrium when no firm gains by changing its price"
        " alone, code {m}.")
BAKE = "Sourdough bread needs a patient starter and a long fermentation, code {m}bake."
ONLY_B = ("Rivals in a pricing standoff settle into a Nash equilibrium of oligopoly prices,"
          " code bravosecret.")


def _home(tmp_path, name, marker, extra, use_embedder):
    svc = build(load_config(env={"PITH_HOME": str(tmp_path / name)}))
    use_embedder(svc, ConceptEmbedder())
    texts = (BODY.format(m=marker + "only"), BAKE.format(m=marker), *extra)
    items = [i for t in texts for i in put(svc, t)]
    svc.conn.execute("UPDATE knowledge_items SET title='Pricing note' WHERE id=?", (items[0],))
    shelf = shelves.create_shelf(svc.conn, "Econ", "market theory")["id"]
    svc.conn.execute("UPDATE shelves SET id='econ' WHERE id=?", (shelf,))
    svc.conn.execute("INSERT INTO shelves(id,name,created_at) VALUES ('empty',?,?)",
                     (f"Empty {marker}", "2026-01-01T00:00:00Z"))
    svc.conn.execute("INSERT INTO desk_groups(id,title,position) VALUES ('g1','Mine',0)")
    svc.conn.execute("INSERT INTO topics(id,name) VALUES ('t1','pricing')")
    svc.conn.execute("INSERT INTO topics(id,name) VALUES ('t2',?)", (f"{marker}-topic",))
    svc.conn.execute("INSERT INTO item_topics VALUES (?, 't2')", (items[1],))
    svc.conn.execute("UPDATE knowledge_items SET shelf_id='econ' WHERE id=?", (items[0],))
    svc.conn.execute("INSERT INTO desk_group_items VALUES ('g1',?,0)", (items[0],))
    svc.conn.execute("INSERT INTO item_topics VALUES (?, 't1')", (items[0],))
    svc.conn.commit()
    blob = svc.inbox.submit(adapter="t", file=f"{marker}-blob".encode(),
                            filename=f"{marker}.bin").id
    shared = svc.inbox.submit(adapter="t", file=SHARED_BLOB, filename="shared.bin").id
    return SimpleNamespace(svc=svc, items=items, marker=marker, shelf="econ",
                           blob=svc.inbox.get(blob)["blob_sha256"],
                           shared_blob=svc.inbox.get(shared)["blob_sha256"])


def source_of(home, item_id):
    """The source id of an item in this home."""
    return home.svc.conn.execute("SELECT source_id FROM knowledge_items WHERE id=?",
                                 (item_id,)).fetchone()[0]


def make_two_homes(tmp_path, use_embedder, monkeypatch):
    """-> (a, b): home A has two items; home B the same two ids plus one more (B-only) item."""
    def counter():
        n = iter(range(1, 10_000))
        monkeypatch.setattr(knowledge, "new_id", lambda: f"ID{next(n):024d}")
    counter()
    a = _home(tmp_path, "a", "alpha", [], use_embedder)
    counter()
    b = _home(tmp_path, "b", "bravo", [ONLY_B], use_embedder)
    return a, b
