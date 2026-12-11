"""Durable contextual groups, with revision-checked atomic organization updates."""
from __future__ import annotations

import json
import re

from pith.store.db import read_transaction, transaction

ICONS = frozenset(("bookmark", "database", "terminal", "book", "compass", "layers"))
_GROUP_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
_ITEM_ID = re.compile(r"[A-Za-z0-9]{1,64}")
MAX_GROUPS = 200
MAX_MEMBERSHIPS = 10_000
# Live notes (or legacy summaries without a note) that sit in no group.
LOOSE = (" FROM knowledge_items k WHERE k.kind IN ('note','summary') AND k.deleted_at IS NULL"
         " AND k.id NOT IN (SELECT item_id FROM desk_group_items)"
         " AND NOT (k.kind='summary' AND EXISTS (SELECT 1 FROM knowledge_items n WHERE"
         " n.source_id=k.source_id AND n.kind='note' AND n.deleted_at IS NULL))")


def loose_count(conn) -> int:
    """How many live notes are in no group."""
    return conn.execute("SELECT COUNT(*)" + LOOSE).fetchone()[0]


class ConflictError(Exception):
    """Another browser changed the desk since this snapshot was loaded."""


def read(conn) -> dict:
    """Read one consistent snapshot, excluding soft-deleted group members."""
    with read_transaction(conn):
        state = conn.execute("SELECT revision, last_auto FROM desk_state WHERE singleton=1").fetchone()
        revision = state["revision"]
        groups = []
        for row in conn.execute("SELECT * FROM desk_groups ORDER BY position, id"):
            members = conn.execute(
                "SELECT k.id, k.title, k.kind, k.created_at, k.shelf_id, src.content_type"
                " FROM desk_group_items d JOIN knowledge_items k ON k.id=d.item_id"
                " LEFT JOIN sources src ON src.id=k.source_id"
                " WHERE d.group_id=? AND k.deleted_at IS NULL ORDER BY d.position, k.id",
                (row["id"],)).fetchall()
            items = [{"id": r["id"], "title": r["title"] or "Untitled", "kind": r["kind"],
                      "created_at": r["created_at"], "type": r["content_type"],
                      "shelf": r["shelf_id"] or "other"} for r in members]
            groups.append({"id": row["id"], "title": row["title"],
                           "description": row["description"], "icon": row["icon"],
                           "focused": bool(row["focused"]), "created_by": row["created_by"],
                           "item_ids": [r["id"] for r in items],
                           "items": items})
        undo = json.loads(state["last_auto"]) if state["last_auto"] else None
        return {"revision": revision, "groups": groups,
                "can_undo_auto": bool(undo and undo["revision"] == revision),
                "loose_count": loose_count(conn)}


def _text(group, key: str, cap: int, *, required: bool = False) -> str:
    value = group.get(key)
    if not isinstance(value, str) or len(value) > cap or (required and not value.strip()):
        raise ValueError(f"{key} must be {'a non-empty' if required else 'a'} string of at most {cap} characters")
    return value.strip()


_READ_ONLY = frozenset(("can_undo_auto", "loose_count"))


