"""Dashboard logic as plain functions over Services (no HTTP here).

The server only routes and the UI only renders. Errors: ValueError -> 400, KeyError -> 404 (the
server maps them). Every URL sent to the UI is http(s) or None.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlparse

from pith import digest as digest_mod
from pith import doctor
from pith.domain.display import clip, display_title, inbox_label, plain
from pith.inbox.ingest import handle, safe_filename
from pith.retrieval import ask as ask_mod
from pith.retrieval import search as search_mod
from pith.retrieval import time_context
from pith import resurface as resurface_mod
from pith.pipeline import heal as heal_mod, place as place_mod, runner as runner_mod
from pith.store import entries as entry_store, knowledge, shelves as shelf_store, state as state_store, stills
from pith.pipeline import evidence, group, shapes
from pith.store import desk as desk_store

MAX_TEXT = 200_000  # clarification / body edits
MAX_TITLE = 500
MAX_QUERY = 2000
_ID = re.compile(r"[0-9A-Za-z]{1,64}")
_INLINE = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}  # SVG/HTML are never rendered inline
_STATUSES = ("new", "pending", "processing", "processed", "failed", "needs_clarification", "routed")


def safe_url(u) -> str | None:
    """Return the URL only if it is http(s) with a host, else None."""
    if not isinstance(u, str):
        return None
    p = urlparse(u.strip())
    return u.strip() if p.scheme in ("http", "https") and p.netloc else None


def _str(body, key, *, required=True, cap=MAX_TEXT) -> str | None:
    v = body.get(key) if isinstance(body, dict) else None
    if v is None and not required:
        return None
    if not isinstance(v, str) or (required and not v.strip()):
        raise ValueError(f"{key} must be a non-empty string")
    if len(v) > cap:
        raise ValueError(f"{key} too long (max {cap} characters)")
    return v


def _id(v) -> str:
    if not isinstance(v, str) or not _ID.fullmatch(v):
        raise KeyError(v)
    return v


# ---- status / privacy
def state(s) -> dict:
    """Counts and flags for the status header."""
    counts = {k: 0 for k in _STATUSES}
    for r in s.conn.execute("SELECT status, count(*) n FROM inbox_items GROUP BY status"):
        counts[r["status"]] = r["n"]
    jobs = {
        r["state"]: r["n"]
        for r in s.conn.execute("SELECT state, count(*) n FROM jobs GROUP BY state")
    }
    return {
        "counts": counts,
        "jobs": jobs,
        "items": s.conn.execute(
            "SELECT count(*) FROM knowledge_items WHERE deleted_at IS NULL"
        ).fetchone()[0],
        "backends": s.registry.describe(),
        "model": _model_status(s),
        "allow_remote": s.cfg.allow_remote,
        "capture": {"watch": [str(d) for d in s.cfg.watch_dirs],
                    "http": f"{s.cfg.http_bind}:{s.cfg.http_port}"},
    }


def privacy(s) -> dict:
    """Backends, locality and egress summary for the settings view."""
    backends = [
        {"name": n, "locality": b.locality, "type": getattr(b, "type", None)}
        for n, b in s.registry.backends.items()
    ]
    return {
        "allow_remote": s.cfg.allow_remote,
        "backends": backends,
        "skipped": list(s.registry.skipped),
        "egress": doctor.egress_report(s.cfg),
        "note": "remote backends receive text only when allow_remote is true",
    }


# ---- inbox
def _what(r) -> str:
    return inbox_label(r, 120)


def _inbox_row(r) -> dict:
    return {
        "id": r["id"],
        "status": r["status"],
        "error": r["error"],
        "content_type": r["content_type"],
        "kind_hint": r["kind_hint"],
        "what": _what(r),
        "url": safe_url(r["payload_text"] if r["kind_hint"] == "url" else None),
        "submitted_at": r["submitted_at"],
        "updated_at": r["updated_at"],
        "attempts": r["attempts"],
        "source_id": r["source_id"],
        "user_context": r["user_context"],
        "model_state": r["model_state"],  # None | pending | failed: was the notes model really used
        "model_note": r["model_note"],
    }


def _from_note(s, source_id, n=240) -> dict:
    """The headline and first lines of the source's note (knowledge, not commentary), for an inbox row."""
    r = s.conn.execute("SELECT title, body FROM knowledge_items WHERE source_id=? AND kind IN ('note','summary')"
                       " AND deleted_at IS NULL ORDER BY kind LIMIT 1", (source_id,)).fetchone() \
        if source_id else None
    return {"title": display_title(r["title"]) if r else None, "preview": _lead(r["body"], n) if r else None}


