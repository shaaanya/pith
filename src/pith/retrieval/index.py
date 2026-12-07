"""Embedding index maintenance. Best-effort: no embedder configured -> everything is a no-op
(FTS still works)."""
from pith import memo
from pith.retrieval import vectors
from pith.store.db import transaction

RUN_LIMIT = 500  # owners embedded per pipeline run; a larger backlog continues on the next


def _model_id(embedder) -> str:
    """The port reports the model id only alongside vectors, so probe once per backend instance."""
    mid = getattr(embedder, "_ip_model_id", None)
    if mid is None:
        mid = memo.embed(embedder, ["."]).model_id
        try:
            setattr(embedder, "_ip_model_id", mid)  # our own cache attribute on the backend
        except AttributeError:  # slotted/frozen backend: just re-probe next time
            pass
    return mid


def active_model_id(services) -> str | None:
    """The embedding model in use, or None when there is none or it cannot be reached right now."""
    emb = services.registry.first("embed")
    if emb is None:
        return None
    try:
        return _model_id(emb)
    except Exception:  # pylint: disable=broad-exception-caught  # a down embedder just means no vectors
        return None


def _owners(conn, model_id: str, only_missing: bool):
    q = ("SELECT 'segment' AS t, CAST(g.id AS TEXT) AS id, g.text AS text FROM segments g"
         " UNION ALL SELECT 'item', k.id, k.title || char(10) || k.body FROM knowledge_items k"
         " WHERE k.deleted_at IS NULL")
    # nothing to embed in blank text
    rows = [r for r in conn.execute(q) if (r["text"] or "").strip()]
    if not only_missing:
        return rows
    have = {(r[0], r[1]) for r in conn.execute(
        "SELECT owner_type, owner_id FROM embeddings WHERE model_id=?", (model_id,))}
    return [r for r in rows if (r["t"], r["id"]) not in have]


def _compute(embedder, rows, batch):
    """-> [(owner_type, owner_id, model_id, vector)]; nothing is written here."""
    out = []
    for i in range(0, len(rows), batch):
        part = rows[i:i + batch]
        res = memo.embed(embedder, [r["text"] for r in part])
        out += [(r["t"], r["id"], res.model_id, v) for r, v in zip(part, res.vectors)]
    return out


def _store(conn, computed) -> None:
    for t in ("segment", "item"):
        for mid in {m for tt, _, m, _ in computed if tt == t}:
            sel = [(o, v) for tt, o, m, v in computed if tt == t and m == mid]
            vectors.put(conn, t, [o for o, _ in sel], mid, [v for _, v in sel])


def _unchanged(conn, mid, rows, computed, only_missing):
    """The computed vectors whose owner still exists with the very text that was embedded
    (the embedder is slow: an edit or a reprocess may have landed meanwhile)."""
    now = {(r["t"], r["id"]): r["text"] for r in _owners(conn, mid, only_missing)}
    sent = {(r["t"], r["id"]): r["text"] for r in rows}
    return [c for c in computed if now.get(c[:2]) == sent[c[:2]]]


def embed_pending(services, batch: int = 32, limit: int | None = None) -> int:
    """Embed segments and live items lacking a vector for the active model, at most `limit` per
    call (the rest wait for the next one). Returns the count embedded."""
    emb = services.registry.first("embed")
    if emb is None:
        return 0
    mid = _model_id(emb)
    rows = _owners(services.conn, mid, True)[:limit]
    computed = _compute(emb, rows, batch)
    with transaction(services.conn):
        computed = _unchanged(services.conn, mid, rows, computed, True)
        _store(services.conn, computed)
    return len(computed)


def reindex(services, *, prune_old: bool = False) -> int:
    """Rebuild every vector for the active embedding model; optionally delete other models' rows.
    New vectors are computed first; the swap is one transaction, so a failing embedder
    loses nothing."""
    emb = services.registry.first("embed")
    if emb is None:
        return 0
    mid = _model_id(emb)
    rows = _owners(services.conn, mid, False)
    computed = _compute(emb, rows, 32)
    with transaction(services.conn):
        computed = _unchanged(services.conn, mid, rows, computed, False)
        services.conn.execute("DELETE FROM embeddings WHERE model_id=?", (mid,))
        if prune_old:
            services.conn.execute("DELETE FROM embeddings WHERE model_id<>?", (mid,))
        _store(services.conn, computed)
    return len(computed)
