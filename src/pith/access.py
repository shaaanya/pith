"""Read-only knowledge access over `Services`: one `Scope` filter and typed reads that the CLI,
HTTP routes and any later tool surface can share. Nothing here writes or calls a model.

Errors follow the dashboard: ValueError for a bad argument, KeyError for an unknown id."""
from __future__ import annotations

from dataclasses import dataclass

from pith.compare import compare_items
from pith.dashboard import api
from pith.retrieval.search import SearchResult, _item_where, search_ex
from pith.store import knowledge

MAX_SPAN = 200  # most segments one read_source call returns


@dataclass(frozen=True)
class Scope:  # pylint: disable=too-many-instance-attributes  # one flat filter
    """Which notes a read may see. Empty fields do not restrict; set fields combine with AND."""

    shelves: tuple[str, ...] = ()
    group: str | None = None
    topic: str | None = None
    kind: str | None = None
    since: str | None = None
    item_ids: tuple[str, ...] | None = None


def scope_from(raw) -> Scope | None:
    """A `Scope` from a request or CLI mapping (`shelves`, `group`, `topic`, `kind`, `since`,
    `item_ids`), or None when it restricts nothing. ValueError for a wrong type."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("scope must be an object")
    lists = {}
    for key in ("shelves", "item_ids"):
        v = raw.get(key)
        if v is not None and not (isinstance(v, (list, tuple))
                                  and all(isinstance(x, str) for x in v)):
            raise ValueError(f"scope.{key} must be a list of strings")
        lists[key] = tuple(v) if v is not None else None
    one = {k: raw.get(k) or None for k in ("group", "topic", "kind", "since")}
    if any(v is not None and not isinstance(v, str) for v in one.values()):
        raise ValueError("scope fields group, topic, kind and since must be strings")
    scope = Scope(shelves=lists["shelves"] or (), item_ids=lists["item_ids"], **one)
    return None if scope == Scope() else scope


def resolve(svc, scope: Scope | None) -> tuple[dict, frozenset | None]:
    """-> (search filters, item-id restriction or None). Shelf, group and explicit ids narrow to
    one id set; topic, kind and since stay equality filters. KeyError for an unknown shelf or
    group."""
    scope = scope or Scope()
    filters = {k: getattr(scope, k) for k in ("topic", "kind", "since") if getattr(scope, k)}
    ids = None if scope.item_ids is None else set(scope.item_ids)
    c = svc.conn
    if scope.shelves:
        known = {r[0] for r in c.execute("SELECT id FROM shelves")}
        if set(scope.shelves) - known:
            raise KeyError(sorted(set(scope.shelves) - known)[0])
        q = ",".join("?" * len(scope.shelves))
        ids = _narrow(ids, {r[0] for r in c.execute(
            f"SELECT id FROM knowledge_items WHERE deleted_at IS NULL"
            f" AND COALESCE(shelf_id,'other') IN ({q})", scope.shelves)})
    if scope.group:
        if not c.execute("SELECT 1 FROM desk_groups WHERE id=?", (scope.group,)).fetchone():
            raise KeyError(scope.group)
        ids = _narrow(ids, {r[0] for r in c.execute(
            "SELECT item_id FROM desk_group_items WHERE group_id=?", (scope.group,))})
    return filters, None if ids is None else frozenset(ids)


def _narrow(ids, found):
    return found if ids is None else ids & found


def search(svc, query: str, scope: Scope | None = None, limit: int = 10,
           mode: str = "hybrid") -> SearchResult:
    """Search inside `scope` ("fts" calls no model); hits outside it never appear."""
    filters, ids = resolve(svc, scope)
    return search_ex(svc, query, limit=limit, filters=filters, mode=mode, item_ids=ids)


def members(svc, scope: Scope | None = None) -> list[dict]:
    """Live items in `scope` as {id, title, kind, shelf}, newest first."""
    filters, ids = resolve(svc, scope)
    if ids is not None:
        filters["item_ids"] = ids
    if ids is not None and not ids or filters.get("kind") == "segment":
        return []
    where, args = _item_where(filters)
    rows = svc.conn.execute(
        "SELECT k.id, k.title, k.kind, COALESCE(k.shelf_id,'other') AS shelf FROM knowledge_items k"
        f" WHERE k.deleted_at IS NULL{where} ORDER BY k.created_at DESC, k.id", args)
    return [dict(r) for r in rows]


def read_note(svc, item_id: str) -> dict:
    """The full item view the dashboard shows (note units, citations, related, topics)."""
    return api.item_detail(svc, item_id)


def related(svc, item_id: str) -> list[dict]:
    """Items linked to this one: {id, title, type, score}."""
    return api.item_detail(svc, item_id)["related"]


def read_source(svc, ident: str, span: tuple[int, int] | None = None) -> dict:
    """Source segments in reading order. `ident` is a source id or the id of an item made from it;
    `span` is (start, end) segment positions, end exclusive, at most MAX_SPAN long."""
    src = svc.conn.execute("SELECT id, title, url, platform FROM sources WHERE id=?",
                           (ident,)).fetchone()
    if src is None:
        item = knowledge.get_item(svc.conn, ident)
        src = item and item["source_id"] and svc.conn.execute(
            "SELECT id, title, url, platform FROM sources WHERE id=?", (item["source_id"],)
        ).fetchone()
    if not src:
        raise KeyError(ident)
    lo, hi = span or (0, MAX_SPAN)
    if lo < 0 or not 0 < hi - lo <= MAX_SPAN:
        raise ValueError(f"span must be (start, end) with 0 < end - start <= {MAX_SPAN}")
    rows = svc.conn.execute(
        "SELECT id, idx, locator, text FROM segments WHERE source_id=? AND idx>=? AND idx<?"
        " ORDER BY idx", (src["id"], lo, hi))
    return {"source": {**dict(src), "url": api.safe_url(src["url"])},
            "segments": [{"segment_id": r["id"], "idx": r["idx"], "locator": r["locator"],
                          "text": r["text"]} for r in rows]}


def list_shelves(svc) -> list[dict]:
    """Shelves with note counts."""
    return api.shelves(svc)["shelves"]


def list_groups(svc) -> list[dict]:
    """Desk groups with their live members."""
    return api.desk(svc)["groups"]


def list_topics(svc) -> list[dict]:
    """Topics with live item counts."""
    return api.topics(svc)


def compare(svc, ids: list[str]) -> dict:
    """Aligned excerpts and numeric and date differences for 2 to 5 live items; no model call."""
    if not 2 <= len(ids) <= 5:
        raise ValueError("compare takes 2 to 5 item ids")
    items = []
    for i in ids:
        it = knowledge.get_item(svc.conn, i)
        if it is None or it["deleted_at"]:
            raise KeyError(i)
        items.append(it)
    return compare_items(items)
