"""Knowledge store. Items are replaced (soft-deleted + versioned) on reprocess unless user_edited.

FTS rows (items_fts rowid = knowledge_items rowid, segments_fts rowid = segments.id) are kept in the
same transaction as the writes.
"""

import json

from pith.domain.models import Candidate, SegmentIn
from pith.ids import new_id, utcnow
from pith.store import desk
from pith.store.db import transaction

_EDITABLE = {"title", "body", "data"}
# A live note row `k`: a note, or a summary whose source has no note.
NOTE_SQL = ("(k.kind='note' OR (k.kind='summary' AND NOT EXISTS (SELECT 1 FROM knowledge_items n"
            " WHERE n.source_id=k.source_id AND n.kind='note' AND n.deleted_at IS NULL)))")


# pylint: disable-next=too-many-arguments  # one keyword per sources column
def save_source(
    conn, *, url, title, author, platform, content_type, blob_sha256, text_sha256, extractor,
    dates_json=None
) -> str:
    """Insert a source row and return its id."""
    sid = new_id()
    conn.execute(
        "INSERT INTO sources(id,url,title,author,platform,content_type,fetched_at,"
        "blob_sha256,text_sha256,extractor,dates_json)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            sid,
            url,
            title,
            author,
            platform,
            content_type,
            utcnow(),
            blob_sha256,
            text_sha256,
            extractor,
            dates_json,
        ),
    )
    return sid


def _drop_vectors(conn, segment_id: int) -> None:
    """Delete a segment's embeddings (every model) inside the caller's transaction."""
    conn.execute(
        "DELETE FROM embeddings WHERE owner_type='segment' AND owner_id=?", (str(segment_id),)
    )


def save_segments(conn, source_id, segs: list[SegmentIn]) -> list[int]:
    """Upsert by (source_id, idx).

    Existing segments keep their ids (so preserved items' segment_refs stay valid on reprocess).
    Segments no longer present are deleted and their ids dropped from item refs. A changed or
    deleted segment loses its embeddings in the same transaction, so a stale vector can never
    outlive its text (embed_pending refills the changed ones).
    """
    with transaction(conn):
        old = {
            r["idx"]: (r["id"], r["text"])
            for r in conn.execute(
                "SELECT id, idx, text FROM segments WHERE source_id=?", (source_id,)
            )
        }
        have = {idx: sid for idx, (sid, _) in old.items()}
        ids = []
        for s in segs:
            if s.idx in have:
                sid = have[s.idx]
                if old[s.idx][1] != s.text:  # its vector encodes text that no longer exists
                    _drop_vectors(conn, sid)
                conn.execute(
                    "UPDATE segments SET text=?, locator=? WHERE id=?", (s.text, s.locator, sid)
                )
                conn.execute("DELETE FROM segments_fts WHERE rowid=?", (sid,))
            else:
                sid = conn.execute(
                    "INSERT INTO segments(source_id,idx,text,locator) VALUES (?,?,?,?)",
                    (source_id, s.idx, s.text, s.locator),
                ).lastrowid
            conn.execute("INSERT INTO segments_fts(rowid,text) VALUES (?,?)", (sid, s.text))
            ids.append(sid)
        gone = {i for idx, i in have.items() if idx not in {s.idx for s in segs}}
        for g in gone:
            conn.execute("DELETE FROM segments_fts WHERE rowid=?", (g,))
            conn.execute("DELETE FROM segments WHERE id=?", (g,))
            _drop_vectors(conn, g)
        if gone:
            for r in conn.execute(
                "SELECT id, segment_refs FROM knowledge_items WHERE source_id=?", (source_id,)
            ).fetchall():
                refs = json.loads(r["segment_refs"] or "[]")
                if gone & set(refs):
                    conn.execute(
                        "UPDATE knowledge_items SET segment_refs=? WHERE id=?",
                        (json.dumps([x for x in refs if x not in gone]), r["id"]),
                    )
    return ids


def _purge_links(conn, item_ids) -> None:
    """Drop topic/entity links, relations (either side) and vectors of items no longer live."""
    for i in item_ids:
        conn.execute("DELETE FROM item_topics WHERE item_id=?", (i,))
        conn.execute("DELETE FROM item_entities WHERE item_id=?", (i,))
        conn.execute("DELETE FROM relations WHERE item_a=? OR item_b=?", (i, i))
        conn.execute("DELETE FROM embeddings WHERE owner_type='item' AND owner_id=?", (i,))


def _snapshot(conn, row, reason, now):
    conn.execute(
        "INSERT INTO knowledge_versions(item_id,version,title,body,data_json,saved_at,reason)"
        " VALUES (?,?,?,?,?,?,?)",
        (row["id"], row["version"], row["title"], row["body"], row["data_json"], now, reason),
    )


def _fts_set(conn, rowid, title, body):
    conn.execute("DELETE FROM items_fts WHERE rowid=?", (rowid,))
    conn.execute("INSERT INTO items_fts(rowid,title,body) VALUES (?,?,?)", (rowid, title, body))


