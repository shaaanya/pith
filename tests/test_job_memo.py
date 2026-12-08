"""A retry of the same job reuses paid model replies; a new job (reprocess) pays again."""
# pylint: disable=missing-function-docstring,missing-class-docstring,too-few-public-methods,unused-argument
import json
import sqlite3

import pytest

from pith import memo
from pith.pipeline import runner
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, Described, EmbedResult, GenResult, Usage
from pith.providers.registry import Registry
from pith.worker import Worker

TEXT = ("Rust ownership prevents data races at compile time. Borrowing lets code read without "
        "owning.\n\nLifetimes describe how long references stay valid in a program.")


class Counting:
    locality, type, name = "local", "fake", "cnt"
    capabilities = Capabilities(text=True, context_window=8192)

    def __init__(self):
        self.calls = 0
        self.open_tx = []
        self.conn = None

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        self.calls += json_schema is not None
        self.open_tx.append(self.conn.in_transaction)
        if "units" in (json_schema or {}).get("properties", {}):
            body = json.dumps({"title": "Ownership notes", "units": [
                {"type": "fact", "text": "Ownership prevents data races at compile time."}]})
        else:
            body = json.dumps({"summary": "Ownership notes", "insights": [
                {"title": "Ownership", "text": "Ownership prevents data races."}]})
        return GenResult(body, "m", "cnt", Usage(3, 4))


@pytest.fixture(name="fake")
def fake_fixture(svc):
    f = Counting()
    f.conn = svc.conn
    h = HeuristicBackend()
    h.type = "heuristic"
    svc.registry = Registry({"cnt": f, "heuristic": h}, {}, {"distill": ["cnt"]}, False)
    return f


def _worker(svc):
    return Worker(svc.conn, svc.inbox, svc.queue, lambda i: runner.process(svc, i))


def _rows(svc):
    return svc.conn.execute("SELECT count(*) FROM job_memo").fetchone()[0]


def _crash_then_retry(svc, monkeypatch, name):
    iid = svc.inbox.submit(adapter="t", text=TEXT).id
    with monkeypatch.context() as m:
        def boom(*_a, **_k):
            raise RuntimeError("crash")
        m.setattr(runner, name, boom)
        _worker(svc).run_once()
    status = svc.conn.execute("SELECT status FROM inbox_items WHERE id=?", (iid,)).fetchone()[0]
    assert status == "pending"
    svc.conn.execute("UPDATE jobs SET run_after=NULL")
    return iid


def test_retry_after_crash_before_save_calls_the_model_once(svc, fake, monkeypatch):
    _crash_then_retry(svc, monkeypatch, "_save")
    first = fake.calls
    assert first >= 1
    assert _rows(svc) == first
    _worker(svc).run_once()
    assert fake.calls == first
    assert svc.conn.execute("SELECT count(*) FROM knowledge_items").fetchone()[0] >= 1
    assert svc.conn.execute("SELECT status FROM inbox_items").fetchone()[0] == "processed"


def test_retry_after_crash_after_save_calls_the_model_once(svc, fake, monkeypatch):
    _crash_then_retry(svc, monkeypatch, "place_items")
    first = fake.calls
    _worker(svc).run_once()
    assert first >= 1
    assert fake.calls == first


def test_memo_rows_are_gone_when_the_job_completes(svc, fake, monkeypatch):
    _crash_then_retry(svc, monkeypatch, "_save")
    assert _rows(svc) >= 1
    _worker(svc).run_once()
    assert _rows(svc) == 0


def test_reprocess_is_a_new_job_and_calls_the_model_again(svc, fake):
    iid = svc.inbox.submit(adapter="t", text=TEXT).id
    _worker(svc).run_once()
    first = fake.calls
    assert first >= 1
    svc.inbox.retry(iid)
    _worker(svc).run_once()
    assert fake.calls == 2 * first


def test_changed_input_or_model_misses_the_memo(svc, fake):
    iid = svc.inbox.submit(adapter="t", text=TEXT).id
    job = svc.queue.claim("w", ("process",))
    assert job.inbox_id == iid
    from pith.jobs import current  # pylint: disable=import-outside-toplevel
    tok = current.set((job.id, "w", job.attempts))
    try:
        with memo.scope(svc.conn):
            msgs = [{"role": "user", "content": "a"}]
            schema = {"type": "object"}
            memo.generate(fake, msgs, json_schema=schema)
            memo.generate(fake, msgs, json_schema=schema)
            assert fake.calls == 1
            memo.generate(fake, [{"role": "user", "content": "b"}], json_schema=schema)
            assert fake.calls == 2
            fake.name = "other"
            memo.generate(fake, msgs, json_schema=schema)
            assert fake.calls == 3
    finally:
        current.reset(tok)
        fake.name = "cnt"


