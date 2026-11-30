"""Storage for connectors: migration 010, deliveries, and job lanes."""
import sqlite3

import pytest

from pith.config import load_config
from pith.inbox.service import Inbox
from pith.jobs import JobQueue
from pith.store import deliveries
from pith.store.blobs import BlobStore
from pith.store.db import _migrations, _split, connect, migrate

OLD_STATUSES = ("new", "pending", "processing", "processed", "failed", "needs_clarification")
NOW = "2026-01-01T00:00:00Z"


def _db_at_9(path):
    conn = connect(path)
    for version, sql in _migrations():
        if version <= 9:
            for stmt in _split(sql):
                conn.execute(stmt)
    conn.execute("PRAGMA user_version=9")
    return conn


def _row(conn, iid, status, **kw):
    cols = {"id": iid, "adapter": "cli", "submitted_at": NOW, "status": status, "updated_at": NOW, **kw}
    conn.execute(f"INSERT INTO inbox_items({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                 tuple(cols.values()))


def test_migration_010_keeps_existing_rows(tmp_path):
    conn = _db_at_9(tmp_path / "a.db")
    for i, st in enumerate(OLD_STATUSES):
        _row(conn, f"I{i}", st, canonical_url=f"https://x.test/{i}", external_id=f"e{i}", user_note="n")
    _row(conn, "DUP", "processed", duplicate_of="I0")
    conn.execute("INSERT INTO jobs(id, inbox_id, kind) VALUES ('J1','I1','process')")
    conn.execute("INSERT INTO processing_events(inbox_id, at, stage) VALUES ('I2', ?, 'claimed')", (NOW,))
    conn.execute("INSERT INTO external_ids(adapter, external_id, inbox_id) VALUES ('cli','e3','I3')")
    before = [dict(r) for r in conn.execute("SELECT * FROM inbox_items ORDER BY id")]
    assert migrate(conn) == 11
    after = [dict(r) for r in conn.execute("SELECT * FROM inbox_items ORDER BY id")]
    # columns added later, by migration 011: present and at their defaults, otherwise rows unchanged
    assert all(r.pop("model_state") is None and r.pop("model_note") is None
               and r.pop("model_tries") == 0 for r in after)
    assert after == before
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT inbox_id FROM jobs").fetchone()[0] == "I1"
    assert conn.execute("SELECT inbox_id FROM external_ids").fetchone()[0] == "I3"
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ux_inbox_canonical_url", "ux_inbox_external", "ix_inbox_status", "ix_inbox_blob"} <= names


def test_routed_status_allowed_and_bogus_rejected(tmp_path):
    conn = connect(tmp_path / "a.db")
    migrate(conn)
    _row(conn, "R1", "routed")
    with pytest.raises(sqlite3.IntegrityError):
        _row(conn, "R2", "bogus")


def test_canonical_url_stays_unique(tmp_path):
    conn = connect(tmp_path / "a.db")
    migrate(conn)
    _row(conn, "A", "pending", canonical_url="https://x.test/1")
    with pytest.raises(sqlite3.IntegrityError):
        _row(conn, "B", "pending", canonical_url="https://x.test/1")


@pytest.fixture(name="env")
def env_fixture(tmp_path):
    cfg = load_config(env={"PITH_HOME": str(tmp_path)})
    conn = connect(cfg.db_path)
    migrate(conn)
    inbox = Inbox(conn, BlobStore(cfg.blobs_dir), cfg)
    return conn, inbox, JobQueue(conn, cfg)


def test_deliveries_helpers_roundtrip_and_unique_key(env):
    conn, inbox, _ = env
    iid = inbox.submit(adapter="cli", text="a note").id
    did = deliveries.create(conn, inbox_id=iid, connector="job", event="submitted", dedupe_key="k1")
    row = deliveries.get(conn, did)
    assert (row["status"], row["connector"], row["attempts"]) == ("pending", "job", 0)
    assert deliveries.find(conn, "job", "k1")["id"] == did
    assert deliveries.find(conn, "other", "k1") is None
    assert [r["id"] for r in deliveries.for_item(conn, iid)] == [did]
    deliveries.set_status(conn, did, "failed", detail="boom", data={"a": 1}, attempts=2)
    row = deliveries.get(conn, did)
    assert (row["status"], row["detail"], row["attempts"]) == ("failed", "boom", 2)
    assert row["data"] == '{"a": 1}'
    with pytest.raises(sqlite3.IntegrityError):
        deliveries.create(conn, inbox_id=iid, connector="job", event="submitted", dedupe_key="k1")


def _two_jobs(env):
    conn, inbox, queue = env
    a = inbox.submit(adapter="cli", text="note a").id          # a process job
    b = inbox.submit(adapter="cli", text="note b").id
    did = deliveries.create(conn, inbox_id=b, connector="job", event="submitted", dedupe_key="k")
    conn.execute("DELETE FROM jobs WHERE inbox_id=?", (b,))
    queue.enqueue_delivery(b, did, max_attempts=1)
    return a, b, did


def test_claim_filters_by_kind(env):
    a, b, did = _two_jobs(env)
    _, _, queue = env
    job = queue.claim("w", ("connector",))
    assert (job.inbox_id, job.kind, job.delivery_id) == (b, "connector", did)
    assert queue.claim("w", ("connector",)) is None
    assert queue.claim("w", ("process",)).inbox_id == a


def test_claim_without_kinds_takes_the_oldest_of_any_kind(env):
    a, _, _ = _two_jobs(env)
    env[0].execute("UPDATE jobs SET id='z'||id WHERE kind='connector'")  # ids tie within a millisecond
    assert env[2].claim("w").inbox_id == a


def test_enqueue_ignores_connector_jobs(env):
    _, b, _ = _two_jobs(env)
    _, _, queue = env
    jid = queue.enqueue(b)  # a process job for the same inbox row is still allowed
    assert queue.conn.execute("SELECT kind FROM jobs WHERE id=?", (jid,)).fetchone()[0] == "process"


def test_fail_uses_the_jobs_own_max_attempts(env):
    _, _, did = _two_jobs(env)
    queue = env[2]
    job = queue.claim("w", ("connector",))
    assert queue.fail(job.id, "boom", "w") == "dead"  # max_attempts=1, though cfg allows 5


def test_expired_connector_lease_is_failed_not_retried_and_not_the_inbox_row(env):
    conn, inbox, queue = env
    _, b, did = _two_jobs(env)
    conn.execute("UPDATE inbox_items SET status='routed' WHERE id=?", (b,))
    queue.claim("w", ("connector",))
    conn.execute("UPDATE jobs SET lease_expires_at='2000-01-01T00:00:00Z'")
    queue.reclaim_expired()
    assert conn.execute("SELECT state FROM jobs WHERE kind='connector'").fetchone()[0] == "failed"
    assert deliveries.get(conn, did)["status"] == "failed"
    assert "lease expired" in deliveries.get(conn, did)["detail"]
    assert inbox.get(b)["status"] == "routed"