def inbox_list(s, status: str | None, limit: int = 200) -> list[dict]:
    """Inbox rows, optionally filtered by status. Rows handed to a connector are listed only when
    asked for by status: the dashboard has no surface for them yet (`pith inbox` shows them)."""
    if status and status not in _STATUSES:
        raise ValueError("unknown status")
    return [{**_inbox_row(r), **_from_note(s, r["source_id"])}
            for r in s.inbox.list(status or None, limit) if status or r["status"] != "routed"]


def inbox_submit(s, body) -> dict:
    """Submit a URL, text or file body through the shared ingest path."""
    return handle(s.inbox, body, adapter="dashboard")


def inbox_get(s, iid: str) -> dict:
    """One inbox row with the knowledge items derived from it."""
    r = s.inbox.get(_id(iid))
    out = _inbox_row(r)
    out["items"] = (
        [
            {"id": k["id"], "title": k["title"], "kind": k["kind"], "provenance": k["provenance"]}
            for k in s.conn.execute(
                "SELECT id, title, kind, provenance FROM knowledge_items"
                " WHERE source_id=? AND deleted_at IS NULL ORDER BY created_at",
                (r["source_id"],),
            )
        ]
        if r["source_id"]
        else []
    )
    out["events"] = [
        dict(e)
        for e in s.conn.execute(
            "SELECT at, stage, status, detail FROM processing_events WHERE inbox_id=? ORDER BY id",
            (iid,),
        )
    ]
    out["has_blob"] = bool(r["blob_sha256"])
    out["blob_sha256"] = r["blob_sha256"]
    return out


def retry(s, iid: str) -> dict:
    """Re-queue a failed or clarification-pending item."""
    s.inbox.retry(_id(iid))
    return {"ok": True}


def inbox_remove(s, iid: str) -> dict:
    """Forget a failed or needs-you save that produced no note."""
    s.inbox.remove(_id(iid))
    return {"ok": True}


def clarify(s, iid: str, text) -> dict:
    """Attach the user clarification to an item and re-queue it."""
    t = _str({"text": text}, "text")
    s.inbox.clarify(_id(iid), t.strip())
    return {
        "ok": True,
        "note": "queued. Your text replaces the content only for a login/paywall, blocked page or "
        "empty/textless item; limits (file too large) and missing backends (OCR, "
        "transcriber) stay as they are, because pasted text cannot fix them (you will see "
        "'cannot fix this').",
    }


def attach(s, iid: str, body) -> dict:
    """Give a stuck save the file itself (a video or a screenshot) and re-queue it."""
    file = body.get("file") if isinstance(body, dict) else None
    if not isinstance(file, (bytes, bytearray)) or not file:
        raise ValueError("attach a file (multipart or raw body)")
    s.inbox.attach(_id(iid), bytes(file), safe_filename(body.get("filename")))
    return {"ok": True}


# ---- items
def _live_item(s, item_id):
    it = knowledge.get_item(s.conn, _id(item_id))
    if it is None or it["deleted_at"]:
        raise KeyError(item_id)
    return it


def _model_of(c, source_id) -> dict | None:
    """Why this item's note was made without the model, or None when the model did its part.
    {"state": "pending" (model unreachable, will re-run) | "failed" (model up, nothing usable),
    "note": the reason}. The UI offers a retry; `heal` retries pending ones by itself."""
    r = c.execute("SELECT model_state, model_note FROM inbox_items WHERE source_id=? AND"
                  " model_state IS NOT NULL LIMIT 1", (source_id,)).fetchone() if source_id else None
    return {"state": r["model_state"], "note": r["model_note"]} if r else None


def _model_status(s) -> dict:
    """The notes model right now (cached a few seconds) and how many items wait for it."""
    h = s.registry.model_health()
    return {"configured": h is not None, "ok": None if h is None else h.ok,
            "detail": None if h is None else h.detail, "waiting": heal_mod.flagged(s.conn)}


def _placement(by, why) -> dict:
    """Placement as the UI words it: you | model | reason | site | default | none."""
    ui = {"user": "you", "model": "model", "default": "default"}.get(by, "none")
    if by == "rule":
        ui = "site" if (why or "").startswith("Saved from") else "reason"
    return {"by": ui, "why": why or "Not placed yet"}