def _validate(body) -> tuple[int, list[dict]]:
    # can_undo_auto and loose_count are read-only: a client that sends back what it GOT is accepted
    if not isinstance(body, dict) or set(body) - _READ_ONLY != {"revision", "groups"}:
        raise ValueError("expected {revision, groups}")
    revision, groups = body["revision"], body["groups"]
    if type(revision) is not int or revision < 0:
        raise ValueError("revision must be a non-negative integer")
    if not isinstance(groups, list) or len(groups) > MAX_GROUPS:
        raise ValueError(f"groups must be a list of at most {MAX_GROUPS} groups")
    clean, seen, member_count = [], set(), 0
    for group in groups:
        # created_by is read-only (the server decides it); a client echoing it back is ignored
        if not isinstance(group, dict) or set(group) - {"created_by"} != {
                "id", "title", "description", "icon", "focused", "item_ids"}:
            raise ValueError("expected group {id, title, description, icon, focused, item_ids}")
        gid = group["id"]
        if not isinstance(gid, str) or not _GROUP_ID.fullmatch(gid) or gid in seen:
            raise ValueError("group ids must be unique and contain only letters, numbers, underscores or hyphens")
        seen.add(gid)
        if not isinstance(group["icon"], str) or group["icon"] not in ICONS:
            raise ValueError("unknown group icon")
        if type(group["focused"]) is not bool:
            raise ValueError("focused must be true or false")
        ids = group["item_ids"]
        if not isinstance(ids, list) or any(not isinstance(i, str) or not _ITEM_ID.fullmatch(i) for i in ids):
            raise ValueError("item_ids must be a list of note ids")
        member_count += len(ids)
        if len(set(ids)) != len(ids):
            raise ValueError("a note may appear only once within a group")
        if member_count > MAX_MEMBERSHIPS:
            raise ValueError(f"desk supports at most {MAX_MEMBERSHIPS} memberships")
        clean.append({**group, "title": _text(group, "title", 80, required=True),
                      "description": _text(group, "description", 140)})
    return revision, clean


def _check_items(conn, groups) -> None:
    for iid in {iid for group in groups for iid in group["item_ids"]}:
        if conn.execute("SELECT 1 FROM knowledge_items WHERE id=? AND deleted_at IS NULL"
                        " AND kind IN ('note','summary')", (iid,)).fetchone() is None:
            raise ValueError("One of the chosen notes is unavailable. Reload your desk and try again.")


def _write(conn, groups, origin_of, extra_sql="", extra_args=()) -> None:
    """Rewrite every group (positions follow list order) and bump the revision. Caller holds the
    transaction and has checked the revision."""
    conn.execute("DELETE FROM desk_groups")
    for position, group in enumerate(groups):
        conn.execute("INSERT INTO desk_groups(id,title,description,icon,position,focused,created_by)"
                     " VALUES (?,?,?,?,?,?,?)",
                     (group["id"], group["title"], group["description"], group["icon"], position,
                      int(group["focused"]), origin_of(group)))
        conn.executemany("INSERT INTO desk_group_items(group_id,item_id,position) VALUES (?,?,?)",
                         [(group["id"], iid, i) for i, iid in enumerate(group["item_ids"])])
    conn.execute("UPDATE desk_state SET revision=revision+1" + extra_sql + " WHERE singleton=1",
                 extra_args)


def _current(conn, revision) -> None:
    if revision != conn.execute("SELECT revision FROM desk_state WHERE singleton=1").fetchone()[0]:
        raise ConflictError("Your desk changed in another window. Reload it before making changes.")


def replace(conn, body) -> dict:
    """The user's save: replace group organization atomically; reject stale writes without changing
    data. A group the user changed (title, description, icon, members or their order) becomes theirs."""
    revision, groups = _validate(body)
    with transaction(conn):
        _current(conn, revision)
        _check_items(conn, groups)
        old = {r["id"]: r for r in conn.execute("SELECT * FROM desk_groups")}
        members = {}
        for r in conn.execute("SELECT group_id, item_id FROM desk_group_items ORDER BY group_id, position"):
            members.setdefault(r["group_id"], []).append(r["item_id"])

        def origin(g):
            o = old.get(g["id"])
            same = o is not None and (g["title"], g["description"], g["icon"], g["item_ids"]) == (
                o["title"], o["description"], o["icon"], members.get(g["id"], []))
            return o["created_by"] if same else "user"
        _write(conn, groups, origin, ", last_auto=NULL")
        return read(conn)


def plain(group) -> dict:
    return {k: group[k] for k in ("id", "title", "description", "icon", "focused", "item_ids")}


