"""detect -> extract -> chunk -> distill -> save source/segments/items. Idempotent per inbox_id."""
import contextlib
import hashlib
import importlib
import json
import sqlite3
import time
from urllib.parse import urlparse

from pith import memo
from pith.domain import dates
from pith.domain.display import clip, plain, submitted_url
from pith.domain.models import SegmentIn
from pith.ids import utcnow
from pith.jobs import LeaseLost, require_lease
from pith.pipeline.chunk import chunk_text, chunk_timed
from pith.pipeline.detect import detect
from pith.pipeline import dedupe, entities, evidence, group, note, place, provenance, shapes, triage
from pith.providers import egress
from pith.pipeline.distill import WaitingForAI, distill
from pith.pipeline.page_limits import unread_line, unread_pages
from pith.pipeline.schemas import profile_for
from pith.pipeline.extractors.base import (
    EXTRACTORS,
    Extracted,
    ExtractCtx,
    NeedsClarificationError,
    RateLimited,
)
from pith.retrieval import index
from pith.store import entries as entry_store, knowledge, shelves, stills
from pith.store.db import transaction
from pith.worker import Failed, NeedsClarification, Processed

importlib.import_module("pith.pipeline.extractors")  # registers the extractors

def _attached(conn, row):
    """The row as the extractors should read it: with the latest file the user attached to a stuck
    save in place of its URL (the URL stays on the note as provenance), else the row itself."""
    last = conn.execute("SELECT detail FROM processing_events WHERE inbox_id=? AND stage='attached'"
                        " ORDER BY id DESC LIMIT 1", (row["id"],)).fetchone()
    if not last:
        return row
    got = json.loads(last["detail"])
    return {**dict(row), "canonical_url": None, "payload_text": None, "kind_hint": "file",
            "mime": None, "blob_sha256": got["sha256"], "original_filename": got.get("filename")}


def _clarified(conn, row) -> bool:
    return bool(conn.execute("SELECT 1 FROM processing_events WHERE inbox_id=? AND stage='clarified'"
                             " AND TRIM(detail) != '' LIMIT 1", (row["id"],)).fetchone())


def _from_clarification(conn, row, err):
    """The user answered a needs_clarification.

    Their LATEST explicit clarification becomes the content, but only for problems pasted text
    can solve (err.pasteable). Anything else keeps its original reason.
    """
    last = conn.execute("SELECT detail FROM processing_events"
                        " WHERE inbox_id=? AND stage='clarified'"
                        " ORDER BY id DESC LIMIT 1", (row["id"],)).fetchone()
    text = (last["detail"] if last else "").strip()
    if not text:
        raise err
    if not err.pasteable:
        raise NeedsClarificationError(f"{err.reason} (pasted text cannot fix this)") from None
    _stage(conn, row["id"], "user_text", time.monotonic(),
           f"text supplied by the user; original url: {row['canonical_url'] or '-'}")
    return Extracted(clip(plain(text.splitlines()[0]), 80), None, None, "note", text,
                     original_sha=row["blob_sha256"], extractor="user_clarification")


# pylint: disable-next=too-many-arguments,too-many-positional-arguments  # log-row fields
def _stage(conn, iid, stage, t0, detail="", model=None, level="info"):
    conn.execute(
        "INSERT INTO processing_events(inbox_id, at, stage, status, detail, duration_ms, model)"
        " VALUES (?,?,?,?,?,?,?)",
        (iid, utcnow(), stage, level, detail,
         int((time.monotonic() - t0) * 1000), model))


def profile_of(ct, hints):
    """Distillation profile for a content type (code/pdf default to their own profiles)."""
    p = profile_for(ct, hints)
    return {"code": "programming", "pdf": "paper"}.get(ct, p) if p == "generic" else p


_SYSTEM_ADAPTERS = {"fs", "telegram_export"}  # their user_context is machine-written provenance


def intent_of(row):
    """The user's own reason for saving, or None (unknown). Adapter-written context such as
    "from file.txt" or "Telegram message ..." is provenance, never a reason; notes added later
    (`user_note`) always are."""
    ctx = (row["user_context"] or "").strip()
    ctx = ctx if row["adapter"] not in _SYSTEM_ADAPTERS else ""
    return "\n\n".join(x for x in (ctx, ((row["user_note"] if "user_note" in row.keys() else "") or "").strip()) if x) or None