def item_detail(s, item_id: str) -> dict:
    """A knowledge item with its source, provenance, links and related items."""
    it = _live_item(s, item_id)
    c = s.conn
    src = (
        c.execute("SELECT * FROM sources WHERE id=?", (it["source_id"],)).fetchone()
        if it["source_id"]
        else None
    )
    cites = []
    for sid in it["segment_refs"]:
        g = c.execute("SELECT locator, text FROM segments WHERE id=?", (sid,)).fetchone()
        if g:
            cites.append({"segment_id": sid, "locator": g["locator"], "text": g["text"][:600]})
    rel = []
    for r in c.execute(
        "SELECT r.type, r.score, k.id, k.title FROM relations r JOIN knowledge_items k"
        " ON k.id = CASE WHEN r.item_a=? THEN r.item_b ELSE r.item_a END"
        " WHERE (r.item_a=? OR r.item_b=?) AND k.deleted_at IS NULL ORDER BY r.score DESC LIMIT 20",
        (item_id, item_id, item_id),
    ):
        rel.append({"id": r["id"], "title": r["title"], "type": r["type"], "score": r["score"]})
    inbox = (
        [
            {"inbox_id": r["inbox_id"], "url": safe_url(r["url"]), "added_at": r["added_at"]}
            for r in c.execute(
                "SELECT inbox_id, url, added_at FROM provenance_log WHERE source_id=? ORDER BY id",
                (it["source_id"],),
            )
        ]
        if it["source_id"]
        else []
    )
    data = it["data"]
    return {
        "note": _note_extra(c, it) if it["kind"] == "note" else None,
        "id": it["id"],
        "kind": it["kind"],
        "title": it["title"],
        "body": it["body"],
        "shelf": it["shelf_id"] or "other",
        "placement": _placement(it["placement_by"], it["placement_why"]),
        "state": state_store.get(c, it["source_id"] or it["id"]),
        "last_viewed_at": it["last_viewed_at"],
        "entries": entry_store.for_item(c, it["id"]),
        "provenance": it["provenance"],
        "confidence": it["confidence"],
        "user_edited": bool(it["user_edited"]),
        "text_edited": bool(it["user_edited"]) and not data.get("renamed_only"),
        "flagged": bool(it["flagged"]),
        "has_mentions": c.execute("SELECT 1 FROM knowledge_items WHERE source_id=? AND kind='mentions'"
                                  " AND deleted_at IS NULL", (it["source_id"],)).fetchone() is not None,
        "version": it["version"],
        "extracted_by": it["extracted_by"],
        "created_at": it["created_at"],
        "updated_at": it["updated_at"],
        "dates": time_context.view(time_context.item_dates(c, it["source_id"], it["created_at"])),
        "evidence": data.get("evidence"),
        "support": (evidence.render(data["records"], it["body"], _segments_by_idx(c, it["source_id"]),
                                    edited=bool(it["user_edited"]) and not data.get("renamed_only")) if data.get("records") else None),
        "read_as": shapes.read_as(src["content_type"], data.get("read_as")) if src and src["content_type"] else None,
        "source": {
            "id": src["id"],
            "title": src["title"],
            "url": safe_url(src["url"]),
            "platform": src["platform"],
            "content_type": src["content_type"],
            "blob_sha256": src["blob_sha256"],
        }
        if src
        else None,
        "stills": stills.for_source(c, it["source_id"]),
        "citations": cites,
        "related": rel,
        "inbox": inbox,
        "model": _model_of(c, it["source_id"]),
        "topics": [
            r[0]
            for r in c.execute(
                "SELECT t.name FROM item_topics i JOIN topics t ON t.id=i.topic_id"
                " WHERE i.item_id=? ORDER BY t.name",
                (item_id,),
            )
        ],
        "entities": [
            r[0]
            for r in c.execute(
                "SELECT e.name FROM item_entities i JOIN entities e ON e.id=i.entity_id"
                " WHERE i.item_id=? ORDER BY e.name",
                (item_id,),
            )
        ],
    }


def _segments_by_idx(c, source_id) -> dict:
    """{idx: {id, text}} of a source's segments, for checking evidence records against the text."""
    if not source_id:
        return {}
    return {r["idx"]: {"id": r["id"], "text": r["text"]} for r in c.execute(
        "SELECT id, idx, text FROM segments WHERE source_id=?", (source_id,))}


