"""A crash after any stage boundary, then a re-run, leaves one note, one set of entries, vectors and
relations; enrichment and model calls respect the lease and transaction rules."""
import pytest

from pith import jobs
from pith.domain.models import Candidate
from pith.pipeline import dedupe, entities, runner
from pith.retrieval import index, vectors
from pith.store import knowledge

NOTE = ("Retrieval augmented generation combines search with generation.\n\n"
        "Chunking strategy matters a lot for retrieval quality in production systems.")
TWIN = NOTE.replace("production", "prod")
STAGES = [(runner, "place_items"), (runner, "sync_entries"), (entities, "apply"),
          (index, "embed_pending"), (dedupe, "find_near_duplicates"),
          (runner.group, "maybe_organize")]


class Crash(BaseException):
    """Stands in for a process dying; not an Exception, so no stage swallows it."""


def _counts(svc):
    def q(sql):
        return svc.conn.execute(sql).fetchone()[0]
    return {
        "sources": q("SELECT count(*) FROM sources"),
        "notes": q("SELECT count(*) FROM knowledge_items WHERE deleted_at IS NULL"),
        "entries": q("SELECT count(*) FROM entries"),
        "vectors": q("SELECT count(*) FROM embeddings WHERE owner_type='item' AND owner_id IN"
                     " (SELECT id FROM knowledge_items WHERE deleted_at IS NULL)"),
        "relations": q("SELECT count(*) FROM relations"),
        "topics": q("SELECT count(*) FROM item_topics"),
    }


def _die(*_a, **_k):
    raise Crash()


@pytest.mark.parametrize("module,name", STAGES)
def test_crash_at_each_stage_then_rerun_leaves_one_of_everything(svc, use_embedder, monkeypatch,
                                                                 module, name):
    use_embedder(svc)
    runner.process(svc, svc.inbox.submit(adapter="t", text=NOTE).id)
    iid = svc.inbox.submit(adapter="t", text=TWIN).id
    with monkeypatch.context() as m:
        m.setattr(module, name, _die)
        with pytest.raises(Crash):
            runner.process(svc, iid)
    runner.process(svc, iid)
    once = _counts(svc)
    runner.process(svc, iid)
    assert _counts(svc) == once
    assert once["sources"] == 2 and once["notes"] >= 2
    assert once["vectors"] == once["notes"]
    assert svc.conn.execute("SELECT count(*) FROM inbox_items WHERE source_id IS NOT NULL"
                            ).fetchone()[0] == 2


def _one_item(svc, tag="x"):
    sid = knowledge.save_source(svc.conn, url=None, title="t", author=None, platform=None,
                                content_type="note", blob_sha256=None, text_sha256=tag,
                                extractor="note")
    return sid, knowledge.save_items(svc.conn, sid, [Candidate("insight", "A", "alpha beta")],
                                     "test", [])


def test_enrichment_writes_refuse_when_the_lease_is_lost(svc, use_embedder):
    use_embedder(svc)
    _, ids = _one_item(svc)
    tok = jobs.current.set(("job-gone", "worker-x", 1))
    try:
        with pytest.raises(jobs.LeaseLost):
            entities.apply(svc.conn, ids, [Candidate("insight", "A", "b", topics=["t"])])
        with pytest.raises(jobs.LeaseLost):
            vectors.put(svc.conn, "item", ids, "m", [[1.0, 0.0]])
        with pytest.raises(jobs.LeaseLost):
            dedupe.find_near_duplicates(svc.conn, ids, svc)
        assert not svc.conn.execute("SELECT 1 FROM embeddings").fetchone()
        assert not svc.conn.execute("SELECT 1 FROM item_topics").fetchone()
    finally:
        jobs.current.reset(tok)


def test_embed_pending_stops_at_the_limit_and_continues(svc, use_embedder):
    use_embedder(svc)
    sid, _ = _one_item(svc, "y")
    knowledge.save_items(svc.conn, sid, [Candidate("insight", f"T{i}", f"body {i}")
                                         for i in range(4)], "test", [])
    total = svc.conn.execute("SELECT count(*) FROM knowledge_items WHERE deleted_at IS NULL"
                             ).fetchone()[0]
    done = [index.embed_pending(svc, limit=2) for _ in range(total + 1)]
    assert done[0] == 2 and sum(done) >= total and done[-1] == 0


def test_no_transaction_is_open_while_a_model_runs(svc, use_embedder):
    seen = []

    class Spy:  # pylint: disable=too-few-public-methods
        locality, capabilities = "local", None
        name, model_id = "spy", "spy-1"

        def embed(self, texts):
            seen.append(svc.conn.in_transaction)
            return type("R", (), {"model_id": "spy-1", "vectors": [[1.0, 0.0] for _ in texts]})()

    use_embedder(svc, Spy())
    runner.process(svc, svc.inbox.submit(adapter="t", text=NOTE).id)
    assert seen and not any(seen)


def test_refresh_of_a_shared_source_keeps_the_first_url(svc):
    sid, _ = _one_item(svc, "z")
    svc.conn.execute("UPDATE sources SET url='https://a.example/x' WHERE id=?", (sid,))
    first = svc.inbox.submit(adapter="t", text="one").id
    second = svc.inbox.submit(adapter="t", text="two").id
    for iid in (first, second):
        svc.conn.execute("INSERT INTO provenance_log(source_id, inbox_id, url, added_at)"
                         " VALUES (?,?,?,?)", (sid, iid, None, "2026-01-01T00:00:00Z"))
    svc.conn.execute("UPDATE inbox_items SET source_id=? WHERE id=?", (sid, second))
    ex = type("E", (), {"title": "t", "author": None, "extractor": "web",
                        "url": "https://b.example/y", "text": "q", "original_sha": None,
                        "metadata": {}, "stills": []})()
    runner._save(svc, svc.inbox.get(second), ex, "web", ([], [], "test"))  # pylint: disable=protected-access
    assert svc.conn.execute("SELECT url FROM sources WHERE id=?", (sid,)).fetchone()[0] \
        == "https://a.example/x"
