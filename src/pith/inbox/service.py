"""Inbox: submit, de-duplicate, requeue and annotate inbox items."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from pith.config import Config
from pith.connectors.ports import Event
from pith.connectors.router import Route, Router
from pith.domain.models import Status, SubmitResult
from pith.domain.urls import canonicalize_url, detect_platform
from pith.ids import new_id, utcnow
from pith.inbox import links
from pith.jobs import JobQueue
from pith.store import deliveries
from pith.store.blobs import BlobStore
from pith.store.db import transaction

_BARE_URL = re.compile(r"https?://\S+")
_DEAD = (Status.FAILED, Status.NEEDS_CLARIFICATION)


class Inbox:
    """Everything submitted to pith, with its status, context and job."""
    def __init__(self, conn: sqlite3.Connection, blobs: BlobStore, cfg: Config,
                 router: Router | None = None):
        self.conn, self.blobs, self.cfg = conn, blobs, cfg
        self.router = router or Router.from_config(cfg)

    def _tx(self):
        return transaction(self.conn)

    def submit(  # pylint: disable=too-many-arguments,too-many-locals  # keyword-only adapter API
        self,
        *,
        adapter: str,
        text: str | None = None,
        file: Path | bytes | None = None,
        filename: str | None = None,
        mime: str | None = None,
        user_context: str | None = None,
        platform: str | None = None,
        external_id: str | None = None,
        as_note: bool = False,
        _child: bool = False,
    ) -> SubmitResult:
        """external_id: adapter-scoped stable id (e.g. Telegram chat:message).

        A repeat with the same (adapter, external_id) is a pure no-op duplicate: no new row, no
        context appended, no requeue.

        as_note: keep a bare-URL text as a note (verbatim, never fetched or URL-deduped).
        _child: set by Inbox itself for items made from a split or an email's attachments: they are
        never split or unpacked again, so one submission expands exactly one level (a hostile mail
        cannot chain zip -> eml -> zip -> 200 links)."""
        if (text is None) == (file is None):
            raise ValueError("exactly one of text or file is required")
        if not as_note and not _child and (route := self._route(adapter, text, file, platform, user_context)):
            return self._submit_routed(route, adapter=adapter, text=text, file=file, mime=mime,
                                       filename=filename, user_context=user_context,
                                       platform=platform, external_id=external_id)
        if not as_note and not _child and (kids := links.split(text, file, filename)):
            return self._submit_split(kids, adapter, filename, user_context, platform, external_id)
        kind, sha, url = self._classify(text, file, as_note)
        now = utcnow()
        with self._tx():
            dup = self._existing((adapter, external_id), (url, text), sha, user_context, now)
            if dup:
                return dup
            iid = new_id()
            self.conn.execute(
                "INSERT INTO inbox_items(id, adapter, platform, submitted_at, kind_hint,"
                " payload_text, blob_sha256, original_filename, mime, canonical_url,"
                " user_context, status, updated_at, external_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (iid, adapter, platform or detect_platform(url), now, kind, text, sha, filename,
                 mime, url, user_context or None, Status.PENDING, now, external_id),
            )
            self._insert_job(iid)
            self._record_external(adapter, external_id, iid)
        if file is not None and not as_note and not _child:
            self._attachments(file, filename, iid, adapter, platform, external_id)
        return SubmitResult(iid)

    def _route(self, adapter, text, file, platform, context) -> Route | None:
        """The connector that claims this submission, if any. Pure string work: no I/O."""
        if file is not None:
            kind, url = "file", None
        elif _BARE_URL.fullmatch(text.strip()):
            kind, url = "url", text.strip()
        else:
            kind, url = "text", None
        event = Event("submitted", adapter, kind, text, url, platform or detect_platform(url),
                      context=context)
        return self.router.route(event)

    # pylint: disable-next=too-many-arguments,too-many-locals  # mirrors submit()
    def _submit_routed(self, route: Route, *, adapter, text, file, mime, filename, user_context,
                       platform, external_id) -> SubmitResult:
        """Hand a submission to a connector: a `routed` row (the record), a delivery and its job.
        Nothing is fetched or saved as a note. canonical_url stays NULL so a routed link can never
        block, or be folded into, the same link saved normally."""
        payload = route.payload if file is None else None
        kind, sha, url = self._classify(payload, file)  # blob first, as in submit()
        key = url or sha or hashlib.sha256(payload.encode()).hexdigest()
        name, now = route.connector.name, utcnow()
        with self._tx():
            seen = self._seen_external(adapter, external_id)
            if seen:
                return SubmitResult(seen, seen, False)
            old = deliveries.find(self.conn, name, key)
            if old:
                refire = old["status"] == "failed"
                if refire:
                    self._refire(old, route.connector.attempts)
                self._record_external(adapter, external_id, old["inbox_id"])
                return SubmitResult(old["inbox_id"], old["inbox_id"], refire)
            iid = new_id()
            self.conn.execute(
                "INSERT INTO inbox_items(id, adapter, platform, submitted_at, kind_hint,"
                " payload_text, blob_sha256, original_filename, mime, canonical_url,"
                " user_context, status, updated_at, external_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (iid, adapter, platform or detect_platform(url), now, kind, payload, sha,
                 filename, mime, None, user_context or None, Status.ROUTED, now, external_id))
            did = deliveries.create(self.conn, inbox_id=iid, connector=name, event="submitted",
                                    dedupe_key=key)
            JobQueue(self.conn, self.cfg).enqueue_delivery(iid, did, route.connector.attempts)
            self._record_external(adapter, external_id, iid)
        return SubmitResult(iid)

    def _refire(self, delivery: sqlite3.Row, attempts: int) -> None:
        """Put a delivery back in the queue unless a job for it is already waiting or running."""
        deliveries.set_status(self.conn, delivery["id"], "pending", attempts=0)
        live = self.conn.execute("SELECT 1 FROM jobs WHERE delivery_id=? AND state IN"
                                 " ('pending','running')", (delivery["id"],)).fetchone()
        if not live:
            JobQueue(self.conn, self.cfg).enqueue_delivery(delivery["inbox_id"], delivery["id"],
                                                           attempts)

    def _attachments(self, file, filename, parent, adapter, platform, external_id) -> None:
        """A new .eml: each real attachment becomes its own item (read by its own extractor)."""
        subject, found = links.eml_attachments(file, filename)
        for i, (name, body) in enumerate(found):
            self.submit(adapter=adapter, file=body, filename=name, platform=platform,
                        user_context=f'attachment of "{subject or filename}"',
                        external_id=f"{external_id or parent}:att:{i}", _child=True)

    def _submit_split(self, kids, adapter, filename, user_context, platform, external_id) -> SubmitResult:
        """A list of links or a zip: one inbox item per child, each with its own stable external id."""
        context = user_context or (f"from {filename}" if filename else None)
        done = [self.submit(adapter=adapter, user_context=context, platform=platform,
                            external_id=f"{external_id}:{i}" if external_id else None, _child=True, **kid)
                for i, kid in enumerate(kids)]
        return SubmitResult(done[0].id, done[0].duplicate_of, any(r.requeued for r in done),
                            tuple(r.id for r in done))

    def _classify(self, text: str | None, file: Path | bytes | None, as_note: bool = False):
        """-> (kind, blob sha256 or None, canonical url or None); stores the blob first."""
        if file is not None:
            # blob first: content-addressed and idempotent, so an orphan after rollback is harmless
            put = self.blobs.put_bytes if isinstance(file, bytes) else self.blobs.put_file
            return "file", put(file), None
        if not as_note and _BARE_URL.fullmatch(text.strip()):
            return "url", None, canonicalize_url(text)
        return "text", None, None

    def find_by_external(self, adapter: str, external_id: str) -> str | None:
        """The inbox id an adapter already submitted under this external id, else None."""
        return self._seen_external(adapter, external_id)

    def _seen_external(self, adapter: str, external_id: str | None) -> str | None:
        """The inbox id already recorded for (adapter, external_id), if any."""
        if not external_id:
            return None
        seen = self.conn.execute(
            "SELECT inbox_id AS id FROM external_ids WHERE adapter=? AND external_id=?",
            (adapter, external_id)).fetchone()
        return seen["id"] if seen else None

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments  # one dedupe lookup; args are already grouped
    def _existing(self, ext: tuple, urls: tuple, sha, user_context, now) -> SubmitResult | None:
        """A repeat submission: no-op for a known external id, else folded into the original.

        ext is (adapter, external_id); urls is (canonical url or None, submitted text); the
        canonical form is only the lookup key, provenance records the URL as submitted."""
        url, text = urls
        adapter, external_id = ext
        seen = self._seen_external(adapter, external_id)
        if seen:
            return SubmitResult(seen, seen, False)
        old = self._find_original(url, sha)
        if not old:
            return None
        requeue = old["status"] in _DEAD
        self._append_context(old["id"], user_context, now)
        self.conn.execute(
            "INSERT INTO provenance_log(source_id, inbox_id, url, added_at) VALUES (?,?,?,?)",
            (old["source_id"], old["id"], text.strip() if url else None, now),
        )
        if requeue:
            self._requeue(old["id"], now)
        self._record_external(adapter, external_id, old["id"])
        return SubmitResult(old["id"], old["id"], requeue)

    def _find_original(self, url: str | None, sha: str | None):
        """The earliest non-duplicate row with this canonical url or blob, else None."""
        if url:
            q, key = "canonical_url=?", url
        elif sha:
            q, key = "blob_sha256=?", sha
        else:
            return None
        # Routed rows are connector records: never an original to fold into. A row whose notes were
        # all deleted is not one either: saving the same thing again must read it again.
        return self.conn.execute(
            f"SELECT * FROM inbox_items WHERE {q} AND duplicate_of IS NULL AND status != 'routed' "
            "AND (source_id IS NULL OR EXISTS (SELECT 1 FROM knowledge_items k WHERE"
            " k.source_id=inbox_items.source_id AND k.deleted_at IS NULL)) "
            "ORDER BY submitted_at LIMIT 1", (key,)
        ).fetchone()

    def _record_external(self, adapter, external_id, iid) -> None:
        if external_id:
            self.conn.execute(
                "INSERT OR IGNORE INTO external_ids(adapter, external_id, inbox_id)"
                " VALUES (?,?,?)", (adapter, external_id, iid))

    def _append_context(self, iid: str, ctx: str | None, now: str,
                        col: str = "user_context") -> None:
        assert col in ("user_context", "user_note")  # interpolated below
        cur = self.conn.execute(f"SELECT {col} FROM inbox_items WHERE id=?", (iid,)).fetchone()
        # block-wise match; ctx may itself hold blank lines
        have = "\n\n" + (cur[col] or "") + "\n\n"
        if ctx and "\n\n" + ctx + "\n\n" not in have:
            self.conn.execute(
                f"UPDATE inbox_items SET {col} = CASE WHEN {col} IS NULL"
                f" OR {col}='' THEN ? ELSE {col} || char(10,10) || ? END,"
                " updated_at=? WHERE id=?",
                (ctx, ctx, now, iid),
            )

    def _insert_job(self, iid: str) -> None:
        self.conn.execute("INSERT INTO jobs(id, inbox_id) VALUES (?,?)", (new_id(), iid))

    def _requeue(self, iid: str, now: str) -> None:
        self.conn.execute(
            "UPDATE inbox_items SET status=?, error=NULL, attempts=0, updated_at=? WHERE id=?",
            (Status.PENDING, now, iid),
        )
        live = self.conn.execute(
            "SELECT 1 FROM jobs WHERE inbox_id=? AND state IN ('pending','running')", (iid,)
        ).fetchone()
        if not live:
            self._insert_job(iid)

    def get(self, item_id: str) -> sqlite3.Row:
        """One inbox row; KeyError on an unknown id."""
        row = self.conn.execute("SELECT * FROM inbox_items WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise KeyError(item_id)
        return row

    def list(self, status: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
        """Newest-first inbox rows, optionally filtered by status."""
        where, args = ("WHERE status=?", [status]) if status else ("", [])
        return self.conn.execute(
            f"SELECT * FROM inbox_items {where} ORDER BY id DESC LIMIT ?", (*args, limit)
        ).fetchall()

    def add_context(self, item_id: str, text: str) -> None:
        """Append the user's reason/focus to an item (the original text is kept)."""
        with self._tx():
            self.get(item_id)
            self._append_context(item_id, text, utcnow())

    def add_note(self, item_id: str, text: str) -> None:
        """Add the user's own words after saving (what to keep, why). Unlike add_context this is
        always the user's reason, even on adapters whose user_context is machine-written."""
        with self._tx():
            self.get(item_id)
            self._append_context(item_id, text.strip(), utcnow(), "user_note")

    def retry(self, item_id: str) -> None:
        """Requeue an item (resets attempts and error)."""
        with self._tx():
            if self.get(item_id)["status"] == Status.ROUTED:  # re-fire the hand-off, not the pipeline
                for d in deliveries.for_item(self.conn, item_id)[-1:]:
                    self._refire(d, self._attempts_of(d["connector"]))
                return
            self._requeue(item_id, utcnow())

    def remove(self, item_id: str) -> None:
        """Forget a save that failed or needs the user, with its jobs, events and hand-offs.
        Only dead ends with no live note: anything else is a note to delete, not an inbox row."""
        with self._tx():
            row = self.get(item_id)
            if row["status"] not in _DEAD:
                raise ValueError("only items that failed or need you can be removed")
            busy = self.conn.execute(
                "SELECT 1 FROM jobs WHERE inbox_id=? AND state IN ('pending','running')", (item_id,)
            ).fetchone()
            if busy:
                raise ValueError("this item is being worked on; try again when it stops")
            if row["source_id"] and self.conn.execute(
                    "SELECT 1 FROM knowledge_items WHERE source_id=? AND deleted_at IS NULL",
                    (row["source_id"],)).fetchone():
                raise ValueError("this save has notes; delete the note instead")
            if self.conn.execute("SELECT 1 FROM inbox_items WHERE duplicate_of=?",
                                 (item_id,)).fetchone():
                raise ValueError("other saves point to this one")
            for table in ("jobs", "processing_events", "external_ids", "deliveries"):
                self.conn.execute(f"DELETE FROM {table} WHERE inbox_id=?", (item_id,))
            self.conn.execute("DELETE FROM inbox_items WHERE id=?", (item_id,))

    def note_and_requeue(self, item_id: str, text: str) -> bool:
        """Add the user's own words, then re-run the note. A routed item has no note to rebuild and
        its hand-off is not idempotent, so there the words are kept and nothing runs: False."""
        self.add_note(item_id, text)
        if self.get(item_id)["status"] == Status.ROUTED:
            return False
        self.retry(item_id)
        return True

    def set_reason(self, item_id: str, text: str) -> bool:
        """Add why the user saved this (`user_context`), then re-run the note so it reads the
        reason. Like note_and_requeue, a routed item keeps the words and runs nothing: False."""
        with self._tx():
            self.get(item_id)
            self._append_context(item_id, text.strip(), utcnow())
        if self.get(item_id)["status"] == Status.ROUTED:
            return False
        self.retry(item_id)
        return True

    def _attempts_of(self, connector: str) -> int:
        try:
            return self.router.get(connector).attempts
        except KeyError:
            raise ValueError(f"connector {connector!r} is no longer in the config") from None

    def set_status(self, item_id: str, status: str, error: str | None = None) -> None:
        """Set an item's status (and error text)."""
        self.conn.execute(
            "UPDATE inbox_items SET status=?, error=?, updated_at=? WHERE id=?",
            (str(status), error, utcnow(), item_id),
        )

    def add_event(  # pylint: disable=too-many-arguments,too-many-positional-arguments
            self, inbox_id: str, stage: str, level: str, message: str,
            data: dict | None = None, model: str | None = None) -> None:
        """Append a processing event; `data` is serialised onto the message."""
        detail = message if data is None else f"{message} {json.dumps(data, default=str)}"
        self.conn.execute(
            "INSERT INTO processing_events(inbox_id, at, stage, status, detail, model)"
            " VALUES (?,?,?,?,?,?)",
            (inbox_id, utcnow(), stage, level, detail, model),
        )

    def attach(self, item_id: str, blob: bytes, filename: str | None) -> str:
        """Give a stuck save (failed or needing you) the file itself, e.g. the video or a
        screenshot, and requeue it: the runner reads the latest attached file instead of the URL,
        which stays as provenance. Returns the blob's sha256."""
        if not blob:
            raise ValueError("the file is empty")
        with self._tx():
            if self.get(item_id)["status"] not in _DEAD:
                raise ValueError("only saves that failed or need you can take a file")
            sha = self.blobs.put_bytes(blob)
            self.add_event(item_id, "attached", "info",
                           json.dumps({"sha256": sha, "filename": filename}))
            self._requeue(item_id, utcnow())
        return sha

    def clarify(self, item_id: str, text: str) -> None:
        """Add the user's clarification and requeue the item."""
        with self._tx():
            if self.get(item_id)["status"] == Status.ROUTED:  # KeyError on unknown id
                raise ValueError("routed items cannot be clarified: Pith never read them")
            now = utcnow()
            self._append_context(item_id, text, now)
            # explicit record: the runner uses ONLY the latest clarification as content (never
            # submit-time context)
            self.add_event(item_id, "clarified", "info", text)
            self._requeue(item_id, now)