def _limits(ex, ct):
    """What this extraction could not read, stated in the note instead of hidden."""
    out = []
    if ex.metadata.get("partial"):
        out.append(ex.metadata["partial"])
    elif ex.metadata.get("frames_error"):
        out.append("Video frames could not be analysed")
    elif ct == "video" and not ex.sections:
        out.append("Only speech and the caption were read; on-screen content was not analysed")
    if ct == "pdf" and (line := unread_line(unread_pages(ex.metadata, ex.sections))):
        out.append(line)
    if ex.metadata.get("ocr"):
        out.append(ex.metadata.get("ocr_note") or "Text was read by OCR and may contain mistakes")
    return out


@contextlib.contextmanager
def audited(s, inbox_id: str):
    """Audit remote model calls against this inbox item while the block runs."""
    def sink(backend, nbytes):
        """Audit row per remote call, attributed to THIS inbox item (incl. embed_pending).

        Fail-open: an audit write failure must not abort the call (one stderr warning).
        """
        try:
            s.conn.execute(
                "INSERT INTO processing_events"
                "(inbox_id, at, stage, status, detail, backend, egress)"
                " VALUES (?,?,?,?,?,?,1)",
                (inbox_id, utcnow(), "egress", "info", json.dumps({"bytes_sent": nbytes}), backend))
        except sqlite3.Error as e:
            egress.warn_once(f"egress audit write failed: {e}")
    tok = egress.sink.set(sink)
    try:
        yield
    finally:
        egress.sink.reset(tok)


def process(services, inbox_id: str):
    """Run one inbox item through the pipeline, auditing remote calls against it."""
    with audited(services, inbox_id), memo.scope(services.conn):
        return _process(services, inbox_id)


def sync_entries(s, inbox_id: str, item_ids) -> None:
    """Each `resource` unit of a note (a film, a song, a tool it names) becomes an entry of its own
    that can be ticked off. Never raises: a failure is logged."""
    t0 = time.monotonic()
    try:
        q = ",".join("?" * len(item_ids))
        notes = s.conn.execute(
            f"SELECT id, source_id, data_json FROM knowledge_items WHERE id IN ({q})"
            " AND kind='note' AND deleted_at IS NULL", list(item_ids)).fetchall()
        n = 0
        with transaction(s.conn):
            require_lease(s.conn)
            for r in notes:
                units = json.loads(r["data_json"] or "{}").get("units", [])
                texts = [u["text"] for u in units if u.get("type") == "resource" and u.get("text")]
                n += len(entry_store.sync(s.conn, r["source_id"] or r["id"], r["id"], texts))
        if n:
            _stage(s.conn, inbox_id, "entries", t0, f"{n} entries")
    except Exception as e:  # pylint: disable=broad-exception-caught  # entries are optional
        try:
            _stage(s.conn, inbox_id, "entries", t0, f"{type(e).__name__}: {e}", level="error")
        except Exception:  # pylint: disable=broad-exception-caught  # item already saved
            pass


def backfill(s) -> int:
    """Notes saved before placement existed (placement_by NULL) get a rule-based shelf and their
    entries. No model, nothing leaves the machine; idempotent. Returns how many notes were placed."""
    rows = s.conn.execute(
        "SELECT k.id, k.source_id, k.body, k.data_json, src.url FROM knowledge_items k"
        " LEFT JOIN sources src ON src.id=k.source_id"
        " WHERE k.kind='note' AND k.deleted_at IS NULL AND k.placement_by IS NULL").fetchall()
    for r in rows:
        ib = s.conn.execute("SELECT * FROM inbox_items WHERE source_id=? ORDER BY submitted_at LIMIT 1",
                            (r["source_id"],)).fetchone() if r["source_id"] else None
        host = urlparse(r["url"]).netloc if r["url"] else None
        shelf, by, why = place.rules(intent_of(ib) if ib else None, host, bool((r["body"] or "").strip()))
        units = json.loads(r["data_json"] or "{}").get("units", [])
        with transaction(s.conn):
            shelves.set_placement(s.conn, r["id"], shelf, by, why)
            entry_store.sync(s.conn, r["source_id"] or r["id"], r["id"],
                             [u["text"] for u in units if u.get("type") == "resource" and u.get("text")])
    return len(rows)


