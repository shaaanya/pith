"""Inbox.submit routes matching submissions to a connector and keeps them out of the pipeline."""
import pytest

from pith.config import load_config
from pith.services import build
from pith.store import deliveries

TOML = '''
[[connector]]
name = "job"
match = { prefix = "job:" }
command = ["true"]
attempts = 2
'''


@pytest.fixture(name="svc")
def svc_fixture(tmp_path):
    """Services whose config has one `job:` connector."""
    path = tmp_path / "c.toml"
    path.write_text(TOML, encoding="utf-8")
    return build(load_config(path, env={"PITH_HOME": str(tmp_path / "home")}))


def jobs(svc, iid):
    """(kind, delivery_id, max_attempts) of every job of an item."""
    return [tuple(r) for r in svc.conn.execute(
        "SELECT kind, delivery_id, max_attempts FROM jobs WHERE inbox_id=?", (iid,))]


def test_matching_text_is_routed_not_processed(svc):
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/jobs/1").id
    row = svc.inbox.get(iid)
    assert row["status"] == "routed" and row["canonical_url"] is None
    (d,) = deliveries.for_item(svc.conn, iid)
    assert (d["connector"], d["status"], d["event"]) == ("job", "pending", "submitted")
    assert jobs(svc, iid) == [("connector", d["id"], 2)]


def test_payload_is_stripped_and_kept_as_a_url_item(svc):
    iid = svc.inbox.submit(adapter="telegram", text="JOB:   https://x.test/jobs/1  ").id
    row = svc.inbox.get(iid)
    assert row["payload_text"] == "https://x.test/jobs/1" and row["kind_hint"] == "url"


def test_no_match_is_unchanged(svc):
    iid = svc.inbox.submit(adapter="telegram", text="https://x.test/article").id
    assert svc.inbox.get(iid)["status"] == "pending"
    assert [j[0] for j in jobs(svc, iid)] == ["process"]
    assert deliveries.for_item(svc.conn, iid) == []


def test_prefix_only_text_is_a_normal_note(svc):
    iid = svc.inbox.submit(adapter="telegram", text="job:").id
    assert svc.inbox.get(iid)["status"] == "pending"


def test_routed_text_with_several_links_is_not_split(svc):
    r = svc.inbox.submit(adapter="telegram", text="job: https://a.test/1\nhttps://b.test/2")
    assert r.ids == () and svc.inbox.get(r.id)["status"] == "routed"
    assert svc.conn.execute("SELECT count(*) FROM inbox_items").fetchone()[0] == 1


def test_untrusted_adapters_never_route(svc):
    iid = svc.inbox.submit(adapter="imap", text="job: https://x.test/1").id
    assert svc.inbox.get(iid)["status"] == "pending"