def _note_extra(c, it) -> dict:
    """What a note rests on: each unit with the locator of the source segment that supports it,
    plus the honest processing record (limits, gaps, dropped units, repaired terms)."""
    d, locs = it["data"], {}
    if it["source_id"]:
        locs = {r["idx"]: r["locator"] for r in c.execute(
            "SELECT idx, locator FROM segments WHERE source_id=?", (it["source_id"],))}
    segs = _segments_by_idx(c, it["source_id"])
    units = [{"type": u.get("type"), "text": u.get("text"), "support": u.get("support"),
              "focus": bool(u.get("focus")), "locator": locs.get(u.get("segment_idx")),
              "evidence": evidence.render(u.get("records"), u.get("text"), segs) if u.get("records") else None}
             for u in d.get("units", [])]
    return {"units": units, "intent": d.get("intent"), "limits": d.get("limits", []),
            "gaps": d.get("gaps", []), "dropped": d.get("dropped", {}),
            "repairs": d.get("repairs", []), "stats": d.get("stats", {}),
            "version": d.get("version"), "takeaway": d.get("context") or None}


def item_update(s, item_id: str, body) -> dict:
    """Edit an item (title/body) and/or move it to a shelf; user edits and moves are preserved on
    reprocess."""
    keys = {"title", "body", "shelf", "done", "snooze_until", "hidden", "remind_at"}
    if not isinstance(body, dict) or not body or set(body) - keys:
        raise ValueError("body must be an object with title, body, shelf, done, snooze_until, "
                         "hidden and/or remind_at")
    flags = {}
    for k in ("done", "hidden"):
        if k in body:
            if not isinstance(body[k], bool):
                raise ValueError(f"{k} must be true or false")
            flags[k] = body[k]
    for k in ("snooze_until", "remind_at"):
        if k in body:
            flags[k] = body[k]  # validated by the store: ISO string or null
    fields = {}
    if "title" in body:
        fields["title"] = _str(body, "title", cap=MAX_TITLE)
    if "body" in body:
        fields["body"] = _str(body, "body")
    again = "shelf" in body and body["shelf"] is None  # let Pith decide again
    shelf = _str(body, "shelf", cap=64) if "shelf" in body and not again else None
    it = _live_item(s, item_id)
    if again:
        src = s.conn.execute("SELECT url FROM sources WHERE id=?", (it["source_id"],)).fetchone()
        host = urlparse(src["url"]).netloc if src and src["url"] else None
        try:
            intent = runner_mod.intent_of(s.inbox.get(_inbox_id_of(s, item_id)))
        except KeyError:
            intent = None
        shelf_id, by, why = place_mod.rules(intent, host, True)
        shelf_store.set_placement(s.conn, item_id, shelf_id, by, why)
    if shelf is not None:
        try:
            shelf_store.set_placement(s.conn, item_id, shelf, "user", "You put it here")
        except KeyError as e:
            raise ValueError(f"unknown shelf {shelf!r}") from e
    if flags:
        state_store.set_state(s.conn, state_store.owner_of(s.conn, item_id), **flags)
    if fields:
        renamed_only = fields.get("body", it["body"]).strip() == it["body"].strip() and (
            not it["user_edited"] or bool(it["data"].get("renamed_only")))
        knowledge.update_item(s.conn, item_id, **fields, data={**it["data"], "renamed_only": renamed_only})
    return item_detail(s, item_id)


def item_viewed(s, item_id: str) -> dict:
    """Record that the note was opened (feeds "pick up where you left off")."""
    _live_item(s, item_id)
    state_store.mark_viewed(s.conn, item_id)
    return {"ok": True}


def entries(s, q: dict) -> dict:
    """Entries across notes (newest note first), optionally for one shelf and done or not."""
    where, args = ["k.deleted_at IS NULL"], []
    if q.get("shelf"):
        where.append("COALESCE(k.shelf_id,'other')=?")
        args.append(q["shelf"])
    if q.get("done") in ("0", "1"):
        where.append("e.done_at IS " + ("NOT NULL" if q["done"] == "1" else "NULL"))
    lim = int(q["limit"]) if str(q.get("limit", "")).isdigit() else 200
    rows = s.conn.execute(
        "SELECT e.id, e.text, e.done_at, e.remind_at, e.position, k.id AS nid, k.title, k.shelf_id"
        " FROM entries e JOIN knowledge_items k ON k.id=e.item_id WHERE " + " AND ".join(where) +
        " ORDER BY k.created_at DESC, k.id, e.position LIMIT ?", (*args, max(1, min(lim, 1000)))
    ).fetchall()
    return {"entries": [{"id": r["id"], "text": r["text"], "done_at": r["done_at"],
                         "remind_at": r["remind_at"], "note": {"id": r["nid"], "title": r["title"],
                                  "shelf": r["shelf_id"] or "other"}} for r in rows]}