def place_items(s, inbox_id: str, item_ids) -> int:
    """Put the notes among `item_ids` on a shelf (model, then rules). Never raises: a failure is
    logged and the note keeps its rule/default placement. A shelf the user chose is left alone.
    Returns how many notes were placed."""
    t0 = time.monotonic()
    try:
        q = ",".join("?" * len(item_ids))
        rows = s.conn.execute(
            "SELECT k.id, k.kind, k.title, k.body, k.placement_by, k.extracted_by, src.url"
            " FROM knowledge_items k"
            f" LEFT JOIN sources src ON src.id=k.source_id WHERE k.id IN ({q})"
            " AND k.kind IN ('note','summary') AND k.deleted_at IS NULL", list(item_ids)).fetchall()
        if any(r["kind"] == "note" for r in rows):
            rows = [r for r in rows if r["kind"] == "note"]
        rows = [r for r in rows if r["placement_by"] != "user"]
        if not rows:
            return 0
        intent = intent_of(s.inbox.get(inbox_id))
        backend = next((b for b in s.registry.chain("distill")
                        if getattr(b, "type", "") != "heuristic"), None)
        shelf_list = shelves.list_shelves(s.conn)
        local = getattr(backend, "locality", "local") == "local"
        decided = []  # model calls happen here, outside any write transaction
        for r in rows:
            # a short note was kept verbatim so nothing left the machine: keep it that way
            b = None if r["extracted_by"] == "verbatim" and not local else backend
            host = urlparse(r["url"]).netloc if r["url"] else None
            decided.append((r["id"], *place.decide(b, r["title"], r["body"], intent, host,
                                                   shelf_list)))
        with transaction(s.conn):
            require_lease(s.conn)
            for item_id, shelf, by, why, model in decided:
                shelves.set_placement(s.conn, item_id, shelf, by, why, model)
        _stage(s.conn, inbox_id, "place", t0,
               f"{len(rows)} on {decided[-1][1]} by {decided[-1][2]}", model=decided[-1][4])
        return len(rows)
    except Exception as e:  # pylint: disable=broad-exception-caught  # placement is optional
        try:
            _stage(s.conn, inbox_id, "place", t0, f"{type(e).__name__}: {e}", level="error")
        except Exception:  # pylint: disable=broad-exception-caught  # item already saved
            pass
        return 0


def _text_sha(ex):
    return hashlib.sha256(ex.text.encode()).hexdigest()


def _share_twin(s, row, ex, ct, t0):
    """Same text already ingested (e.g. via another URL): share that source. True when shared."""
    inbox_id = row["id"]
    twin = s.conn.execute(  # a source whose notes were all deleted is not shared: read it again
        "SELECT id FROM sources WHERE text_sha256=? AND EXISTS (SELECT 1 FROM knowledge_items k"
        " WHERE k.source_id=sources.id AND k.deleted_at IS NULL) ORDER BY fetched_at LIMIT 1",
        (_text_sha(ex),)).fetchone()
    if not twin:
        return False
    orig = s.conn.execute("SELECT inbox_id FROM provenance_log WHERE source_id=? AND inbox_id<>?"
                          " ORDER BY id LIMIT 1", (twin["id"], inbox_id)).fetchone()
    with transaction(s.conn):
        require_lease(s.conn)
        s.conn.execute("INSERT INTO provenance_log(source_id, inbox_id, url, added_at)"
                       " VALUES (?,?,?,?)", (twin["id"], inbox_id, ex.url, utcnow()))
        s.conn.execute("UPDATE inbox_items SET source_id=?, content_type=? WHERE id=?",
                       (twin["id"], ct, inbox_id))
    first = orig["inbox_id"] if orig else "?"
    _stage(s.conn, inbox_id, "duplicate", t0,
           f"same text as source {twin['id']} (first submitted as inbox {first}); no new source")
    return True


def _state_limits(cands, limits):
    """A note made without `note.build` has no Limits line: put it on the summary item."""
    summary = next((c for c in cands if c.kind == "summary"), None)
    if summary is not None and limits:
        summary.body = f"{summary.body}\n\n**Limits:** " + " ".join(g.rstrip(".") + "." for g in limits)


def _pieces(ex):
    """Chunk the extracted content, keeping timestamp/page/post-level locators."""
    sections = [(t, loc) for loc, body in ex.sections or [] for t, _ in chunk_text(body)]
    if ex.timed:
        out = [*chunk_timed(ex.timed), *sections]
    elif sections:
        out = sections
    else:
        out = chunk_text(ex.text)
    desc = (ex.metadata.get("description") or "").strip()  # author's caption: often the densest part
    return [(desc, "description"), *out] if desc else out


_FALLBACKS = {"heuristic", "links"}  # `by` prefixes of notes made without a model