def save_items(  # pylint: disable=too-many-locals  # one transaction, one pass
    conn, source_id, candidates: list[Candidate], extracted_by, segment_ids: list[int]
) -> list[str]:
    """Insert items (replacing non-edited ones of the source); returns the new ids."""
    now, ids = utcnow(), []
    with transaction(conn):
        by_idx = {}  # segment idx -> id, looked up from the idx column (not list position)
        if segment_ids:
            q = ",".join("?" * len(segment_ids))
            by_idx = {
                r["idx"]: r["id"]
                for r in conn.execute(
                    f"SELECT id, idx FROM segments WHERE id IN ({q})", segment_ids
                )
            }
        old = conn.execute(
            "SELECT rowid AS rid, * FROM knowledge_items WHERE source_id=? AND user_edited=0"
            " AND deleted_at IS NULL",
            (source_id,),
        ).fetchall()
        # a shelf the user chose belongs to the note, not to the row that is being replaced
        carry = next((r for r in old if r["placement_by"] == "user"
                      and r["kind"] in ("note", "summary")), None)
        for r in old:
            _snapshot(conn, r, "reprocess", now)
            conn.execute(
                "UPDATE knowledge_items SET deleted_at=?, updated_at=? WHERE id=?",
                (now, now, r["id"]),
            )
            conn.execute("DELETE FROM items_fts WHERE rowid=?", (r["rid"],))
        _purge_links(conn, [r["id"] for r in old])
        edited = conn.execute("SELECT id FROM knowledge_items WHERE source_id=? AND user_edited=1"
                              " AND deleted_at IS NULL AND kind IN ('note','summary')"
                              " ORDER BY created_at LIMIT 1", (source_id,)).fetchone()
        if edited:  # the user's text is the note: no second one
            candidates = [c for c in candidates if c.kind not in ("note", "summary")]
        for c in candidates:
            iid = new_id()
            # entities/topics live in their tables (pipeline.entities.apply), not in data_json
            data = {**c.data, **({"evidence": c.evidence} if c.evidence else {})}
            ref = [by_idx[c.segment_idx]] if c.segment_idx in by_idx else []
            cur = conn.execute(
                "INSERT INTO knowledge_items(id,kind,title,body,data_json,provenance,confidence,"
                "source_id,segment_refs,extracted_by,flagged,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    iid,
                    c.kind,
                    c.title,
                    c.body,
                    json.dumps(data),
                    c.provenance,
                    c.confidence,
                    source_id,
                    json.dumps(ref),
                    extracted_by,
                    int("flag" in c.data),
                    now,
                    now,
                ),
            )
            _fts_set(conn, cur.lastrowid, c.title, c.body)
            ids.append(iid)
        kinds = [c.kind for c in candidates]
        pick = next((k for k in ("note", "summary") if k in kinds), None)
        desk.rebind(conn, [r["id"] for r in old if r["kind"] in ("note", "summary")],
                    ids[kinds.index(pick)] if pick else edited["id"] if edited else None)
        if carry:
            if pick:
                conn.execute(
                    "UPDATE knowledge_items SET shelf_id=?, placement_by='user', placement_why=?,"
                    " placed_at=? WHERE id=?",
                    (carry["shelf_id"], carry["placement_why"], carry["placed_at"],
                     ids[kinds.index(pick)]))
    return ids


def get_item(conn, item_id) -> dict | None:
    """The knowledge item as a dict (JSON columns decoded), or None."""
    r = conn.execute("SELECT * FROM knowledge_items WHERE id=?", (item_id,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    d["data"] = json.loads(d.pop("data_json") or "{}")
    d["segment_refs"] = json.loads(d["segment_refs"] or "[]")
    return d


_KEEP = ("evidence",)


def update_item(conn, item_id, **fields) -> None:
    """Edit title/body/data. `data` is MERGED over the stored data: evidence is kept
    unless the new data names it explicitly; other stored keys are replaced by the new dict."""
    if bad := set(fields) - _EDITABLE:
        raise ValueError(f"cannot edit {sorted(bad)}")
    now = utcnow()
    with transaction(conn):
        r = conn.execute(
            "SELECT rowid AS rid, * FROM knowledge_items WHERE id=?", (item_id,)
        ).fetchone()
        if r is None:
            raise KeyError(item_id)
        _snapshot(conn, r, "user_edit", now)
        title, body = fields.get("title", r["title"]), fields.get("body", r["body"])
        data_json = r["data_json"]
        if "data" in fields:
            old = json.loads(r["data_json"] or "{}")
            data_json = json.dumps({**{k: old[k] for k in _KEEP if k in old}, **fields["data"]})
        conn.execute(
            "UPDATE knowledge_items SET title=?, body=?, data_json=?, user_edited=1,"
            " version=version+1, updated_at=? WHERE id=?",
            (title, body, data_json, now, item_id),
        )
        if r["deleted_at"] is None:
            _fts_set(conn, r["rid"], title, body)
        conn.execute(
            "DELETE FROM embeddings WHERE owner_type='item' AND owner_id=?", (item_id,)
        )  # stale vector


def delete_item(conn, item_id) -> None:
    """Soft-delete the item and drop its links and vectors; KeyError if unknown."""
    now = utcnow()
    with transaction(conn):
        r = conn.execute(
            "SELECT rowid AS rid FROM knowledge_items WHERE id=?", (item_id,)
        ).fetchone()
        if r is None:
            raise KeyError(item_id)
        conn.execute(
            "UPDATE knowledge_items SET deleted_at=?, updated_at=?"
            " WHERE id=? AND deleted_at IS NULL",
            (now, now, item_id),
        )
        conn.execute("DELETE FROM items_fts WHERE rowid=?", (r["rid"],))
        _purge_links(conn, [item_id])
        desk.forget(conn, [item_id])