def resurface(s) -> dict:
    """Older notes worth bringing back, each with the reason (never a random pick); may be empty."""
    return {"items": resurface_mod.resurface(s.conn)}


def entry_update(s, entry_id: str, body) -> dict:
    """Tick or untick one entry and/or set its reminder date (ISO string, or null to clear)."""
    if (not isinstance(body, dict) or not body or set(body) - {"done", "remind_at"}
            or ("done" in body and not isinstance(body["done"], bool))):
        raise ValueError("expected {done: true|false} and/or {remind_at: ISO time|null}")
    out = None
    if "remind_at" in body:
        out = entry_store.set_remind(s.conn, entry_id, body["remind_at"])
    if "done" in body:
        out = entry_store.set_done(s.conn, entry_id, body["done"])
    return out


def item_delete(s, item_id: str) -> dict:
    """Soft-delete a note with everything made from the same source (its insights too), so it is
    gone from the library and from search. The original file is kept."""
    it = _live_item(s, item_id)
    for (i,) in s.conn.execute("SELECT id FROM knowledge_items WHERE deleted_at IS NULL AND"
                               " (id=? OR source_id=?)", (item_id, it["source_id"])).fetchall():
        knowledge.delete_item(s.conn, i)
    stills.purge(s.conn, s.blobs, it["source_id"])
    return {"ok": True}


def still_remove(s, item_id: str, still_id: str) -> dict:
    """The user removes one still from a note's source (KeyError when it is not that source's)."""
    it = _live_item(s, item_id)
    if not still_id.isdigit():
        raise KeyError(still_id)
    row = s.conn.execute("SELECT source_id FROM source_stills WHERE id=?", (int(still_id),)).fetchone()
    if row is None or row["source_id"] != it["source_id"]:
        raise KeyError(still_id)
    stills.remove(s.conn, s.blobs, int(still_id))
    return {"ok": True}


def _inbox_id_of(s, item_id: str) -> str:
    """The inbox row that produced this item's source (KeyError when there is none)."""
    it = _live_item(s, item_id)
    row = (
        s.conn.execute(
            "SELECT id FROM inbox_items WHERE source_id=? ORDER BY submitted_at LIMIT 1",
            (it["source_id"],),
        ).fetchone()
        if it["source_id"]
        else None
    )
    if row is None:
        raise KeyError("no inbox item to reprocess")
    return row["id"]


def item_reprocess(s, item_id: str) -> dict:
    """Re-run the pipeline for the item source."""
    iid = _inbox_id_of(s, item_id)
    s.inbox.retry(iid)
    return {"ok": True, "inbox_id": iid}


def item_note(s, item_id: str, body) -> dict:
    """Add the user's own words (why it was saved, what to keep) and re-run the pipeline."""
    if not isinstance(body, dict) or set(body) - {"text"}:
        raise ValueError("expected {text}")
    text = _str(body, "text")
    iid = _inbox_id_of(s, item_id)
    s.inbox.note_and_requeue(iid, text)
    return {"ok": True, "inbox_id": iid}


# ---- search / ask
def _hit(h) -> dict:
    return {
        "item_id": h.item_id,
        "segment_id": h.segment_id,
        "source_id": h.source_id,
        "title": h.title,
        "snippet": h.snippet,
        "source_url": safe_url(h.source_url),
        "locator": h.locator,
        "provenance": h.provenance,
        "kind": h.kind,
        "score": h.score,
        "matched_by": list(h.matched_by),
    }


def _note_ids(s, source_ids) -> dict:
    """source_id -> id of the note (or legacy summary) a search hit or excerpt should open."""
    ids = sorted({x for x in source_ids if x})
    if not ids:
        return {}
    return {r["source_id"]: r["id"] for r in s.conn.execute(
        "SELECT k.source_id, k.id FROM knowledge_items k WHERE k.deleted_at IS NULL AND "
        f"{_NOTE} AND k.source_id IN ({','.join('?' * len(ids))}) ORDER BY k.created_at DESC",
        ids)}


def _with_notes(s, rows: list[dict], key: str) -> list[dict]:
    """Add note_id (the note to open) to each hit or excerpt."""
    notes = _note_ids(s, [r.get(key) for r in rows])
    return [{**r, "note_id": notes.get(r.get(key)) or r.get("item_id")} for r in rows]


