"""Deliveries: one connector hand-off of one inbox item, with its own status and reason."""
import json
import sqlite3

from pith.ids import new_id, utcnow


def create(conn: sqlite3.Connection, *, inbox_id: str, connector: str, event: str,
           dedupe_key: str) -> str:
    """A new pending delivery; IntegrityError if (connector, dedupe_key) already exists."""
    did, now = new_id(), utcnow()
    conn.execute(
        "INSERT INTO deliveries(id, inbox_id, connector, event, dedupe_key, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?)", (did, inbox_id, connector, event, dedupe_key, now, now))
    return did


def get(conn: sqlite3.Connection, delivery_id: str) -> sqlite3.Row:
    """One delivery; KeyError when unknown."""
    row = conn.execute("SELECT * FROM deliveries WHERE id=?", (delivery_id,)).fetchone()
    if row is None:
        raise KeyError(delivery_id)
    return row


def for_item(conn: sqlite3.Connection, inbox_id: str) -> list[sqlite3.Row]:
    """Every delivery of an inbox item, oldest first."""
    return conn.execute("SELECT * FROM deliveries WHERE inbox_id=? ORDER BY created_at, id",
                        (inbox_id,)).fetchall()


def find(conn: sqlite3.Connection, connector: str, dedupe_key: str) -> sqlite3.Row | None:
    """The delivery already made for this payload and connector, if any."""
    return conn.execute("SELECT * FROM deliveries WHERE connector=? AND dedupe_key=?",
                        (connector, dedupe_key)).fetchone()


def set_status(conn: sqlite3.Connection, delivery_id: str, status: str, detail: str | None = None,
               data: dict | None = None, attempts: int | None = None) -> None:
    """Record where a delivery stands; `attempts` is left alone when None."""
    conn.execute(
        "UPDATE deliveries SET status=?, detail=?, data=?, attempts=COALESCE(?, attempts),"
        " updated_at=? WHERE id=?",
        (status, detail, json.dumps(data) if data is not None else None, attempts, utcnow(),
         delivery_id))
