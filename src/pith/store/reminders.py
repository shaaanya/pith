"""Reminders: a date the user asked to see a note or an entry again.

Stored as UTC "YYYY-MM-DDTHH:MM:SSZ" so `remind_at <= now` compares as text. A row is due from
that time until it is done, hidden or re-dated; `reminded_at` records that Pith already brought it
back."""
import datetime as dt

from pith.store.knowledge import NOTE_SQL


def stamp(t: dt.datetime) -> str:
    """A datetime as the stored UTC form (naive times are taken as UTC)."""
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.UTC)
    return t.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def when(v, name: str = "remind_at") -> str:
    """Validate an ISO date or time from the API and return the stored form (ValueError if not)."""
    if not isinstance(v, str):
        raise ValueError(f"{name} must be an ISO time or null")
    try:
        return stamp(dt.datetime.fromisoformat(v.replace("Z", "+00:00")))
    except ValueError as e:
        raise ValueError(f"{name} must be an ISO time or null") from e


def due(conn, now: dt.datetime | None = None) -> list[dict]:
    """Reminders whose date has come, oldest date first: notes not done or hidden, and entries not
    ticked on a note that is not done or hidden. Each row: kind ("note"|"entry"), id (the owner for
    a note, the entry id for an entry), owner, item_id, title and source url of the note, text
    (entries), remind_at, reminded_at."""
    at = stamp(now or dt.datetime.now(dt.UTC))
    notes = conn.execute(
        "SELECT 'note' AS kind, ns.owner AS id, ns.owner, k.id AS item_id, k.title, s.url,"
        " NULL AS text, ns.remind_at, ns.reminded_at FROM note_state ns JOIN knowledge_items k"
        " ON COALESCE(k.source_id, k.id)=ns.owner AND k.deleted_at IS NULL AND " + NOTE_SQL +
        " LEFT JOIN sources s ON s.id=k.source_id"
        " WHERE ns.remind_at <= ? AND ns.done_at IS NULL AND ns.hidden=0", (at,)).fetchall()
    entries = conn.execute(
        "SELECT 'entry' AS kind, e.id, e.owner, k.id AS item_id, k.title, s.url, e.text,"
        " e.remind_at, e.reminded_at FROM entries e JOIN knowledge_items k ON k.id=e.item_id"
        " AND k.deleted_at IS NULL LEFT JOIN sources s ON s.id=k.source_id"
        " LEFT JOIN note_state ns ON ns.owner=e.owner"
        " WHERE e.remind_at <= ? AND e.done_at IS NULL AND ns.done_at IS NULL"
        " AND COALESCE(ns.hidden, 0)=0",
        (at,)).fetchall()
    return sorted((dict(r) for r in [*notes, *entries]), key=lambda r: (r["remind_at"], r["id"]))


def mark_sent(conn, row: dict, now: dt.datetime | None = None) -> None:
    """Record that a `due()` row was brought back, unless it was re-dated in the meantime."""
    table, key = ("entries", "id") if row["kind"] == "entry" else ("note_state", "owner")
    conn.execute(f"UPDATE {table} SET reminded_at=? WHERE {key}=? AND remind_at=?",
                 (stamp(now or dt.datetime.now(dt.UTC)), row["id"], row["remind_at"]))
