"""The connector lane: a worker that only runs deliveries, and never blocks note processing."""
import json
import sys
import threading
import time

import pytest

from pith.config import load_config
from pith.connectors.deliver import DeliveryWorker
from pith.connectors.ports import Delivery
from pith.pipeline import runner
from pith.services import build
from pith.store import deliveries
from pith.worker import Worker

TOML = '''
[[connector]]
name = "job"
match = {{ prefix = "job:" }}
command = ["true"]
attempts = {attempts}
'''


def make(tmp_path, attempts=1, toml=None):
    """Services over a config with one connector."""
    path = tmp_path / "c.toml"
    path.write_text(toml or TOML.format(attempts=attempts), encoding="utf-8")
    return build(load_config(path, env={"PITH_HOME": str(tmp_path / "home")}))


class Fake:
    """A transport that returns a preset Delivery (or raises) and remembers its envelopes."""

    def __init__(self, result=None, exc=None, gate=None):
        self.result, self.exc, self.gate, self.seen = result or Delivery("ok", "fine"), exc, gate, []

    def deliver(self, env):
        self.seen.append(env)
        if self.gate:
            self.gate.wait(10)
        if self.exc:
            raise self.exc
        return self.result


def lane(svc, fake):
    """A DeliveryWorker over `svc` whose transport is `fake`."""
    return DeliveryWorker(svc.conn, svc.inbox, svc.queue, svc.inbox.router,
                          transports=lambda connector: fake, worker_id="t")


def due(svc):
    svc.conn.execute("UPDATE jobs SET run_after='2000-01-01T00:00:00Z' WHERE state='pending'")


def test_ok_marks_delivery_done_and_logs_event(tmp_path):
    svc = make(tmp_path)
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1").id
    assert lane(svc, Fake(Delivery("ok", "queued", {"k": 1}))).run_once() is True
    (d,) = deliveries.for_item(svc.conn, iid)
    assert (d["status"], d["detail"], d["attempts"], d["data"]) == ("done", "queued", 1, '{"k": 1}')
    assert svc.inbox.get(iid)["status"] == "routed"
    stages = [r["stage"] for r in svc.conn.execute("SELECT stage FROM processing_events WHERE inbox_id=?", (iid,))]
    assert "connector:job" in stages
    assert lane(svc, Fake()).run_once() is False


def test_failure_retries_up_to_the_connectors_attempts(tmp_path):
    svc = make(tmp_path, attempts=2)
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1").id
    w = lane(svc, Fake(Delivery("failed", "boom")))
    w.run_once()
    (d,) = deliveries.for_item(svc.conn, iid)
    assert (d["status"], d["detail"]) == ("pending", "boom")
    assert w.run_once() is False  # backing off
    due(svc)
    w.run_once()
    assert deliveries.for_item(svc.conn, iid)[0]["status"] == "failed"


def test_attempts_1_fails_immediately(tmp_path):
    svc = make(tmp_path, attempts=1)
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1").id
    lane(svc, Fake(Delivery("failed", "no"))).run_once()
    d = deliveries.for_item(svc.conn, iid)[0]
    assert (d["status"], d["detail"]) == ("failed", "no")
    assert svc.inbox.get(iid)["status"] == "routed"


def test_transport_exception_becomes_failed_not_a_crash(tmp_path):
    svc = make(tmp_path)
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1").id
    lane(svc, Fake(exc=RuntimeError("kaboom"))).run_once()
    d = deliveries.for_item(svc.conn, iid)[0]
    assert d["status"] == "failed" and "kaboom" in d["detail"]


def test_envelope_fields(tmp_path):
    svc = make(tmp_path)
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1",
                           user_context="from phone").id
    fake = Fake()
    lane(svc, fake).run_once()
    (env,) = fake.seen
    d = deliveries.for_item(svc.conn, iid)[0]
    assert (env.v, env.event, env.connector, env.adapter, env.kind) == (1, "submitted", "job", "telegram", "url")
    assert (env.text, env.url, env.user_context, env.file) == (
        "https://x.test/1", "https://x.test/1", "from phone", None)
    assert env.delivery_id == d["id"] != iid


