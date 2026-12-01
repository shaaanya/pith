"""Entries: the individual things a note names (five films, three songs), each tickable on its own.

Keyed by the note's owner (source id) so reprocess keeps done marks: a new extraction matches old
entries by normalised text."""
import difflib
import re

from pith.ids import new_id, utcnow
from pith.store import reminders


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _view(r) -> dict:
    return {"id": r["id"], "text": r["text"], "done_at": r["done_at"], "position": r["position"],
            "remind_at": r["remind_at"]}


def for_item(conn, item_id) -> list[dict]:
    return [_view(r) for r in conn.execute(
        "SELECT * FROM entries WHERE item_id=? ORDER BY position", (item_id,))]


def _mine(r) -> bool:
    return bool(r["done_at"] or r["remind_at"])


def sync(conn, owner, item_id, texts) -> list[dict]:
    """Make the entries of this note `texts` (deduped, in order). An existing entry keeps its id and
    done mark when its normalised text matches, or, for a done one, when a reworded line is nearly the
    same (the model rewords on reprocess). Vanished entries are dropped, except ticked or dated
    ones: a tick or a reminder is the user's own record and is never deleted by a reprocess."""
    seen, want = set(), []
    for t in texts:
        t = re.sub(r"\s+", " ", str(t)).strip()
        if t and _norm(t) not in seen:
            seen.add(_norm(t))
            want.append(t)
    old = {r["norm"]: r for r in conn.execute("SELECT * FROM entries WHERE owner=?", (owner,))}
    match = {t: old[_norm(t)] for t in want if _norm(t) in old}
    free = [t for t in want if t not in match]
    for r in old.values():  # kept entries whose text changed: pair with the closest unmatched line
        if _mine(r) and r["norm"] not in seen and free:
            best = max(free, key=lambda t: difflib.SequenceMatcher(None, r["norm"], _norm(t)).ratio())
            if difflib.SequenceMatcher(None, r["norm"], _norm(best)).ratio() >= 0.85:
                match[best] = r
                free.remove(best)
    kept = {r["id"] for r in match.values()}
    now = utcnow()
    for pos, t in enumerate(want):
        if t in match:
            conn.execute("UPDATE entries SET text=?, norm=?, position=?, item_id=? WHERE id=?",
                         (t, _norm(t), pos, item_id, match[t]["id"]))
        else:
            conn.execute("INSERT INTO entries(id,owner,item_id,text,norm,position,created_at)"
                         " VALUES (?,?,?,?,?,?,?)", (new_id(), owner, item_id, t, _norm(t), pos, now))
    for r in old.values():
        if r["id"] not in kept and not _mine(r):
            conn.execute("DELETE FROM entries WHERE id=?", (r["id"],))
        elif r["id"] not in kept:  # an entry the note no longer names: keep it, after the rest
            conn.execute("UPDATE entries SET item_id=?, position=? WHERE id=?",
                         (item_id, len(want) + r["position"], r["id"]))
    return for_item(conn, item_id)


def _row(conn, entry_id):
    r = conn.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
    if r is None:
        raise KeyError(entry_id)
    return r


def set_done(conn, entry_id, done: bool) -> dict:
    """Tick or untick; unticking a ticked entry lets its reminder come back again."""
    r = _row(conn, entry_id)
    again = not done and r["done_at"]
    conn.execute("UPDATE entries SET done_at=?, reminded_at=? WHERE id=?",
                 (utcnow() if done else None, None if again else r["reminded_at"], entry_id))
    return _view(_row(conn, entry_id))


def set_remind(conn, entry_id, remind_at) -> dict:
    """Set (ISO string) or clear (None) the entry's reminder date; a new date resets reminded_at."""
    r = _row(conn, entry_id)
    new = None if remind_at is None else reminders.when(remind_at)
    if new != r["remind_at"]:
        conn.execute("UPDATE entries SET remind_at=?, reminded_at=NULL WHERE id=?", (new, entry_id))
    return _view(_row(conn, entry_id))
