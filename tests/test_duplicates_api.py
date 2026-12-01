"""/api/duplicates lists pairs of notes, not pairs of the facts inside them."""
from pith.dashboard import api
from test_dashboard_api import process

A = "Quokkas are small marsupials from Australia. They live on Rottnest Island and eat grass."
B = "Quokkas are small marsupials of Australia. They live on Rottnest Island and eat grasses."


def _items(svc, iid):
    """(note id, or the legacy summary standing in for it, and every live item id) for one save."""
    src = api.inbox_get(svc, iid)["source_id"]
    rows = svc.conn.execute("SELECT id, kind FROM knowledge_items WHERE source_id=? AND deleted_at IS NULL",
                            (src,)).fetchall()
    kinds = {r["kind"]: r["id"] for r in rows}
    return kinds.get("note") or kinds["summary"], [r["id"] for r in rows]


def test_item_pairs_fold_into_one_row_per_note_pair(svc):
    ia, ib = (api.inbox_submit(svc, {"text": t})["id"] for t in (A, B))
    process(svc)
    (na, a_items), (nb, b_items) = _items(svc, ia), _items(svc, ib)
    svc.conn.execute("DELETE FROM relations")
    pairs = [(x, y) for x in a_items for y in b_items]
    for n, (x, y) in enumerate(pairs):
        svc.conn.execute("INSERT INTO relations(item_a,item_b,type,score) VALUES (?,?,'duplicate',?)",
                         (*sorted((x, y)), 0.90 + n / 1000))
    if len(a_items) > 1:  # two items of the same note never make a pair
        svc.conn.execute("INSERT INTO relations(item_a,item_b,type,score) VALUES (?,?,'duplicate',0.99)",
                         tuple(sorted(a_items[:2])))
    out = api.duplicates(svc)
    assert len(out) == 1
    row = out[0]
    assert {row["a"]["id"], row["b"]["id"]} == {na, nb}
    assert row["matches"] == len(pairs) and row["score"] == max(0.90 + n / 1000 for n in range(len(pairs)))
    assert row["a"]["title"] and row["b"]["title"]


def test_a_deleted_note_drops_its_pairs(svc):
    ia, ib = (api.inbox_submit(svc, {"text": t})["id"] for t in (A, B))
    process(svc)
    (na, _), (nb, _) = _items(svc, ia), _items(svc, ib)
    svc.conn.execute("DELETE FROM relations")
    svc.conn.execute("INSERT INTO relations(item_a,item_b,type,score) VALUES (?,?,'duplicate',0.95)",
                     tuple(sorted((na, nb))))
    assert len(api.duplicates(svc)) == 1
    api.item_delete(svc, na)
    assert api.duplicates(svc) == []