def _model_flag(registry, by, tries):
    """(state, note, tries) for inbox_items.model_state: was the notes model really used?

    A model is configured but the note came from a fallback (sentence picker, links only): 'pending'
    when the model cannot be reached (heal re-runs it once it is back), 'failed' when it was up but
    gave nothing usable (heal retries a few times). Otherwise (None, None, 0): nothing to flag,
    including when no model is configured at all, where the fallback is the answer."""
    if by.split(":")[0] not in _FALLBACKS:
        return None, None, 0
    health = registry.model_health(fresh=True)
    if health is None:
        return None, None, 0
    if not health.ok:
        return "pending", f"model unreachable: {health.detail}", tries
    return "failed", "the model was reachable but gave no usable note", tries + 1


def _shared_with_other(conn, sid, inbox_id) -> bool:
    """True when another inbox item (a twin saved under a different URL) also feeds this source."""
    return conn.execute("SELECT 1 FROM provenance_log WHERE source_id=? AND inbox_id<>?",
                        (sid, inbox_id)).fetchone() is not None


def _save(s, row, ex, ct, distilled, flag=(None, None, 0)):
    """One transaction: upsert the source (reprocess refreshes its url), segments and items.
    `flag` = _model_flag(): written in the same transaction as the note."""
    inbox_id, text_sha = row["id"], _text_sha(ex)
    dates_json = dates.dumps(ex.metadata.get("dates"))
    segs, cands, by = distilled
    with transaction(s.conn):
        require_lease(s.conn)
        sid = row["source_id"]
        now = s.conn.execute("SELECT source_id FROM inbox_items WHERE id=?", (inbox_id,)).fetchone()
        if now is None or now["source_id"] != sid:  # another worker saved since we started
            raise RuntimeError("lost the lease: the item was saved by another worker; "
                               "result discarded")
        if sid:
            s.conn.execute(
                "UPDATE sources SET title=?, author=?, content_type=?, text_sha256=?, extractor=?,"
                " fetched_at=?, url=COALESCE(?, url), dates_json=? WHERE id=?",
                (ex.title, ex.author, ct, text_sha, ex.extractor or ct, utcnow(),
                 None if _shared_with_other(s.conn, sid, inbox_id) else ex.url, dates_json, sid))
        else:
            sid = knowledge.save_source(
                s.conn, url=ex.url, title=ex.title, author=ex.author, platform=row["platform"],
                content_type=ct, blob_sha256=ex.original_sha or row["blob_sha256"],
                text_sha256=text_sha, extractor=ex.extractor or ct, dates_json=dates_json)
            s.conn.execute("INSERT INTO provenance_log(source_id, inbox_id, url, added_at)"
                           " VALUES (?,?,?,?)", (sid, inbox_id, ex.url, utcnow()))
        dropped = stills.replace(s.conn, s.blobs, sid, ex.stills)
        seg_ids = knowledge.save_segments(s.conn, sid, segs)
        item_ids = knowledge.save_items(s.conn, sid, cands, by, seg_ids)
        provenance.recheck_edited(s.conn, sid)
        s.conn.execute("UPDATE inbox_items SET source_id=?, content_type=?, model_state=?,"
                       " model_note=?, model_tries=? WHERE id=?", (sid, ct, *flag, inbox_id))
    stills.sweep(s.conn, s.blobs, dropped)
    return sid, item_ids


def enrich(s, inbox_id, item_ids, cands):
    """Best-effort enrichment: a failure is logged, never fails the item."""
    steps = (("entities", lambda: entities.apply(s.conn, item_ids, cands) or len(item_ids)),
             ("embed", lambda: index.embed_pending(s, limit=index.RUN_LIMIT)),
             ("dedupe", lambda: dedupe.find_near_duplicates(s.conn, item_ids, s)))
    for stage, fn in steps:
        t0 = time.monotonic()
        try:
            r = fn()
            _stage(s.conn, inbox_id, stage, t0, str(r if isinstance(r, int) else len(r)))
        except LeaseLost:  # another worker owns the item now: its run finishes the enrichment
            return
        except Exception as e:  # pylint: disable=broad-exception-caught  # enrichment is optional
            try:
                _stage(s.conn, inbox_id, stage, t0, f"{type(e).__name__}: {e}", level="error")
            except Exception:  # pylint: disable=broad-exception-caught  # item already saved
                pass