def test_file_envelope_carries_the_blob_path(tmp_path):
    svc = make(tmp_path, toml=TOML.format(attempts=1).replace('prefix = "job:"', 'kind = "file"'))
    svc.inbox.submit(adapter="telegram", file=b"%PDF", filename="jd.pdf")
    fake = Fake()
    lane(svc, fake).run_once()
    (env,) = fake.seen
    assert env.kind == "file" and env.file and open(env.file, "rb").read() == b"%PDF"


def test_lanes_do_not_take_each_others_jobs(tmp_path):
    svc = make(tmp_path)
    a = svc.inbox.submit(adapter="cli", text="buy milk").id
    b = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1").id
    process = Worker(svc.conn, svc.inbox, svc.queue, lambda i: runner.process(svc, i), worker_id="p")
    assert process.run_once() is True and process.run_once() is False
    assert svc.inbox.get(a)["status"] == "processed" and svc.inbox.get(b)["status"] == "routed"
    assert deliveries.for_item(svc.conn, b)[0]["status"] == "pending"
    assert lane(svc, Fake()).run_once() is True
    assert deliveries.for_item(svc.conn, b)[0]["status"] == "done"


def test_a_slow_delivery_does_not_block_note_processing(tmp_path):
    svc = make(tmp_path)
    svc.inbox.submit(adapter="telegram", text="job: https://x.test/1")
    gate = threading.Event()
    slow = build(svc.cfg)  # its own connection, as in `pith run`
    t = threading.Thread(target=lane(slow, Fake(gate=gate)).run_once)
    t.start()
    try:
        time.sleep(0.3)
        n = svc.inbox.submit(adapter="cli", text="buy milk").id
        process = Worker(svc.conn, svc.inbox, svc.queue, lambda i: runner.process(svc, i), worker_id="p")
        t0 = time.monotonic()
        assert process.run_once() is True
        assert time.monotonic() - t0 < 5 and svc.inbox.get(n)["status"] == "processed"
        assert t.is_alive()  # the delivery is still running
    finally:
        gate.set()
        t.join(10)
    assert deliveries.for_item(svc.conn, svc.conn.execute("SELECT id FROM inbox_items WHERE status='routed'").fetchone()[0])[0]["status"] == "done"


def test_a_lost_lease_discards_the_result(tmp_path):
    svc = make(tmp_path)
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1").id

    class Steal(Fake):
        def deliver(self, env):
            svc.conn.execute("UPDATE jobs SET worker_id='someone-else'")
            return super().deliver(env)

    lane(svc, Steal()).run_once()
    assert deliveries.for_item(svc.conn, iid)[0]["status"] == "running"
    assert svc.conn.execute("SELECT count(*) FROM processing_events WHERE stage='stale_completion'").fetchone()[0] == 1


def test_a_connector_removed_from_the_config_fails_the_delivery(tmp_path):
    svc = make(tmp_path)
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1").id
    svc.inbox.router.connectors.clear()
    DeliveryWorker(svc.conn, svc.inbox, svc.queue, svc.inbox.router, worker_id="t").run_once()
    d = deliveries.for_item(svc.conn, iid)[0]
    assert d["status"] == "failed" and "no longer" in d["detail"]


def test_command_connector_end_to_end(tmp_path):
    out = tmp_path / "got.txt"
    toml = ('[[connector]]\nname = "job"\nmatch = { prefix = "job:" }\n'
            f'command = [{json.dumps(sys.executable)}, "-c", "import sys; open(sys.argv[1], \'w\').write(sys.argv[2])", '
            f'{json.dumps(str(out))}, "{{text}}"]\n')
    svc = make(tmp_path, toml=toml)
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/jobs/9").id
    DeliveryWorker(svc.conn, svc.inbox, svc.queue, svc.inbox.router, worker_id="t").run_once()
    assert out.read_text() == "https://x.test/jobs/9"
    assert deliveries.for_item(svc.conn, iid)[0]["status"] == "done"
