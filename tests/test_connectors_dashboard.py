"""The dashboard has no connector surface yet: routed rows stay out of the lists its UI renders."""
import pytest

from pith.config import load_config
from pith.dashboard import api
from pith.services import build
from pith.store import deliveries

TOML = '[[connector]]\nname = "job"\nmatch = { prefix = "job:" }\ncommand = ["true"]\n'


@pytest.fixture(name="svc")
def svc_fixture(tmp_path):
    """Services with one connector."""
    path = tmp_path / "c.toml"
    path.write_text(TOML, encoding="utf-8")
    return build(load_config(path, env={"PITH_HOME": str(tmp_path / "home")}))


def test_routed_rows_are_not_in_the_default_inbox_list(svc):
    note = svc.inbox.submit(adapter="dashboard", text="buy milk").id
    routed = svc.inbox.submit(adapter="dashboard", text="job: https://x.test/1").id
    assert [r["id"] for r in api.inbox_list(svc, None)] == [note]
    assert [r["id"] for r in api.inbox_list(svc, "routed")] == [routed]


def test_status_counts_and_the_home_view_still_work_with_routed_rows(svc):
    svc.inbox.submit(adapter="dashboard", text="job: https://x.test/1")
    assert api.state(svc)["counts"]["routed"] == 1


def test_dashboard_retry_refires_a_routed_delivery(svc):
    iid = svc.inbox.submit(adapter="dashboard", text="job: https://x.test/1").id
    (d,) = deliveries.for_item(svc.conn, iid)
    deliveries.set_status(svc.conn, d["id"], "failed", detail="boom")
    svc.conn.execute("UPDATE jobs SET state='failed'")
    assert api.retry(svc, iid) == {"ok": True}
    assert deliveries.get(svc.conn, d["id"])["status"] == "pending"


def test_adding_a_note_to_a_routed_item_does_not_refire_it(svc):
    iid = svc.inbox.submit(adapter="dashboard", text="job: https://x.test/1").id
    (d,) = deliveries.for_item(svc.conn, iid)
    deliveries.set_status(svc.conn, d["id"], "done")
    svc.conn.execute("UPDATE jobs SET state='done'")
    assert svc.inbox.note_and_requeue(iid, "keep the salary") is False
    assert deliveries.get(svc.conn, d["id"])["status"] == "done"
    assert svc.conn.execute("SELECT count(*) FROM jobs WHERE state='pending'").fetchone()[0] == 0
    assert svc.inbox.get(iid)["user_note"] == "keep the salary"
