"""The dashboard route table: stable id, method, URL pattern and handler for every API route.

`ROUTES` is the public export. A handler is `fn(h, svc, match, query)`: it returns the JSON body
(None is JSON null) or RESPONDED once it wrote the response itself. `strict` routes answer 405 for
an unsupported method; the others fall through to 404.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import unquote

from pith import access, settings
from pith.dashboard import api, capabilities, channels_api, stream

RESPONDED = object()  # sentinel: the handler already sent its own response
_ID = r"([0-9A-Za-z]{1,64})"
_SHELF = r"([0-9a-z-]{1,64})"


@dataclass(frozen=True)
class Route:
    """One API route: unique `id`, HTTP `method`, full-match regex `pattern`, `handler`."""

    id: str
    method: str
    pattern: str
    handler: Callable
    strict: bool = True


def _body_then(h, fn):
    h.json_body()  # drain the request body so the connection stays in sync
    return fn()


def _clarify(h, svc, x, _q):
    body = h.json_body()
    return api.clarify(svc, x[1], body.get("text") if isinstance(body, dict) else None)


def _ask(h, svc, _x, _q):
    body = h.json_body()
    q = body.get("q") if isinstance(body, dict) else None
    scope = access.scope_from(body.get("scope") if isinstance(body, dict) else None)
    if not stream.wants_stream(h):
        return api.ask(svc, q, scope)
    stream.ask(h, svc, q, scope)
    return RESPONDED


def _list(q, key):
    return tuple(v for v in q.get(key, "").split(",") if v)


def _search(_h, svc, _x, q):
    """Search; `shelf` and `ids` (comma lists) and `group` scope it like `access.Scope`."""
    _, ids = access.resolve(svc, access.Scope(
        shelves=_list(q, "shelf"), group=q.get("group") or None,
        item_ids=_list(q, "ids") if q.get("ids") else None))
    return api.search(svc, q.get("q", ""), {k: q.get(k) for k in ("kind", "topic", "provenance")},
                      item_ids=ids)


def _config_save(h, svc, _x, _q):
    new = settings.save(svc.cfg, h.json_body())
    h.server.apply_config(new)
    return settings.view(new)


def _blob(h, svc, x, _q):
    stream.send_blob(h, svc, unquote(x[1]))
    return RESPONDED


def _simple(name: str) -> Route:
    return Route(f"{name}.get", "GET", f"/api/{name}", lambda h, s, x, q: getattr(api, name)(s),
                 strict=False)


ROUTES: tuple[Route, ...] = (
    Route("desk.get", "GET", "/api/desk", lambda h, s, x, q: api.desk(s)),
    Route("desk.update", "PATCH", "/api/desk",
          lambda h, s, x, q: api.desk_update(s, h.json_body())),
    Route("desk.organize", "POST", "/api/desk/organize",
          lambda h, s, x, q: _body_then(h, lambda: api.desk_organize(s))),
    Route("desk.undo_auto", "POST", "/api/desk/undo-auto",
          lambda h, s, x, q: api.desk_undo_auto(s, h.json_body())),
    Route("inbox.list", "GET", "/api/inbox", lambda h, s, x, q: api.inbox_list(s, q.get("status"))),
    Route("inbox.submit", "POST", "/api/inbox",
          lambda h, s, x, q: api.inbox_submit(s, h.submission())),
    Route("inbox.get", "GET", rf"/api/inbox/{_ID}", lambda h, s, x, q: api.inbox_get(s, x[1])),
    Route("inbox.remove", "DELETE", rf"/api/inbox/{_ID}",
          lambda h, s, x, q: api.inbox_remove(s, x[1])),
    Route("inbox.retry", "POST", rf"/api/inbox/{_ID}/retry",
          lambda h, s, x, q: _body_then(h, lambda: api.retry(s, x[1]))),
    Route("inbox.clarify", "POST", rf"/api/inbox/{_ID}/clarify", _clarify),
    Route("inbox.attach", "POST", rf"/api/inbox/{_ID}/attach",
          lambda h, s, x, q: api.attach(s, x[1], h.submission())),
    Route("search.get", "GET", "/api/search", _search, strict=False),
    Route("library.get", "GET", "/api/library", lambda h, s, x, q: api.library(
        s, q, int(q["limit"]) if q.get("limit", "").isdigit() else 40), strict=False),
    Route("ask.post", "POST", "/api/ask", _ask, strict=False),
    Route("shelves.list", "GET", "/api/shelves", lambda h, s, x, q: api.shelves(s)),
    Route("shelves.create", "POST", "/api/shelves",
          lambda h, s, x, q: api.shelf_create(s, h.json_body())),
    Route("shelves.update", "PATCH", rf"/api/shelves/{_SHELF}",
          lambda h, s, x, q: api.shelf_update(s, x[1], h.json_body())),
    Route("shelves.delete", "DELETE", rf"/api/shelves/{_SHELF}",
          lambda h, s, x, q: api.shelf_delete(s, x[1])),
    Route("items.get", "GET", rf"/api/items/{_ID}", lambda h, s, x, q: api.item_detail(s, x[1])),
    Route("items.update", "PATCH", rf"/api/items/{_ID}",
          lambda h, s, x, q: api.item_update(s, x[1], h.json_body())),
    Route("items.delete", "DELETE", rf"/api/items/{_ID}",
          lambda h, s, x, q: api.item_delete(s, x[1])),
    Route("items.still_remove", "DELETE", rf"/api/items/{_ID}/stills/{_ID}",
          lambda h, s, x, q: api.still_remove(s, x[1], x[2])),
    Route("items.reprocess", "POST", rf"/api/items/{_ID}/reprocess",
          lambda h, s, x, q: _body_then(h, lambda: api.item_reprocess(s, x[1]))),
    Route("items.note", "POST", rf"/api/items/{_ID}/note",
          lambda h, s, x, q: api.item_note(s, x[1], h.json_body())),
    Route("items.viewed", "POST", rf"/api/items/{_ID}/viewed",
          lambda h, s, x, q: _body_then(h, lambda: api.item_viewed(s, x[1]))),
    Route("resurface.get", "GET", "/api/resurface",
          lambda h, s, x, q: api.resurface(s), strict=False),
    Route("entries.list", "GET", "/api/entries",
          lambda h, s, x, q: api.entries(s, q), strict=False),
    Route("entries.update", "PATCH", rf"/api/entries/{_ID}",
          lambda h, s, x, q: api.entry_update(s, x[1], h.json_body())),
    *(_simple(n) for n in ("topics", "duplicates", "digest", "privacy", "state")),
    Route("blob.get", "GET", "/api/blob/([^/]+)", _blob),
    Route("config.get", "GET", "/api/config", lambda h, s, x, q: settings.view(s.cfg)),
    Route("config.save", "POST", "/api/config", _config_save),
    Route("channels.overview", "GET", "/api/channels", channels_api.overview),
    Route("channels.connect", "POST", "/api/channels/(telegram|imap)",
          channels_api.connect_channel),
    Route("channels.disconnect", "DELETE", "/api/channels/(telegram|imap)",
          channels_api.disconnect),
    Route("channels.test", "POST", "/api/channels/(telegram|imap)/test",
          channels_api.check_channel),
    Route("channels.pair", "POST", "/api/channels/telegram/pair", channels_api.pair),
    Route("capabilities.get", "GET", "/api/capabilities",
          lambda h, s, x, q: capabilities.view(s.cfg)),
    Route("providers.detect", "GET", "/api/providers/detect",
          lambda h, s, x, q: {"providers": settings.detect()}),
    Route("models.list", "GET", "/api/models",
          lambda h, s, x, q: {"models": settings.list_models(q.get("base_url"))}),
)