def test_no_transaction_is_open_while_the_model_runs(svc, fake):
    svc.inbox.submit(adapter="t", text=TEXT)
    _worker(svc).run_once()
    assert fake.open_tx and not any(fake.open_tx)


def test_embeddings_roundtrip_with_usage(svc):
    class Emb:
        name, model = "e", "e-1"
        calls = 0

        def embed(self, texts):
            Emb.calls += 1
            return EmbedResult("e-1", [[1.0, 0.5] for _ in texts], Usage(2, None))

    from pith.jobs import current  # pylint: disable=import-outside-toplevel
    tok = current.set(("job-1", "w", 1))
    try:
        with memo.scope(svc.conn):
            a, b = memo.embed(Emb(), ["x"]), memo.embed(Emb(), ["x"])
    finally:
        current.reset(tok)
    assert Emb.calls == 1 and a.vectors == b.vectors and a.model_id == b.model_id
    assert a.usage == Usage(2, None) and b.usage is None


class Batches:
    name, model = "e", "e-1"

    def __init__(self):
        self.sent = []

    def embed(self, texts):
        self.sent.append(list(texts))
        return EmbedResult("e-1", [[float(len(t)), 1.0] for t in texts], Usage(len(texts), None))


def _in_job(svc, fn):
    from pith.jobs import current  # pylint: disable=import-outside-toplevel
    tok = current.set(("job-1", "w", 1))
    try:
        with memo.scope(svc.conn):
            return fn()
    finally:
        current.reset(tok)


def test_a_retry_that_batches_texts_differently_reuses_each_vector(svc):
    emb = Batches()
    first = _in_job(svc, lambda: memo.embed(emb, ["seg", "item one"]))
    again = _in_job(svc, lambda: memo.embed(emb, ["item one", "new item", "new item"]))
    assert emb.sent == [["seg", "item one"], ["new item"]]
    assert again.vectors == [first.vectors[1], [8.0, 1.0], [8.0, 1.0]]
    assert again.usage == Usage(1, None)


def test_the_model_probe_is_paid_once_per_job(svc):
    from pith.retrieval import index  # pylint: disable=import-outside-toplevel
    first, restarted = Batches(), Batches()
    assert _in_job(svc, lambda: index._model_id(first)) == "e-1"  # pylint: disable=protected-access
    assert _in_job(svc, lambda: index._model_id(restarted)) == "e-1"  # pylint: disable=protected-access
    assert first.sent == [["."]] and not restarted.sent


class Vision:
    name, model = "v", "v-1"

    def __init__(self):
        self.calls = 0

    def describe(self, images, prompt, *, max_tokens=None):
        self.calls += 1
        return Described("a cat", Usage(258, 4))


def test_a_description_replays_with_its_usage(svc, tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    vision = Vision()
    first, again = (_in_job(svc, lambda: memo.describe(vision, [img], "p")) for _ in range(2))
    assert vision.calls == 1 and first == again == "a cat"
    assert again.usage == first.usage == Usage(258, 4)


def test_a_description_stored_as_plain_text_still_replays(svc, tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    vision = Vision()
    import hashlib  # pylint: disable=import-outside-toplevel
    key = memo.key_of("describe", vision, [hashlib.sha256(b"x").hexdigest()], "p", None)
    svc.conn.execute("INSERT INTO job_memo VALUES ('job-1', ?, ?, '2999-01-01T00:00:00Z')",
                     (key, json.dumps("old")))
    got = _in_job(svc, lambda: memo.describe(vision, [img], "p"))
    assert vision.calls == 0 and got == "old" and got.usage is None


def test_outside_a_job_nothing_is_stored(svc, fake):
    schema = {"type": "object"}
    memo.generate(fake, [{"role": "user", "content": "a"}], json_schema=schema)
    memo.generate(fake, [{"role": "user", "content": "a"}], json_schema=schema)
    assert fake.calls == 2 and _rows(svc) == 0


def test_prune_drops_only_old_rows_and_old_homes_migrate(svc, tmp_path):
    svc.conn.execute("INSERT INTO job_memo VALUES ('j','k1','1','2000-01-01T00:00:00Z')")
    svc.conn.execute("INSERT INTO job_memo VALUES ('j','k2','1','2999-01-01T00:00:00Z')")
    memo.prune(svc.conn)
    assert [r[0] for r in svc.conn.execute("SELECT key FROM job_memo")] == ["k2"]
    old = sqlite3.connect(tmp_path / "old.db", isolation_level=None)
    old.row_factory = sqlite3.Row
    from pith.store import db  # pylint: disable=import-outside-toplevel
    for v, sql in db._migrations()[:12]:  # pylint: disable=protected-access
        for stmt in db._split(sql):  # pylint: disable=protected-access
            old.execute(stmt)
        old.execute(f"PRAGMA user_version={v}")
    assert db.migrate(old) == 14
    assert old.execute("SELECT count(*) FROM job_memo").fetchone()[0] == 0