def test_children_never_route(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text(TOML.replace('prefix = "job:"', 'kind = "url"'), encoding="utf-8")
    s = build(load_config(path, env={"PITH_HOME": str(tmp_path / "home")}))
    r = s.inbox.submit(adapter="telegram", text="https://a.test/1\nhttps://b.test/2")
    assert len(r.ids) == 2
    assert s.conn.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 0


def test_same_payload_twice_is_one_delivery(svc):
    a = svc.inbox.submit(adapter="telegram", text="job: https://x.test/jobs/1?utm_source=a")
    b = svc.inbox.submit(adapter="telegram", text="job: https://x.test/jobs/1")
    assert b.duplicate_of == a.id and not b.requeued
    assert svc.conn.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 1


def test_repeat_of_a_failed_delivery_requeues_it(svc):
    a = svc.inbox.submit(adapter="telegram", text="job: https://x.test/jobs/1")
    (d,) = deliveries.for_item(svc.conn, a.id)
    deliveries.set_status(svc.conn, d["id"], "failed", detail="boom")
    svc.conn.execute("UPDATE jobs SET state='failed'")
    b = svc.inbox.submit(adapter="telegram", text="job: https://x.test/jobs/1")
    assert b.duplicate_of == a.id and b.requeued
    assert deliveries.get(svc.conn, d["id"])["status"] == "pending"
    assert svc.conn.execute("SELECT count(*) FROM jobs WHERE state='pending'").fetchone()[0] == 1


def test_routed_url_does_not_block_saving_the_page_as_a_note(svc):
    r = svc.inbox.submit(adapter="telegram", text="job: https://x.test/a")
    n = svc.inbox.submit(adapter="http", text="https://x.test/a")
    assert n.id != r.id and n.duplicate_of is None
    assert svc.inbox.get(n.id)["status"] == "pending"


def test_normal_url_does_not_swallow_a_routed_submit(svc):
    n = svc.inbox.submit(adapter="http", text="https://x.test/a")
    r = svc.inbox.submit(adapter="telegram", text="job: https://x.test/a")
    assert r.id != n.id and r.duplicate_of is None
    assert svc.inbox.get(r.id)["status"] == "routed"


def test_same_external_id_is_a_noop(svc):
    a = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1", external_id="1:5")
    b = svc.inbox.submit(adapter="telegram", text="job: https://x.test/2", external_id="1:5")
    assert b.duplicate_of == a.id
    assert svc.conn.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 1


def test_file_submission_routes_by_kind_and_keeps_the_blob(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text(TOML.replace('prefix = "job:"', 'kind = "file"'), encoding="utf-8")
    s = build(load_config(path, env={"PITH_HOME": str(tmp_path / "home")}))
    r = s.inbox.submit(adapter="cli", file=b"%PDF fake", filename="jd.pdf")
    row = s.inbox.get(r.id)
    assert row["status"] == "routed" and row["blob_sha256"] and row["kind_hint"] == "file"
    again = s.inbox.submit(adapter="cli", file=b"%PDF fake", filename="other.pdf")
    assert again.duplicate_of == r.id


def test_a_routed_file_does_not_swallow_the_same_file_saved_normally(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text(TOML.replace('prefix = "job:"', 'adapter_x = 1').replace(
        'match = { adapter_x = 1 }', 'match = { kind = "file" }\nadapters = ["cli"]'), encoding="utf-8")
    s = build(load_config(path, env={"PITH_HOME": str(tmp_path / "home")}))
    r = s.inbox.submit(adapter="cli", file=b"same bytes", filename="a.txt")
    n = s.inbox.submit(adapter="http", file=b"same bytes", filename="a.txt")
    assert n.id != r.id and s.inbox.get(n.id)["status"] == "pending"


def test_retry_of_a_routed_item_refires_the_delivery_not_the_pipeline(svc):
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1").id
    (d,) = deliveries.for_item(svc.conn, iid)
    deliveries.set_status(svc.conn, d["id"], "failed", detail="boom", attempts=2)
    svc.conn.execute("UPDATE jobs SET state='failed'")
    svc.inbox.retry(iid)
    assert deliveries.get(svc.conn, d["id"])["status"] == "pending"
    assert svc.inbox.get(iid)["status"] == "routed"
    pending = svc.conn.execute("SELECT kind FROM jobs WHERE state='pending'").fetchall()
    assert [r[0] for r in pending] == ["connector"]
    svc.inbox.retry(iid)  # already pending: no second job
    assert svc.conn.execute("SELECT count(*) FROM jobs WHERE state='pending'").fetchone()[0] == 1


def test_clarify_on_a_routed_item_is_refused(svc):
    iid = svc.inbox.submit(adapter="telegram", text="job: https://x.test/1").id
    with pytest.raises(ValueError, match="routed"):
        svc.inbox.clarify(iid, "more text")


def test_chat_shaped_submission_routes_on_its_context(svc):
    """What the Telegram adapter sends for `job: <link>`: the link as text, the message as context."""
    r = svc.inbox.submit(adapter="telegram", text="https://x.test/jobs/7",
                         user_context="job: https://x.test/jobs/7", external_id="7:1:0")
    row = svc.inbox.get(r.id)
    assert row["status"] == "routed" and row["payload_text"] == "https://x.test/jobs/7"
    assert row["user_context"] == "job: https://x.test/jobs/7"