def search(s, q: str, filters: dict, limit: int = 20, item_ids=None) -> dict:
    """Hybrid search with filters; reports the retrieval mode. `item_ids` restricts the hits."""
    if not isinstance(q, str) or len(q) > MAX_QUERY:
        raise ValueError("q must be a string")
    res = search_mod.search_ex(s, q, limit=limit, filters={k: v for k, v in filters.items() if v},
                              item_ids=item_ids)
    return {
        "mode": res.mode,
        "warnings": res.warnings,
        "egress": res.egress,
        "hits": time_context.with_dates(
            s.conn, _with_notes(s, [_hit(h) for h in res.hits], "source_id")),
    }


def ask_question(q) -> str:
    """The validated, stripped question (ValueError when missing or too long)."""
    return _str({"q": q}, "q", cap=MAX_QUERY).strip()


def ask_view(s, a) -> dict:
    """An `Answer` as the dashboard returns it: safe links, excerpts tied to their notes."""
    d = a.to_dict()
    for e in d["retrieved"]:
        e["url"] = safe_url(e["url"])
        e["deep_link"] = safe_url(e["deep_link"])
        e["dates"] = time_context.view(e["dates"]) if e.get("dates") else None
    d["deep_links"] = [u for u in map(safe_url, d["deep_links"]) if u]
    d["retrieved"] = _with_notes(s, d["retrieved"], "source_id")
    return d


def ask(s, q, scope=None) -> dict:
    """Answer a question from cited excerpts, inside `scope` (an `access.Scope`) when given."""
    return ask_view(s, ask_mod.ask(s, ask_question(q), scope=scope))


# ---- library views
_NOTE = knowledge.NOTE_SQL


