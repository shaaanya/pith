"""Per-note state: done, snooze, hidden-from-resurfacing, a reminder date, and last viewed.

Keyed by owner = the note's source id (its own id when it has no source), because reprocess replaces
the note row and what the user did with the note must survive that."""
from datetime import datetime

from pith.ids import utcnow
from pith.store import reminders

_UNSET = object()


def owner_of(conn, item_id) -> str:
    r = conn.execute("SELECT id, source_id FROM knowledge_items WHERE id=?", (item_id,)).fetchone()
    if r is None:
        raise KeyError(item_id)
    return r["source_id"] or r["id"]


def get(conn, owner) -> dict:
    r = conn.execute("SELECT * FROM note_state WHERE owner=?", (owner,)).fetchone()
    if r is None:
        return {"done_at": None, "snooze_until": None, "hidden": False, "remind_at": None,
                "reminded_at": None}
    return {"done_at": r["done_at"], "snooze_until": r["snooze_until"], "hidden": bool(r["hidden"]),
            "remind_at": r["remind_at"], "reminded_at": r["reminded_at"]}


def _iso(v) -> str:
    if not isinstance(v, str):
        raise ValueError("snooze_until must be an ISO time or null")
    try:
        datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError as e:
        raise ValueError("snooze_until must be an ISO time or null") from e
    return v


# pylint: disable-next=too-many-arguments  # one keyword per state field
def set_state(conn, owner, *, done=_UNSET, snooze_until=_UNSET, hidden=_UNSET,
              remind_at=_UNSET) -> dict:
    """Change only the fields given: done (bool), snooze_until and remind_at (ISO string or None),
    hidden (bool). A new reminder date, or un-doing the note, lets the reminder come back again."""
    cur, now = get(conn, owner), utcnow()
    if done is not _UNSET:
        if not done and cur["done_at"]:
            cur["reminded_at"] = None
        cur["done_at"] = now if done else None
    if remind_at is not _UNSET:
        new = None if remind_at is None else reminders.when(remind_at)
        if new != cur["remind_at"]:
            cur["remind_at"], cur["reminded_at"] = new, None
    if snooze_until is not _UNSET:
        cur["snooze_until"] = None if snooze_until is None else _iso(snooze_until)
    if hidden is not _UNSET:
        cur["hidden"] = bool(hidden)
    conn.execute(
        "INSERT INTO note_state(owner,done_at,snooze_until,hidden,remind_at,reminded_at,updated_at)"
        " VALUES (?,?,?,?,?,?,?) ON CONFLICT(owner) DO UPDATE SET done_at=excluded.done_at,"
        " snooze_until=excluded.snooze_until, hidden=excluded.hidden,"
        " remind_at=excluded.remind_at, reminded_at=excluded.reminded_at,"
        " updated_at=excluded.updated_at",
        (owner, cur["done_at"], cur["snooze_until"], int(cur["hidden"]), cur["remind_at"],
         cur["reminded_at"], now))
    return cur


def mark_viewed(conn, item_id) -> bool:
    """Record that the note was opened (sets last_viewed_at). False for an unknown id."""
    return conn.execute("UPDATE knowledge_items SET last_viewed_at=? WHERE id=?",
                        (utcnow(), item_id)).rowcount > 0
