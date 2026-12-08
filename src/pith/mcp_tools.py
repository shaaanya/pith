"""The tools a local MCP client may call: read-only wrappers over `pith.access`.

No SDK import here, so the layer is testable without the optional `mcp` package. Every tool
returns JSON-ready data or `{"error": {"code", "message"}}`; text is size-capped; search is
keyword-only so no model is ever called. When the server is started with a `Scope`, every tool
stays inside it and the listing tools (which would reveal what lies outside) are not offered."""
import functools
import sqlite3
from collections.abc import Callable

from pith import access
from pith.access import Scope

MAX_HITS = 25
MAX_TEXT = 4000   # characters of any one string in a result
MAX_ITEMS = 200   # entries of any one list in a result
_TRUNCATED = " [truncated]"


def _cap(value):
    """`value` with long strings and long lists cut, so one call cannot return the whole home."""
    if isinstance(value, str):
        return value if len(value) <= MAX_TEXT else value[:MAX_TEXT] + _TRUNCATED
    if isinstance(value, list):
        return [_cap(v) for v in value[:MAX_ITEMS]]
    if isinstance(value, dict):
        return {k: _cap(v) for k, v in value.items()}
    return value


def _error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def _safe(fn):
    """Turn lookup and argument failures into structured errors and cap the result."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return _cap(fn(*args, **kwargs))
        except KeyError as e:
            return _error("not_found", f"unknown id {e.args[0]!r}")
        except ValueError as e:
            return _error("invalid_argument", str(e))
        except sqlite3.Error as e:
            return _error("unavailable", f"the database could not be read: {e}")
    return run


def make_tools(svc, scope: Scope | None = None) -> dict[str, Callable]:
    """name -> typed function for each tool; `scope` fixes what every tool may see."""
    scoped = scope is not None and scope != Scope()

    def visible() -> set[str]:
        return {m["id"] for m in access.members(svc, scope)}

    def allow(item_id: str):
        if scoped and item_id not in visible():
            raise KeyError(item_id)

    @_safe
    def search(query: str, limit: int = 10) -> dict:
        """Keyword search over saved notes. Returns hits with title, snippet, source and locator."""
        res = access.search(svc, query, scope, limit=max(1, min(limit, MAX_HITS)), mode="fts")
        return {"hits": [{"id": h.item_id, "title": h.title, "snippet": h.snippet,
                          "kind": h.kind, "source_url": h.source_url, "locator": h.locator,
                          "score": h.score} for h in res.hits],
                "warnings": res.warnings}

    @_safe
    def read_note(item_id: str) -> dict:
        """One note in full: body, units with their cited passages, topics and related notes."""
        allow(item_id)
        note = access.read_note(svc, item_id)
        if scoped:
            keep = visible()
            note["related"] = [r for r in note["related"] if r["id"] in keep]
        return note

    @_safe
    def related(item_id: str) -> dict:
        """Notes linked to this one."""
        allow(item_id)
        keep = visible() if scoped else None
        return {"related": [r for r in access.related(svc, item_id)
                            if keep is None or r["id"] in keep]}

    @_safe
    def read_source(ident: str, start: int = 0, end: int = access.MAX_SPAN) -> dict:
        """Source text in reading order. `ident` is a source id or a note id; `start` and `end`
        select segment positions (end exclusive, at most 200 apart)."""
        if scoped:
            row = svc.conn.execute("SELECT id FROM knowledge_items WHERE source_id=? OR id=?",
                                   (ident, ident)).fetchall()
            if not {r["id"] for r in row} & visible():
                raise KeyError(ident)
        return access.read_source(svc, ident, (start, end))

    @_safe
    def compare(item_ids: list[str]) -> dict:
        """Aligned excerpts and number or date differences for 2 to 5 notes. The differences
        are candidates to check, not verdicts."""
        for i in item_ids:
            allow(i)
        return access.compare(svc, item_ids)

    @_safe
    def list_shelves() -> dict:
        """Shelves with note counts."""
        return {"shelves": access.list_shelves(svc)}

    @_safe
    def list_groups() -> dict:
        """Desk groups and the notes in each."""
        return {"groups": access.list_groups(svc)}

    @_safe
    def list_topics() -> dict:
        """Topics with note counts."""
        return {"topics": access.list_topics(svc)}

    tools = {"search": search, "read_note": read_note, "related": related,
             "read_source": read_source, "compare": compare}
    if not scoped:
        tools |= {"list_shelves": list_shelves, "list_groups": list_groups,
                  "list_topics": list_topics}
    return tools