def _lead(body: str, n: int = 220) -> str | None:
    """First knowledge lines of a note body as plain text (no headings, no 'Why saved', no
    Markdown), cut at a word boundary, for a list row."""
    lines = [plain(re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", x)) for x in (body or "").splitlines()
             if x.strip() and not x.lstrip().startswith(("#", "**Why saved", "**Limits", "```"))]
    return clip(" · ".join(x for x in lines if x), n) or None


def library(s, q: dict, limit: int = 40) -> dict:
    """Notes newest first (cursor = created_at|id), plus what is in flight and what needs the user.
    `unsorted=1` keeps the notes you have not put on a shelf yourself.

    `active` and `attention` are only returned for the first page. Filters: topic, type
    (sources.content_type)."""
    limit = max(1, min(limit, 100))
    where, args = [_NOTE, "k.deleted_at IS NULL"], []
    if q.get("topic"):
        where.append("EXISTS (SELECT 1 FROM item_topics i JOIN topics t ON t.id=i.topic_id"
                     " WHERE i.item_id=k.id AND t.name=?)")
        args.append(q["topic"])
    if q.get("type"):
        where.append("src.content_type=?")
        args.append(q["type"])
    if q.get("shelf"):
        where.append("COALESCE(k.shelf_id,'other')=?")
        args.append(q["shelf"])
    if q.get("done") in ("0", "1"):
        where.append("ns.done_at IS " + ("NOT NULL" if q["done"] == "1" else "NULL"))
    if q.get("unsorted") == "1":
        where.append("COALESCE(k.placement_by,'') != 'user'")
    viewed = q.get("viewed") == "1"
    if viewed:
        where.append("k.last_viewed_at IS NOT NULL")
    base = " AND ".join(where)
    join = (" LEFT JOIN sources src ON src.id=k.source_id"
            " LEFT JOIN note_state ns ON ns.owner=COALESCE(k.source_id, k.id)")
    total = s.conn.execute(f"SELECT count(*) FROM knowledge_items k{join} WHERE {base}",
                           args).fetchone()[0]
    cur = None if viewed else q.get("before")
    if cur:
        ts, _, last = cur.partition("|")
        base += " AND (k.created_at < ? OR (k.created_at = ? AND k.id < ?))"
        args += [ts, ts, last]
    rows = s.conn.execute(
        "SELECT k.id, k.title, k.kind, k.body, k.provenance, k.confidence, k.flagged, k.created_at,"
        " k.shelf_id, k.placement_by, k.placement_why, k.last_viewed_at,"
        " CASE WHEN json_valid(k.data_json) THEN json_extract(k.data_json, '$.context') END"
        " AS takeaway,"
        " ns.done_at, ns.snooze_until, ns.hidden, ns.remind_at,"
        " src.url, src.platform, src.content_type FROM knowledge_items k"
        f"{join} WHERE {base}"
        " ORDER BY " + ("k.last_viewed_at DESC" if viewed else "k.created_at DESC") +
        ", k.id DESC LIMIT ?", (*args, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    ids = [r["id"] for r in rows]
    tops: dict[str, list[str]] = {i: [] for i in ids}
    if ids:
        for r in s.conn.execute(
                "SELECT i.item_id, t.name FROM item_topics i JOIN topics t ON t.id=i.topic_id"
                f" WHERE i.item_id IN ({','.join('?' * len(ids))}) ORDER BY t.name", ids):
            tops[r["item_id"]].append(r["name"])
    items = []
    for r in rows:
        url = safe_url(r["url"])
        m = re.search(r"\*\*Why saved:\*\*\s*(.+)", r["body"] or "")
        items.append({
            "id": r["id"], "title": r["title"], "kind": r["kind"], "lead": _lead(r["body"]),
            "intent": m[1] if m else None, "takeaway": r["takeaway"] or None,
            "created_at": r["created_at"],
            "provenance": r["provenance"], "confidence": r["confidence"],
            "flagged": bool(r["flagged"]), "url": url,
            "shelf": r["shelf_id"] or "other",
            "placement": _placement(r["placement_by"], r["placement_why"]),
            "state": {"done_at": r["done_at"], "snooze_until": r["snooze_until"],
                      "hidden": bool(r["hidden"]), "remind_at": r["remind_at"]},
            "last_viewed_at": r["last_viewed_at"],
            "host": urlparse(url).netloc.removeprefix("www.") if url else None,
            "platform": r["platform"], "type": r["content_type"], "topics": tops[r["id"]]})
    out = {"items": items, "total": total,
           "next": f"{items[-1]['created_at']}|{items[-1]['id']}" if more and not viewed else None}
    if not cur:
        out["types"] = {r[0]: r[1] for r in s.conn.execute(
            "SELECT src.content_type, count(*) FROM knowledge_items k JOIN sources src"
            f" ON src.id=k.source_id WHERE {_NOTE} AND k.deleted_at IS NULL"
            " AND src.content_type IS NOT NULL GROUP BY 1 ORDER BY 2 DESC")}
        out["active"] = [_inbox_row(r) for st in ("processing", "pending", "new")
                         for r in reversed(s.inbox.list(st, 100))]
        out["attention"] = [_inbox_row(r) for st in ("needs_clarification", "failed")
                            for r in s.inbox.list(st, 200)]
    return out


def _shelf_view(s, shelf: dict) -> dict:
    n = s.conn.execute(
        "SELECT count(*) FROM knowledge_items k WHERE " + _NOTE +
        " AND k.deleted_at IS NULL AND COALESCE(k.shelf_id,'other')=?", (shelf["id"],)).fetchone()[0]
    todo = s.conn.execute(
        "SELECT count(*) FROM knowledge_items k LEFT JOIN note_state ns"
        " ON ns.owner=COALESCE(k.source_id, k.id) WHERE " + _NOTE +
        " AND k.deleted_at IS NULL AND COALESCE(k.shelf_id,'other')=? AND ns.done_at IS NULL",
        (shelf["id"],)).fetchone()[0]
    return {**shelf, "count": n, "todo_count": todo if shelf["todo"] else 0}


def shelves(s) -> dict:
    """All shelves with how many notes sit on each."""
    return {"shelves": [_shelf_view(s, x) for x in shelf_store.list_shelves(s.conn)]}


def desk(s) -> dict:
    """Contextual groups and complete light metadata for their live members."""
    return desk_store.read(s.conn)


def desk_update(s, body) -> dict:
    """Save one revision-checked organization snapshot."""
    return desk_store.replace(s.conn, body)


def desk_organize(s) -> dict:
    """Group the notes that are in no group yet (Pith adds, never rearranges). Model calls happen here."""
    return group.organize(s)


def desk_undo_auto(s, body) -> dict:
    """Undo Pith's last organize, if the desk has not changed since."""
    rev = body.get("revision") if isinstance(body, dict) else None
    if type(rev) is not int:
        raise ValueError("expected {revision}")
    return desk_store.undo_auto(s.conn, rev, group.loose_count(s.conn))


def shelf_create(s, body) -> dict:
    """A custom shelf: a name and a one-line description (which the placement model reads)."""
    if not isinstance(body, dict) or set(body) - {"name", "blurb"}:
        raise ValueError("expected {name, blurb}")
    name = _str(body, "name", cap=MAX_TITLE)
    blurb = _str(body, "blurb", required=False, cap=200) or ""
    return _shelf_view(s, shelf_store.create_shelf(s.conn, name, blurb))


def shelf_update(s, shelf_id: str, body) -> dict:
    """Rename a custom shelf and/or change its description."""
    if not isinstance(body, dict) or not body or set(body) - {"name", "blurb"}:
        raise ValueError("expected {name} and/or {blurb}")
    fields = {k: _str(body, k, cap=200 if k == "blurb" else MAX_TITLE, required=k == "name")
              for k in body}
    return _shelf_view(s, shelf_store.update_shelf(s.conn, shelf_id, **fields))


def shelf_delete(s, shelf_id: str) -> dict:
    """Delete a custom shelf; its notes move to Other."""
    shelf_store.delete_shelf(s.conn, shelf_id)
    return {"ok": True}


def topics(s) -> list[dict]:
    """Topics with live item counts."""
    return [
        dict(r)
        for r in s.conn.execute(
            "SELECT t.name, count(*) n FROM topics t JOIN item_topics i ON i.topic_id=t.id"
            " JOIN knowledge_items k ON k.id=i.item_id AND k.deleted_at IS NULL"
            " GROUP BY t.id ORDER BY n DESC, t.name"
        )
    ]


def duplicates(s, limit: int = 200) -> list[dict]:
    """Near-duplicate notes: item-level duplicate relations folded onto the notes that hold
    them, one row per pair of different notes (best score, how many passages matched)."""
    rows = s.conn.execute(
        "SELECT r.score, a.source_id sa, b.source_id sb FROM relations r"
        " JOIN knowledge_items a ON a.id=r.item_a AND a.deleted_at IS NULL"
        " JOIN knowledge_items b ON b.id=r.item_b AND b.deleted_at IS NULL"
        " WHERE r.type='duplicate'").fetchall()
    notes = _note_ids(s, [x for r in rows for x in (r["sa"], r["sb"])])
    pairs: dict[tuple[str, str], dict] = {}
    for r in rows:
        a, b = notes.get(r["sa"]), notes.get(r["sb"])
        if not a or not b or a == b:
            continue
        p = pairs.setdefault(tuple(sorted((a, b))), {"score": r["score"], "matches": 0})
        p["score"] = max(p["score"], r["score"])
        p["matches"] += 1
    best = sorted(pairs.items(), key=lambda kv: (-kv[1]["score"], kv[0]))[:limit]
    ids = sorted({i for key, _ in best for i in key})
    titles = {r["id"]: r["title"] for r in s.conn.execute(
        f"SELECT id, title FROM knowledge_items WHERE id IN ({','.join('?' * len(ids))})", ids)} \
        if ids else {}
    return [{**p, "a": {"id": a, "title": titles.get(a) or "Untitled"},
             "b": {"id": b, "title": titles.get(b) or "Untitled"}} for (a, b), p in best]


def digest(s, days: int = 7) -> dict:
    """Dry run of the real digest module: writes no file, so viewing cannot use up the interval."""
    d = digest_mod.data(s, since_days=days)
    return {
        **d,
        "days": days,
        "total": d["new"]["total"],
        "items": d["new"]["items"],
        "markdown": digest_mod.render(d),
    }


# ---- blobs
def blob(s, sha: str) -> tuple[Path, str, bool]:
    """Return (path, content-type, inline). Only blobs the DB knows; SHA is 64 lowercase hex."""
    path = s.blobs.path(sha)  # ValueError for anything but 64 hex chars
    row = s.conn.execute(
        "SELECT original_filename FROM inbox_items WHERE blob_sha256=? LIMIT 1", (sha,)
    ).fetchone()
    still = stills.owns(s.conn, sha)
    if (
        row is None
        and not still
        and not s.conn.execute(
            "SELECT 1 FROM sources WHERE blob_sha256=? LIMIT 1", (sha,)
        ).fetchone()
    ):
        raise KeyError(sha)
    if not path.is_file():
        raise KeyError(sha)
    if still and row is None and path.read_bytes()[:2] == b"\xff\xd8":  # a kept picture, always a JPEG
        return path, "image/jpeg", True
    ext = Path((row["original_filename"] if row else "") or "").suffix.lower()
    ctype = _INLINE.get(ext)
    if ctype:
        head = path.read_bytes()[:12]
        sniff = {
            ".png": head.startswith(b"\x89PNG"),
            ".jpg": head.startswith(b"\xff\xd8"),
            ".jpeg": head.startswith(b"\xff\xd8"),
            ".gif": head.startswith(b"GIF8"),
            ".webp": head[:4] == b"RIFF" and head[8:12] == b"WEBP",
        }[ext]
        if not sniff:  # extension lies about the content: never serve inline
            ctype = None
    return path, ctype or "application/octet-stream", ctype is not None