def _extract(s, row, ct):
    """Run the extractor; a clarification the user already answered becomes the content."""
    try:
        ex = EXTRACTORS[ct](ExtractCtx(row, s.blobs, s.registry, s.cfg))
    except NeedsClarificationError as e:
        ex = _from_clarification(s.conn, row, e)
        ct = ex.content_type  # the stored source is the user's note, not the unreadable original
    except RateLimited as e:  # the user already pasted the content: use it instead of waiting
        if not _clarified(s.conn, row):
            raise
        ex = _from_clarification(s.conn, row, NeedsClarificationError(str(e), pasteable=True))
        ct = ex.content_type
    if ct == "web" or ct in shapes.API_TYPES:
        ct = ex.content_type  # a page that held a video is a video; an API fallback is a web page
    return ex, ct


def _read(s, row, t0):
    """Detect and extract the row, or the file the user attached to it in place of its URL.
    Returns (extracted, content type, start of the extract stage)."""
    read = _attached(s.conn, row)
    ct = detect(read, s.blobs)
    _stage(s.conn, row["id"], "detect", t0, ct if read is row else f"{ct} (attached file)")
    if ct not in EXTRACTORS:
        raise NeedsClarificationError(f"no extractor available for content type '{ct}'")
    t0 = time.monotonic()
    ex, ct = _extract(s, read, ct)
    if read is not row:
        ex.url = ex.url or submitted_url(row)
    _stage(s.conn, row["id"], "extract", t0, f"{len(ex.text)} chars")
    return ex, ct, t0


def _process(services, inbox_id: str):
    s = services
    t0 = time.monotonic()
    try:
        row = s.inbox.get(inbox_id)
        ex, ct, t0 = _read(s, row, t0)
        if not row["source_id"] and _share_twin(s, row, ex, ct, t0):
            return Processed()
        t0 = time.monotonic()
        segs = [SegmentIn(i, t, loc) for i, (t, loc) in enumerate(_pieces(ex))]
        _stage(s.conn, inbox_id, "chunk", t0, f"{len(segs)} segments")
        t0 = time.monotonic()
        title = note.real_title(ex.title)
        shape = ex.metadata.get("shape") or shapes.TYPE_SHAPE.get(ct)
        structured = ex.metadata.get("structured")
        if (s.cfg.triage and not shape and not (structured or {}).get("complete")
                and triage.wanted(ct, segs)):
            t0 = time.monotonic()
            typed = triage.classify(s.registry, segs, title=title, kind=ct)
            if typed:
                shape = triage.shape_for(typed[0])
                _stage(s.conn, inbox_id, "triage", t0, f"{typed[0]} ({typed[1]})", model=typed[2])
            t0 = time.monotonic()
        limits = _limits(ex, ct)
        made = note.build(s.registry, segs, title=title, intent=intent_of(row),
                          limits=limits, kind=ct, shape=shape, structured=structured,
                          fallback=s.cfg.heuristic_fallback)
        cands, by = made or distill(s.registry, segs, profile=profile_of(ct, row["user_context"]),
                                    title=title, user_context=intent_of(row),
                                    fallback=s.cfg.heuristic_fallback)
        if not made:
            _state_limits(cands, limits)
        evidence.annotate(cands, segs, ct, ex.metadata.get("via", ""))
        _stage(s.conn, inbox_id, "distill", t0, f"{len(cands)} items", model=by)
        flag = _model_flag(s.registry, by, row["model_tries"])
        if flag[0]:
            _stage(s.conn, inbox_id, "model", t0, f"{flag[0]}: {flag[1]}", level="warning")
        t0 = time.monotonic()
        sid, item_ids = _save(s, row, ex, ct, (segs, cands, by), flag)
        _stage(s.conn, inbox_id, "save", t0, sid)
        place_items(s, inbox_id, item_ids)
        sync_entries(s, inbox_id, item_ids)
        enrich(s, inbox_id, item_ids, cands)
        group.maybe_organize(s)
        return Processed()
    except NeedsClarificationError as e:
        # say so up front, so the dashboard does not offer a paste box that cannot help
        why = e.reason if e.pasteable or "cannot fix this" in e.reason else \
            f"{e.reason} (adding text cannot fix this)"
        return NeedsClarification(why)
    except WaitingForAI as e:
        _stage(s.conn, inbox_id, "waiting_for_ai", t0, str(e), level="warning")
        return Failed(f"waiting for AI: {e}")
    except Exception as e:  # pylint: disable=broad-exception-caught  # original kept; worker retries
        msg = f"{type(e).__name__}: {e}"
        try:
            _stage(s.conn, inbox_id, "error", t0, msg, level="error")
        except Exception:  # pylint: disable=broad-exception-caught  # keep the original
            pass
        return Failed(msg)
