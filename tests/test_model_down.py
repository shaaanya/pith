"""A configured model that does not answer must not turn into a saved "processed" fallback note."""
from pith.jobs import _at
from pith.pipeline import runner
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, ProviderError
from pith.providers.registry import Registry
from pith.worker import Failed, Processed, Worker

TEXT = ("Weekly infra sync. We reviewed connection limits on the primary database. Dana noted that "
        "pgbouncer pools connections and cut idle sessions from 400 to 60 in the staging test. "
        "The team agreed to roll pgbouncer out to production on 12 March. ") * 2


class Down:
    locality, type, name = "local", "fake", "f"
    capabilities = Capabilities(text=True, context_window=8192)

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        raise ProviderError("local: <urlopen error [Errno 61] Connection refused>")


def heuristic():
    h = HeuristicBackend()
    h.type = "heuristic"
    return h


def submit(svc, attempts):
    iid = svc.inbox.submit(adapter="cli", text=TEXT, user_context="saved for the pgbouncer tool").id
    svc.conn.execute("UPDATE inbox_items SET attempts=? WHERE id=?", (attempts, iid))
    return iid


def test_model_down_waits_instead_of_saving_the_fallback(svc):
    svc.registry = Registry({"f": Down(), "heuristic": heuristic()}, {}, {"distill": ["f"]}, False)
    iid = submit(svc, attempts=1)
    out = runner.process(svc, iid)
    assert isinstance(out, Failed) and out.delay == 120
    assert svc.inbox.get(iid)["source_id"] is None  # nothing saved


def test_the_waits_grow_and_the_last_attempt_keeps_the_fallback(svc):
    svc.registry = Registry({"f": Down(), "heuristic": heuristic()}, {}, {"distill": ["f"]}, False)
    assert runner.process(svc, submit(svc, attempts=4)).delay == 2700
    out = runner.process(svc, submit(svc, attempts=5))
    assert isinstance(out, Processed)  # never stuck: the fallback note is kept


def test_worker_stores_the_wait_and_does_not_reclaim_early(svc):
    svc.registry = Registry({"f": Down(), "heuristic": heuristic()}, {}, {"distill": ["f"]}, False)
    iid = svc.inbox.submit(adapter="cli", text=TEXT, user_context="saved for the pgbouncer tool").id
    w = Worker(svc.conn, svc.inbox, svc.queue, lambda i: runner.process(svc, i))
    assert w.run_once()
    job = svc.conn.execute("SELECT state, run_after FROM jobs WHERE inbox_id=?", (iid,)).fetchone()
    assert job["state"] == "pending" and _at(60) < job["run_after"] <= _at(125)
    assert not w.run_once()  # the retry is not due yet


def test_no_model_configured_does_not_wait(svc):
    svc.registry = Registry({"heuristic": heuristic()}, {}, {"distill": ["heuristic"]}, False)
    assert isinstance(runner.process(svc, submit(svc, attempts=1)), Processed)