def apply_auto(conn, snapshot: dict, groups: list[dict], origins: dict[str, str], loose_left: int) -> dict:
    """Pith's own write: `groups` is the full new list (user groups unchanged), `origins` maps group id
    to created_by. Revision-checked against `snapshot`; keeps what is needed to undo it."""
    with transaction(conn):
        _current(conn, snapshot["revision"])
        _validate({"revision": snapshot["revision"], "groups": groups})
        _check_items(conn, groups)
        before = {"revision": snapshot["revision"] + 1,
                  "groups": [{**plain(g), "created_by": g["created_by"]} for g in snapshot["groups"]]}
        _write(conn, groups, lambda g: origins[g["id"]],
               ", auto_loose=?, last_auto=?", (loose_left, json.dumps(before)))
        return read(conn)


def undo_auto(conn, revision: int, loose_now: int) -> dict:
    """Restore the desk as it was before Pith's last auto run, if nothing changed since."""
    with transaction(conn):
        _current(conn, revision)
        row = conn.execute("SELECT last_auto FROM desk_state WHERE singleton=1").fetchone()[0]
        before = json.loads(row) if row else None
        if not before or before["revision"] != revision:
            raise ConflictError("There is nothing of Pith's to undo.")
        groups = before["groups"]
        _check_items_live(conn, groups)
        origins = {g["id"]: g["created_by"] for g in groups}
        _write(conn, groups, lambda g: origins[g["id"]], ", auto_loose=?, last_auto=NULL", (loose_now,))
        return read(conn)


def _check_items_live(conn, groups) -> None:
    """Undo tolerates notes deleted since: they simply drop out of the restored groups."""
    for g in groups:
        g["item_ids"] = [i for i in g["item_ids"] if conn.execute(
            "SELECT 1 FROM knowledge_items WHERE id=? AND deleted_at IS NULL", (i,)).fetchone()]


def mark_checked(conn, loose: int) -> None:
    """An auto run found nothing to do: remember the loose count so it does not re-run every note."""
    with transaction(conn):
        conn.execute("UPDATE desk_state SET auto_loose=? WHERE singleton=1", (loose,))


def forget(conn, item_ids: list[str]) -> None:
    """Drop deleted notes from every group, then dissolve groups Pith made that are left empty.
    Groups the user made or edited stay, even empty. The revision moves only when a group goes."""
    if not item_ids:
        return
    with transaction(conn):
        conn.executemany("DELETE FROM desk_group_items WHERE item_id=?", [(i,) for i in item_ids])
        _drop_empty_auto(conn)


def _drop_empty_auto(conn) -> None:
    gone = conn.execute("DELETE FROM desk_groups WHERE created_by != 'user' AND id NOT IN"
                        " (SELECT group_id FROM desk_group_items)").rowcount
    if gone:
        conn.execute("UPDATE desk_state SET revision=revision+1 WHERE singleton=1")


def rebind(conn, replaced_ids: list[str], replacement_id: str | None) -> None:
    """Carry organization across note reprocessing inside the knowledge transaction.

    A source's generated note can receive a new row id. Keep its chosen contexts
    at the same positions; an explicit note deletion does not call this helper.
    """
    if not replaced_ids:
        return
    marks = ",".join("?" for _ in replaced_ids)
    with transaction(conn):
        rows = conn.execute(
            f"SELECT group_id, position FROM desk_group_items WHERE item_id IN ({marks})"
            " ORDER BY group_id, position", replaced_ids).fetchall()
        if not rows:
            return
        if replacement_id:
            conn.executemany(
                "INSERT OR IGNORE INTO desk_group_items(group_id,item_id,position) VALUES (?,?,?)",
                [(r["group_id"], replacement_id, r["position"]) for r in rows])
        conn.execute(f"DELETE FROM desk_group_items WHERE item_id IN ({marks})", replaced_ids)
        conn.execute("UPDATE desk_state SET revision=revision+1 WHERE singleton=1")
        _drop_empty_auto(conn)
