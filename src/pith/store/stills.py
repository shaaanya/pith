"""Stills kept from a video source (`source_stills`): images are blobs, rows say what and when."""
from __future__ import annotations

from pith.store.db import transaction

TOMBSTONE_SECONDS = 1.0  # a new still this close to one the user removed is the same picture


def sweep(conn, blobs, shas) -> None:
    """Delete the blob files of `shas` that no live still, inbox item or source uses. Call it after the
    transaction that dropped their rows has committed, so a rollback never loses a file."""
    for sha in set(shas):
        used = conn.execute(
            "SELECT 1 FROM source_stills WHERE blob_sha256=? AND removed=0 UNION ALL"
            " SELECT 1 FROM inbox_items WHERE blob_sha256=? UNION ALL"
            " SELECT 1 FROM sources WHERE blob_sha256=? LIMIT 1", (sha, sha, sha)).fetchone()
        if not used:
            blobs.delete(sha)


def replace(conn, blobs, source_id: str, stills) -> list[str]:
    """Make `stills` (Still values) the source's stills: earlier ones go (their blobs too), except those
    the user removed, whose times stay so the same picture does not return. No stills leaves the old
    ones alone. Returns the blob shas to `sweep` once the surrounding transaction has committed."""
    if not stills:
        return []
    stored = [(s, blobs.put_bytes(s.jpeg)) for s in stills]
    with transaction(conn):
        old = conn.execute("SELECT blob_sha256 FROM source_stills WHERE source_id=? AND removed=0",
                           (source_id,)).fetchall()
        gone = [r["t"] for r in conn.execute(
            "SELECT t FROM source_stills WHERE source_id=? AND removed=1", (source_id,))]
        conn.execute("DELETE FROM source_stills WHERE source_id=? AND removed=0", (source_id,))
        keep = [(s, sha) for s, sha in stored if all(abs(s.t - t) > TOMBSTONE_SECONDS for t in gone)]
        for pos, (s, sha) in enumerate(keep):
            conn.execute("INSERT INTO source_stills(source_id, t, blob_sha256, caption, origin, kind, pos)"
                         " VALUES (?,?,?,?,?,?,?)", (source_id, s.t, sha, s.caption, s.origin, s.kind, pos))
    return [r["blob_sha256"] for r in old] + [sha for _, sha in stored]


def for_source(conn, source_id: str | None) -> list[dict]:
    """The source's stills in time order, without the ones the user removed."""
    if not source_id:
        return []
    return [{"id": r["id"], "t": r["t"], "blob_sha256": r["blob_sha256"], "caption": r["caption"],
             "origin": r["origin"], "kind": r["kind"]}
            for r in conn.execute("SELECT * FROM source_stills WHERE source_id=? AND removed=0 ORDER BY pos",
                                  (source_id,))]


def remove(conn, blobs, still_id: int) -> None:
    """The user removes one still: its picture is deleted and a marker stays. KeyError when unknown."""
    with transaction(conn):
        r = conn.execute("SELECT blob_sha256 FROM source_stills WHERE id=? AND removed=0", (still_id,)).fetchone()
        if r is None:
            raise KeyError(still_id)
        conn.execute("UPDATE source_stills SET removed=1 WHERE id=?", (still_id,))
    sweep(conn, blobs, [r["blob_sha256"]])


def purge(conn, blobs, source_id: str | None) -> None:
    """Delete every still of the source, markers included, and their pictures."""
    if not source_id:
        return
    with transaction(conn):
        shas = [r["blob_sha256"] for r in conn.execute(
            "SELECT blob_sha256 FROM source_stills WHERE source_id=?", (source_id,))]
        conn.execute("DELETE FROM source_stills WHERE source_id=?", (source_id,))
    sweep(conn, blobs, shas)


def owns(conn, sha: str) -> bool:
    """True when a live still uses the blob (it may then be served as an image)."""
    return conn.execute("SELECT 1 FROM source_stills WHERE blob_sha256=? AND removed=0", (sha,)).fetchone() is not None
